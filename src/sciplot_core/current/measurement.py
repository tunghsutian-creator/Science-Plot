"""Stateless native layout plans and deterministic bounded placement search."""

from sciplot_core.plot_layout.placements import candidates, resolve
from . import project
from .figure import compile_plot
from .print_review import dpi_warnings


def probe(fig, worker, *, include_soft=False):
    choices = candidates(fig["spec"])
    attempts = []
    measurements = 0
    best = None
    for index, anchors in enumerate(choices):
        resolve(fig["spec"], anchors)
        errors = []
        result = {}
        try:
            ir = compile_plot(fig)
            measurements += 1
            qa = worker.measure(ir)
            result = dict(qa["measurement"], ir_hash=ir["ir_hash"], dpi=qa["dpi"])
            errors = qa["hard"]
            if include_soft:
                result["soft"] = qa.get("soft", [])
            if qa["status"] != "passed" and not errors:
                raise ValueError("Missing native layout certificate.")
        except (ValueError, OSError) as exc:
            errors = [
                dict(
                    code=getattr(exc, "reason_code", "measurement_failed"),
                    message=str(exc)[:600],
                    details=getattr(exc, "issues", []),
                )
            ]
        attempts.append(dict(index=index, anchors=anchors, failures=errors))
        score = (not bool(result), len(errors), sum(row.get("deficit_mm", 0) for row in errors))
        if best is None or score < best[0]:
            best = score, index, result
        if not errors:
            break
    _, index, result = best
    resolve(fig["spec"], choices[index])
    from .declaration import refresh

    refresh(fig)
    if result:
        from .clearance import repair, refine, resolution

        failures = attempts[index]["failures"]
        fixed = (
            repair(fig, worker, compile_plot(fig), failures, include_soft=include_soft)
            if failures
            else refine(fig, worker, result, include_soft=include_soft)
        )
        if fixed:
            result, steps = fixed
            result.update(resolution(fig["spec"]))
            measurements += steps
            attempts[index].update(initial_failures=failures, failures=[], repairs=steps)
    return dict(
        stage="native_measurement",
        candidate_limit=len(choices),
        measurements=measurements,
        selected=index,
        attempts=attempts,
        **result,
    )


def resolve_automatic(fig, worker):
    if len(candidates(fig["spec"])) < 2:
        return
    report = probe(fig, worker)
    failures = report["attempts"][report["selected"]]["failures"]
    if failures:
        error = ValueError(f"{fig['name']}: no automatic inset position passed native clearance.")
        error.reason_code = "native_layout_failed"
        error.issues = [dict(failure, panel=fig["name"]) for failure in failures]
        error.pairs = report.get("pairs", [])
        raise error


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
                if k not in {"selected", "attempts", "candidate_limit", "measurements", "stage"}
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
