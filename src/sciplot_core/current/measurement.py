"""Stateless native layout plans and deterministic bounded placement search."""

from copy import deepcopy
import logging
from time import perf_counter_ns

from sciplot_core.plot_layout.placements import candidates, resolve
from . import project, clearance
from .figure import compile_plot
from .print_review import dpi_warnings

MAX_EXTRA = 3


def measure(worker, ir, calls, purpose, spec):
    """Count the actual RPC including exceptions. Timing must never enter a plan seal."""
    started = perf_counter_ns()
    passed = False
    try:
        qa = clearance.check_ticks(spec, worker.measure(ir))
        passed = qa["status"] == "passed" and not qa["hard"] and qa["dpi"] == 720
        if not passed and not qa["hard"]:
            raise ValueError("Missing 720 dpi native layout certificate.")
        return qa
    finally:
        elapsed = perf_counter_ns() - started
        if calls is not None:
            calls.append(passed)
        logging.getLogger(__name__).info(
            "Native %s %s passed=%s elapsed_ns=%d",
            purpose,
            ir["ir_hash"],
            passed,
            elapsed,
            extra={"elapsed_ns": elapsed},
        )


def layout_failures(fig, ir, qa):
    """Apply the same measured publication boundary to previews and submissions."""
    from . import feedback, publication

    report = dict(
        warnings=publication.layout_warnings(ir, qa), zoom_layers=feedback.zoom_layers(fig)
    )
    failures = [dict(w) for w in feedback.layout_findings(report)]
    clearance.describe(fig["spec"], failures)
    return failures


def width_advice(fig, worker, issue, *, calls, budget, auto_columns=False):
    """Measure legal widths in order, on private copies at the requested height."""
    from . import figure, panel

    spec = fig["spec"]
    current = fig.get("fixed_width_mm") or spec["layout"]["width_mm"]
    widths = panel.candidate_widths(
        spec["rendering_contract"], current, journal=spec.get("journal")
    )
    for width in sorted(widths):
        if width <= current or len(calls) >= budget:
            continue
        trial = deepcopy(fig)
        trial["fixed_width_mm"] = width
        item = dict(size_mm=f"{width:g}x{spec['layout']['height_mm']:g}")
        issue.setdefault("width_trials", []).append(item)
        try:
            figure.fit(trial, auto_columns=auto_columns)
            if "width_mm" in spec["layout"] and (
                trial["spec"]["scales"] != spec["scales"]
                or [v["axes"] for v in trial["spec"]["views"]] != [v["axes"] for v in spec["views"]]
            ):
                item["code"] = "axis_projection_changed"
                continue
            ir = compile_plot(trial)
        except (ValueError, OSError, OverflowError) as exc:
            item["code"] = getattr(exc, "reason_code", "layout_failed")
            if item["code"] == "figure_layout_legend_no_space":
                item["deficit_mm"] = exc.issues[0]["deficit_mm"]
            continue
        try:
            qa = measure(worker, ir, calls, "width", trial["spec"])
        except (ValueError, OSError, OverflowError):
            item["code"] = "measurement_failed"
            continue
        failures = (
            qa["hard"]
            or layout_failures(trial, ir, qa)
            or clearance.targets(trial["spec"], qa["measurement"])
        )
        if failures:
            clearance.describe(trial["spec"], failures)
            item.update(
                {
                    k: failures[0][k]
                    for k in ("code", "semantic_id", "deficit_mm")
                    if k in failures[0]
                }
            )
            continue
        item["passed"] = True
        size = item["size_mm"]
        issue["verified_panel_size"] = size
        hint = f" Native trial passed at {size} mm. Request this size to change it."
        field = "repair" if "repair" in issue else "suggestion"
        issue[field] = issue.get(field, "") + hint
        return


def failure_message(exc):
    """Retain the last native cause, excluding traceback paths."""
    import re

    text = str(exc).strip()
    if "Traceback (most recent call last)" in text:
        text = (
            text.split("Traceback (most recent call last)", 1)[0].strip()
            + " "
            + text.splitlines()[-1]
        )
    text = re.sub(r'(?<![\w:])/(?:Users|private|var|tmp)/[^\n"\']+', "<local path>", text)
    return text if len(text) <= 600 else text[:187] + " … " + text[-410:]


def probe(fig, worker, *, include_soft=False):
    return plan(fig, worker, include_soft=include_soft)[0]


