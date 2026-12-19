"""One guarded transition for all edits, from a private snapshot to a single save."""

from copy import deepcopy

from . import project
from .prepare import only_keys
from .figure import change_kinds, token

ENVELOPE = {
    "mode",
    "expected_generation",
    "expected_project_id",
    "planned_hash",
    "proposed_generation",
}


class Edit:
    """Operation handlers mutate only this in-memory document and share frozen inputs."""

    def __init__(self, doc, generation):
        self.doc, self.generation = doc, generation
        self.cache = {}
        self.touched = set()
        self.warnings = {}

    def touch(self, figure, warnings=None):
        pid = figure["plot_id"]
        # Only the last fit describes the final drawing. Metadata edits do not refit.
        if warnings is not None:
            self.warnings[pid] = warnings
        if pid not in self.touched:
            self.touched.add(pid)
            figure["revision"] += 1


def _step(edit, op, body):
    from . import preferences, revision, service, samples, external_stats

    if op == "intent":
        return service.edit_figure(edit, body)
    if op == "bind":
        if "profiles" in body:
            key, handler, extra = "profiles", samples.restyle, ()
        else:
            key, handler, extra = "bindings", samples.rebind, ()
    elif op == "revise":
        if "statistics" in body:
            key, handler, extra = "statistics", external_stats.attach, ()
        elif "refresh" in body:
            key, handler, extra = "refresh", revision.refresh, ()
        else:
            key, handler, extra = "updates", revision.update, ("sample_id",)
    elif op == "remember":
        key, handler, extra = "fields", preferences.record, ("plot_id", "reset")
    else:
        raise ValueError("Use revise, bind, intent or remember in an edit step.")
    only_keys(body, {key, *extra})
    if not isinstance(body.get(key), list) or not body[key]:
        raise ValueError(f"Supply a nonempty list of {key}.")
    return handler(edit, body)


def _edited_fields(result):
    """Keep the same before/after values as intent, omitting untouched targets and raw series."""
    before, after = result["before"], result["after"]
    changed = []
    for group in ("axes", "guides", "series"):
        for a, b in zip(before[group], after[group], strict=True):
            fields = sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))
            if fields:
                changed.append(
                    dict(
                        target_id=a.get("target_id") or a["id"],
                        before={k: a.get(k) for k in fields},
                        after={k: b.get(k) for k in fields},
                    )
                )
    for field in ("height_mm", "reference_lines"):
        if before.get(field) != after.get(field):
            changed.append(
                dict(target_id=field, before=before.get(field), after=after.get(field))
            )
    if before["width_mm"] != after["width_mm"]:
        changed.append(
            dict(
                target_id="width_mm", before=before["width_mm"], after=after["width_mm"]
            )
        )
    return changed


def _batch(edit, body):
    only_keys(body, {"steps"})
    steps = body["steps"]
    if not isinstance(steps, list) or not steps:
        raise ValueError("Supply a nonempty list of edit steps.")
    original = {f["plot_id"]: token(f) for f in edit.doc["figures"]}
    results = []
    refreshed = False
    for i, item in enumerate(steps, 1):
        try:
            if not isinstance(item, dict):
                raise ValueError("An edit step must be an object with an op.")
            step = dict(item)
            op = step.pop("op", None)
            if "refresh" in step:
                if refreshed:
                    raise ValueError(
                        "Group all table replacements in one refresh step."
                    )
                refreshed = True
            result = _step(edit, op, step)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            exc.step = i
            raise
        if op == "intent":
            detail = {
                "plot_id": step["plot_id"],
                "change_kinds": result["change_kinds"],
                "fields": _edited_fields(result),
                **({"delta": result["delta"]} if "delta" in result else {}),
            }
        else:
            detail = {
                k: v
                for k, v in result.items()
                if k
                in {
                    "changes",
                    "table_changes",
                    "unselected_records",
                    "workbooks_checked",
                    "saved",
                    "previous",
                    "scope",
                    "not_selected",
                }
            }
        # A later operation on the same plot must not rewrite this preview.
        results.append(dict(step=i, op=op, **deepcopy(detail)))
    plots = []
    for f in edit.doc["figures"]:
        pid = f["plot_id"]
        if pid not in edit.touched:
            continue
        new = token(f)
        kinds = change_kinds(original[pid], new)
        if kinds == ["revision"]:
            raise ValueError(f"{f['name']}: consecutive edits cancel each other.")
        plot = dict(**new, name=f["name"], change_kinds=kinds)
        if pid in edit.warnings:
            plot["warnings"] = edit.warnings[pid]
        plots.append(plot)
    return dict(steps=results, plots=plots, untouched_count=len(original) - len(plots))


