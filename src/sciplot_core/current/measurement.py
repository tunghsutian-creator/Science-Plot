"""Stateless native layout plans and deterministic bounded placement search."""

from sciplot_core.plot_layout.placements import candidates, resolve
from . import project
from .figure import compile_plot


def _probe(fig, worker):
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
    return dict(
        stage="native_measurement",
        candidate_limit=len(choices),
        measurements=measurements,
        selected=index,
        attempts=attempts,
        **result,
    )


def receipt(stamp, indices, results):
    return stamp + "." + "".join(map(str, indices)) + "." + project.digest(results)[:24]


def inspect(figures, review, worker, stamp):
    indices = []
    results = []
    for number, (fig, fact) in enumerate(zip(figures, review.facts, strict=True), 1):
        result = _probe(fig, worker)
        fact["measurement"] = result
        if "resources" in fig["spec"] and "ir_hash" in result:
            from .media import manifest

            fact["media"] = list(manifest(compile_plot(fig)))
            for item in fact["media"]:
                if item.get("effective_dpi", 300) < 300 - 1e-8:
                    fact.setdefault("warnings", []).append(
                        dict(
                            code="low_print_dpi",
                            asset_id=item["asset_id"],
                            effective_dpi=item["effective_dpi"],
                            minimum_dpi=300,
                            message="Effective print resolution below 300 dpi. Supply more pixels or use a smaller physical width.",
                        )
                    )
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
        indices.append(index)
        results.append(
            {
                k: v
                for k, v in result.items()
                if k not in {"selected", "attempts", "candidate_limit", "measurements", "stage"}
            }
        )
    return receipt(stamp, indices, results)


def select(figures, stamp, plan):
    try:
        original, indices, expected = plan.split(".")
        if stamp != original or len(indices) != len(figures) or len(expected) != 24:
            raise ValueError
        for fig, number in zip(figures, indices, strict=True):
            spec = fig["spec"]
            resolve(spec, candidates(spec)[int(number)])
    except (AttributeError, ValueError, IndexError) as exc:
        raise project.Conflict("The drawing or its inputs changed. Plan again.") from exc
    return [int(s) for s in indices]