def plan(fig, worker, *, include_soft=False, paint=None, shared=False):
    """Keep the selected IR private. A staged paint already measures the same native document."""
    from sciplot_core.plot_backends.managed import NativeLayoutConflict

    choices = candidates(fig["spec"])
    attempts = []
    calls = []
    ranked = []
    for index, anchors in enumerate(choices):
        resolve(fig["spec"], anchors)
        errors = []
        result = {}
        ir = None
        try:
            ir = compile_plot(fig)
            qa = (
                clearance.check_ticks(fig["spec"], paint(ir))
                if paint
                else measure(worker, ir, calls, "placement", fig["spec"])
            )
            result = dict(qa["measurement"], ir_hash=ir["ir_hash"], dpi=qa["dpi"])
            errors = qa["hard"]
            if include_soft:
                result["soft"] = qa.get("soft", [])
        except NativeLayoutConflict as exc:
            # A rejected paint has no artefacts, but the native witnesses are valid.
            result = dict(ir_hash=exc.ir_hash)
            errors = exc.issues
        except (ValueError, OSError) as exc:
            if paint and ir is not None:
                raise
            errors = [
                dict(
                    code=getattr(exc, "reason_code", "measurement_failed"),
                    message=failure_message(exc),
                    details=getattr(exc, "issues", []),
                )
            ]
        attempts.append(dict(index=index, anchors=anchors, failures=errors))
        score = (not bool(result), len(errors), sum(row.get("deficit_mm", 0) for row in errors))
        ranked.append((score, index, result, ir))
        if not errors:
            break
    from .declaration import refresh
    from .clearance import describe, repair, resolution

    ranked.sort()
    _, index, result, selected_ir = ranked[0]
    viable = [row for row in ranked if row[2]]
    # Each position starts with the original constraints. Share three additional
    # native calls across all repairs, optional refinements and width advice.
    budget = len(calls) + MAX_EXTRA
    for _, i, candidate, ir in viable:
        if len(calls) >= budget:
            break
        resolve(fig["spec"], choices[i])
        failures = attempts[i]["failures"]
        needs = failures or clearance.targets(fig["spec"], candidate)
        if not needs:
            break
        history = []
        left = budget - len(calls)
        limit = left if not failures or i == viable[-1][1] else max(1, left - 1)
        fixed = repair(
            fig,
            worker,
            ir,
            needs,
            include_soft=include_soft,
            refine=not failures,
            calls=calls,
            limit=limit,
            shared=shared,
            history=history,
        )
        if fixed:
            result, steps, selected_ir = fixed
            index = i
            attempts[i].update(initial_failures=failures, failures=[], repairs=steps)
        if history:
            if fixed:
                attempts[i]["margin_trials"] = history
            else:
                if not failures:
                    failures.extend(needs)
                failures[0]["margin_trials"] = history
        if fixed or not failures:
            break
    resolve(fig["spec"], choices[index])
    refresh(fig)
    if result:
        result.update(resolution(fig["spec"]))
        if failures := attempts[index]["failures"]:
            describe(fig["spec"], failures, shared=shared)
            if len(calls) < budget and any(
                f["code"] in {"legend_clearance", "legend_outside_allowed_bounds", "text_collision"}
                or f.get("kind") in {"legend", "sibling"}
                or (
                    f.get("role") in {"axis_label", "tick_label"}
                    and clearance.free_frame(fig["spec"], shared)
                )
                for f in failures
            ):
                width_advice(fig, worker, failures[0], calls=calls, budget=budget)
    return dict(
        stage="native_measurement",
        candidate_limit=len(choices),
        measurements=len(calls),
        failed_measurements=calls.count(False),
        selected=index,
        attempts=attempts,
        **result,
    ), selected_ir


def receipt(stamp, indices, results):
    return stamp + "." + "".join(map(str, indices)) + "." + project.digest(results)[:24]


def inspect(figures, review, worker, stamp):
    indices = []
    results = []
    for number, (fig, fact) in enumerate(zip(figures, review.facts, strict=True), 1):
        result = probe(fig, worker)
        fact["measurement"] = result
        if "resources" in fig["spec"] and "ir_hash" in result:
            from .media import manifest

            fact["media"] = list(manifest(compile_plot(fig)))
            low_dpi = dpi_warnings(fact["media"])
            if low_dpi:
                fact.setdefault("warnings", []).extend(low_dpi)
                fact["soft_warnings"].extend(low_dpi)
        index = result["selected"]
        failed = result["attempts"][index]["failures"]
        if failed:
            review.issues.append(
                dict(
                    panel=number,
                    name=fig["name"],
                    code="native_layout_failed",
                    message="No candidate passed all native checks.",
                    failures=failed,
                )
            )
            continue
        indices.append(chr(97 + index) if "repairs" in result["attempts"][index] else str(index))
        results.append(
            {
                k: v
                for k, v in result.items()
                if k
                not in {
                    "selected",
                    "attempts",
                    "candidate_limit",
                    "measurements",
                    "failed_measurements",
                    "stage",
                }
            }
        )
    return receipt(stamp, indices, results)


def select(figures, stamp, plan, worker):
    try:
        original, indices, expected = plan.split(".")
        if stamp != original or len(indices) != len(figures) or len(expected) != 24:
            raise ValueError
        for fig, number in zip(figures, indices, strict=True):
            if number in "abcdefgh":
                report = probe(fig, worker)
                if report["selected"] != ord(number) - 97 or not report["attempts"][
                    report["selected"]
                ].get("repairs"):
                    raise ValueError
                continue
            spec = fig["spec"]
            resolve(spec, candidates(spec)[int(number)])
            from .declaration import refresh

            refresh(fig)
    except (AttributeError, ValueError, IndexError) as exc:
        raise project.Conflict("The drawing or its inputs changed. Plan again.") from exc
    return list(indices)