def _seal(op, path, request):
    return project.digest([op, str(path), request])


def prepare(op, body, doc, gen):
    """Apply a validated transition to a private snapshot. Never write or publish."""
    from .linked import preflight

    edit = Edit(doc, gen)
    if op == "revise" and "steps" in body:
        result = _batch(edit, body)
    else:
        result = _step(edit, op, body)
    preflight(doc)
    used = project.referenced_scripts(doc["figures"])
    doc["scripts"] = {k: v for k, v in doc["scripts"].items() if k in used}
    proposed = project.digest(doc)
    if proposed == gen:
        raise ValueError("No change to save.")
    return result, proposed


def run(op, path, request):
    """The plan binds the exact request, target, initial generation and final bytes."""
    from .external_stats import pending

    if not isinstance(request, dict) or request.get("mode") not in ("plan", "apply"):
        raise ValueError("Specify mode plan or apply.")
    from .publication import destination
    from .snapshot import open_source, writable

    path, doc, gen, attached = open_source(path)
    plan = request["mode"] == "plan"
    if plan and {"planned_hash", "proposed_generation"} & request.keys():
        raise ValueError("Use the original request when planning again.")
    if not plan:
        sealed = {k: v for k, v in request.items() if k != "planned_hash"}
        if request.get("planned_hash") != _seal(op, path, sealed):
            raise project.Conflict("Plan or target changed. Review a fresh plan.")
    if (
        request.get("expected_generation", gen if plan and op == "intent" else None)
        != gen
        or request.get("expected_project_id", doc["project_id"] if plan else None)
        != doc["project_id"]
    ):
        if (
            not plan
            and "publish_to" not in request
            and request["proposed_generation"] == gen
        ):
            raise project.Conflict(
                "The project already matches the planned result. No write was made.",
                generation=gen,
                state="already_current",
            )
        raise project.Conflict(
            "Project changed. Reopen it and plan again.", generation=gen
        )
    body = {k: v for k, v in request.items() if k not in ENVELOPE}
    if op == "intent" and plan and "expected_revision" not in body:
        body["expected_revision"] = token(project.select(doc, body["plot_id"]))
    publish_to = None
    baseline = body.pop("baseline", None) if op == "revise" else None
    if op == "revise" and "publish_to" in body:
        if attached:
            if baseline is not None and baseline != attached:
                raise project.Conflict(
                    "The attached baseline changed. Review a fresh plan."
                )
            baseline = attached
        target = body.pop("publish_to")
        try:
            publish_to = destination(
                target,
                baseline.get("directory") if isinstance(baseline, dict) else None,
                portable=True,
            )
        except FileExistsError:
            if not plan:
                from .manuscript import check_replay

                check_replay(target, request, baseline)
            raise
    else:
        writable(path)
    result, proposed = prepare(op, body, doc, gen)
    if not plan and proposed != request["proposed_generation"]:
        raise project.Conflict(
            "Inputs or state changed since planning. Review a fresh plan.",
            generation=gen,
        )
    blocked = pending(doc)
    result.update(project_id=doc["project_id"], statistics_pending=blocked)
    if (publish_to and plan) or (baseline is not None and not publish_to):
        from .manuscript import preview

        result["delivery"] = preview(
            doc,
            proposed,
            baseline,
            {issue["plot_id"] for issue in blocked},
            portable=bool(publish_to),
        )
        if baseline is not None:
            body["baseline"] = baseline
        if publish_to:
            body["publish_to"] = result["publish_to"] = str(publish_to)
    if plan:
        apply = dict(
            **body,
            mode="apply",
            expected_project_id=doc["project_id"],
            expected_generation=gen,
            proposed_generation=proposed,
        )
        return dict(
            **result,
            generation=gen,
            proposed_generation=proposed,
            apply_request=dict(**apply, planned_hash=_seal(op, path, apply)),
        )
    if publish_to:
        from .manuscript import release

        released = release(doc, proposed, publish_to, {path: gen}, baseline)
        return {**result, **released}
    if op == "intent":
        from .service import report

        result = dict(
            **report(path, doc, proposed, [project.select(doc, body["plot_id"])]),
            warnings=result["warnings"],
        )
    result["generation"] = project.save(path, doc, gen)
    return result
