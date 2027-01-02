"""Private candidates and a short, generation-checked publication transaction."""

from copy import copy, deepcopy
from pathlib import Path
import os
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from sciplot_core.current import (
    changes,
    display_gaps,
    unit_review,
    external_stats,
    feedback,
    figure,
    linked,
    project,
    publication,
    scale_groups,
    service,
)
from sciplot_core.foundation.strict_json import decode_json
from sciplot_core.current.panel import panel_size, references
from sciplot_core.current.themes import label as style_name
from sciplot_core.current.scene import Panel
from . import (
    revisions,
    sections,
    preferences,
    adjust,
    composer,
    selection,
    gc,
    history,
    invariance,
    lineage,
    derivation,
    previews,
    lifecycle,
    retarget,
)
from .state import initial_context, install, now, read


PROPOSAL_KINDS = (
    "batch",
    "import",
    "retarget",
    "create",
    "adjust",
    "revise",
    "replace",
    "remove",
    "rename",
    "grid",
    "compose",
    "preference",
)


def proposal_dir(study, key):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("Invalid proposal ID.")
    if study.meta.is_symlink() or study.proposals.is_symlink():
        raise ValueError("Linked proposal root.")
    folder = study.proposals / key
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("Unknown proposal.")
    return folder


def load(study, key):
    record = read(proposal_dir(study, key) / "proposal.json")
    if record["proposal_id"] != key:
        raise ValueError("Proposal identity mismatch.")
    if record["status"] == "pending" and project.digest(
        {k: v for k, v in record.items() if k != "proposal_id"}
    )[:32] != read(study.state).get("renewals", {}).get(key, key):
        raise ValueError("The reviewed proposal changed.")
    return record


def pending(study, key, panel=None, expected=None):
    """Read under the study lease. Never substitute the accepted drawing of the same name."""
    record = load(study, key)
    if record["status"] != "pending" or expected not in (None, record["generation"]):
        raise project.Conflict("Reopen the pending proposal.")
    if panel is not None and not record["panels"].get(panel, {}).get("after_size"):
        raise ValueError("Unknown candidate panel.")
    return record


def candidate_document(study, record):
    path = proposal_dir(study, record["proposal_id"]) / "candidate.sciplot"
    raw = study.path(path, ".sciplot").read_bytes()
    doc, gen = project.unpack(raw)
    if not raw.startswith(project.MAGIC):
        raise project.Conflict("请按当前绘图规则重新预览旧提案，然后再采纳。")
    if gen != record["generation"]:
        raise ValueError("Candidate generation mismatch.")
    return doc, raw


def candidate_svg(study, record, name):
    info = record["panels"][name]
    evidence = info["receipt"]
    if "svg_sha256" not in evidence:
        raise project.Conflict("请重新预览包含 SVG 的提案。")
    path = (
        proposal_dir(study, record["proposal_id"])
        / "figures"
        / Path(info["after_png"]).with_suffix(".svg").name
    )
    raw = study.path(path, ".sciplot").read_bytes()
    if previews.sha(raw) != evidence["svg_sha256"]:
        raise project.Conflict("Reviewed artwork changed.")
    previews.audit_svg(raw)
    return raw


def listing(study, *, pending=False):
    rows = [
        load(study, d.name)
        for d in study.proposals.iterdir()
        if re.fullmatch("[0-9a-f]{32}", d.name)
    ]
    return sorted(
        [r for r in rows if not pending or r["status"] == "pending"],
        key=lambda r: r["created_at"],
        reverse=True,
    )


def inputs(study, data, location=()):
    """Resolve only declared study paths, never infer a source from a working directory."""
    if isinstance(data, list):
        for i, item in enumerate(data):
            inputs(study, item, (*location, i))
    elif isinstance(data, dict):
        for key, value in data.items():
            if key in ("source", "script") and isinstance(value, str):
                folder = "prepared" if key == "source" else "scripts"
                try:
                    if key == "source":
                        # Older proposals can name an absolute file inside this study's prepared/.
                        source = Path(value)
                        if source.is_absolute():
                            source = study.path(source, folder).relative_to(study.root)
                        full = study.source(source.as_posix())
                    else:
                        full = study.path(value, folder)
                except (ValueError, OSError) as exc:
                    from .diagnostics import path, rejected

                    field = path((*location, key))
                    message = (
                        str(exc)
                        if not Path(value).is_absolute()
                        else "Use a relative CSV/XLSX or prepared/ path."
                        if key == "source"
                        else "Use a regular file under scripts/."
                    )
                    raise rejected(
                        message,
                        [
                            dict(
                                field=field,
                                actual=value if not Path(value).is_absolute() else "absolute path",
                                expected=(
                                    "relative CSV/XLSX or prepared/ file"
                                    if key == "source"
                                    else "file under scripts/"
                                ),
                                repair=(
                                    f"Check {field} against the explicit study directory. Use a clean relative CSV/XLSX or a prepared/ file."
                                    if key == "source"
                                    else f"Check {field} against the study's scripts/ directory."
                                ),
                            )
                        ],
                    ) from exc
                data[key] = full if key == "source" else str(full)
            elif (
                key == "derived"
                and isinstance(value, dict)
                and {"inputs", "method"} <= value.keys()
            ):
                continue
            elif key not in ("samples", "profiles", "edits", "units"):
                inputs(study, value, (*location, key))


def proposal_fields(kind, body, existing=None):
    """Give the same correction for a malformed proposal in both transports."""
    fields = {
        "batch": "steps",
        "import": "imports",
        "preference": "preference",
        "create": "figures",
        "replace": "figures",
        "adjust": "edits",
        "remove": "panels",
        "rename": "renames",
        "grid": "grid",
        "compose": "cells",
    }
    if not isinstance(kind, str):
        raise ValueError("Choose a proposal kind such as create, adjust or revise.")
    if kind == "retarget":
        from sciplot_core.rendering_contract.journals import profile

        profile(body.get("target_journal"))
        return
    key = fields.get(kind)
    if not key:
        if kind != "revise":
            raise ValueError(
                "Choose create, import, adjust, revise, replace, remove, rename, grid, compose, preference, batch or retarget."
            )
        return
    mapping = key in {"edits", "renames", "preference"}
    if (
        not isinstance(body, dict)
        or not isinstance(body.get(key), dict if mapping else list)
        or (not body[key] and key != "cells")
    ):
        shape = "object" if mapping else "array"
        from .diagnostics import rejected
        from .proposal_review import problem

        message = f"Use kind='{kind}' with {key} as an {shape}."
        issue = problem(
            None,
            "invalid_request",
            message,
            field=key,
            path=key,
            actual="missing"
            if not isinstance(body, dict) or key not in body
            else type(body[key]).__name__,
            expected=shape,
        )
        raise rejected(message, [issue])
    if kind == "compose" and "group" not in body:
        raise ValueError("Use kind='compose' with group and cells.")
    if kind == "create" and existing is not None:
        known = {name.casefold() for name in existing}
        for item in body["figures"]:
            if not isinstance(item, dict):
                raise ValueError("Every entry in figures must be a figure object.")
            name = item.get("name")
            if not isinstance(name, str):
                continue
            if name.casefold() in known:
                raise ValueError(
                    f"Panel {name} already exists. Use kind='adjust' for display edits, kind='revise' for data updates, or kind='replace' to rebuild its structure."
                )
            known.add(name.casefold())


def draw(
    study,
    doc,
    gen,
    req,
    grid,
    paths,
    state,
    grouping=None,
    *,
    intermediate=False,
    review=None,
    submitted=None,
):
    """Use the same in-memory validation for a preflight and a real submission."""
    from .proposal_review import INVALID, Report

    report = review
    if report is None and req["kind"] in ("create", "replace", "adjust"):
        report = Report([])
    if report is not None:
        report.begin(submitted if submitted is not None else req)
    try:
        result = _draw(
            study,
            doc,
            gen,
            req,
            grid,
            paths,
            state,
            grouping,
            intermediate=intermediate,
            review=report,
        )
    except INVALID as exc:
        if review is not None or report is None or isinstance(exc, project.Conflict):
            raise
        names = [r["name"] for r in report.definitions if isinstance(r, dict) and r.get("name")]
        report.problem(None, exc, **({"affected_panels": names} if names else {}))
        report.reject()
    if review is None and report and report.issues:
        report.reject()
    return result


def _draw(study, doc, gen, req, grid, paths, state, grouping, *, intermediate, review):
    kind = req["kind"]
    body = deepcopy(req.get("request", {k: v for k, v in req.items() if k not in _ENVELOPE}))
    if "paper_config" in body:
        body["paper"] = body.pop("paper_config")
    if grouping is not None and kind in {"create", "replace", "revise"}:
        grouping.update(scale_groups.extract(body))
        if kind == "revise" and isinstance(body.get("steps"), list):
            steps = []
            for step in body["steps"]:
                if not isinstance(step, dict):
                    raise ValueError("Supply each revision step as an object.")
                config = scale_groups.extract(step)
                if config.keys() & grouping.keys():
                    raise ValueError("Supply each group table only once per revision.")
                grouping.update(config)
                if not config or step.keys() - {"op"}:
                    steps.append(step)
            if steps or not grouping:
                body["steps"] = steps
            else:
                del body["steps"]
        if kind == "revise" and grouping and not body:
            return None
    existing = previews.panels(doc)
    proposal_fields(kind, body, existing)
    if kind == "import":
        from . import import_panels

        return import_panels.prepare(
            study, doc, grid, paths, state, body, req.get("grid_target", grid[0]["id"])
        )
    if kind == "retarget":
        if set(body) - {"panels", "target_journal"}:
            raise ValueError("Use target_journal and optional panels for retarget.")
        retarget.prepare(doc, grid, state, body)
        validate_grid(grid, doc)
        return
    if kind in {"replace", "rename", "remove"}:
        names = lifecycle.select(kind, body, existing, state, grid)
    if kind == "preference":
        if set(body) - {"preference"}:
            raise ValueError("Use only preference in a preference proposal.")
        return preferences.proposal(doc, body["preference"])
    if kind == "remove":
        lifecycle.remove(doc, grid, names, state)
    elif kind == "rename":
        lifecycle.rename(doc, grid, body["renames"])
    elif kind in ("create", "replace"):
        if kind == "replace" and "grid_target" in req:
            raise ValueError("Replace preserves group order. Use grid to change the group.")
        if "journal" in body:
            body.setdefault("paper", {})["journal"] = body.pop("journal")
        from . import recipes

        from sciplot_core.current.prepare import named_bindings
        from sciplot_core.current import samples
        from sciplot_core.rendering_contract.registry import unified

        clones = recipes.expand(study, doc, body)
        config = body.get("paper", {})
        if "samples" in config and (
            not doc["figures"] or unified(doc["figures"][0]["spec"]["rendering_contract"])
        ):
            config["samples"] = samples.normalized_profiles(config["samples"])
        defaults = preferences.creation(doc, config) if len(clones) < len(body["figures"]) else None

        def author(fig, definition):
            samples.enroll(doc, fig, definition)
            if fig["name"] in clones:
                recipes.overlay(fig, *clones[fig["name"]])
            else:
                defaults(fig, definition)

        from .table_inspect import ordered_source

        for row in body["figures"]:
            ordered_source(row, config, doc.get("paper", {}))
        review.check_references(config, paths, doc.get("paper", {}).get("tables", {}))
        if config:
            body["paper"] = config
        for key, table in config.get("tables", {}).items():
            if isinstance(table, str):
                config["tables"][key] = {"source": table}
        if "paper" in doc and config.get("samples"):
            styles = dict(doc["paper"]["samples"])
            for key, style in config["samples"].items():
                if key in styles and any(styles[key].get(k) != v for k, v in style.items()):
                    raise ValueError("Use revise to change a shared sample profile.")
                styles.setdefault(key, style)
            config["samples"] = styles
        if body.get("script"):
            body["script"] = str(study.path(body["script"], "scripts"))
        from . import media_preflight, proposal_review

        rows = []
        unreported = lineage.unreported_outputs(state)
        for row in body["figures"]:
            try:
                named_bindings(row.get("bindings", {}))
                if unreported:
                    for binding in (row, *row.get("bindings", {}).values(), *row.get("series", [])):
                        if "y_unit_unreported" not in binding and any(
                            source.get("source") in unreported
                            for source in (
                                binding,
                                binding.get("summary", {}),
                                binding.get("replicates", {}),
                            )
                            if isinstance(source, dict)
                        ):
                            binding.setdefault("unit_unreported", True)
                inputs(study, row)
                rows.append(row)
            except proposal_review.INVALID as exc:
                review.problem(
                    row.get("name"), exc, field="bindings" if "bindings" in row else "source"
                )

        for key, table in list(config.get("tables", {}).items()):
            try:
                inputs(study, table)
                path = Path(table["source"]).relative_to(study.root).as_posix()
                if key in paths and paths[key] != path:
                    raise ValueError(f"{key}: refresh the named table before changing its path.")
                paths[key] = path
            except proposal_review.INVALID as exc:
                review.table_error(key, exc)
                del config["tables"][key]
        if review.issues and not config.get("tables"):
            config.pop("tables", None)
            if not config:
                body.pop("paper", None)
        verified = lineage.verified_versions(state, doc)
        replacing = existing if kind == "replace" else None
        if replacing:
            doc["figures"] = [f for name, f in existing.items() if name not in names]
        if any("assets" in row for row in rows):
            media_preflight.scan(doc, rows, review, intermediate=intermediate)
        if review.issues:
            rejected = {
                i["panel_id"] for i in review.issues if i.get("scope") != "table"
            } | review.dependents
            if None in rejected:
                return
            rows = [row for row in rows if row.get("name") not in rejected]
        added, _, cache = service.assemble(
            doc, body, rows, verified=verified, replacing=replacing, author=author, review=review
        )
        if review.issues:
            from .table_inspect import binding_repairs

            binding_repairs(review, rows, cache)
            return
        # Only promote a checked version when the new binding actually consumed it.
        promoted = {}
        for fig in added:
            for src in fig["sources"]:
                key = lineage.table_key(src)
                if "link" in src or key not in state["tables"]:
                    continue
                ref = fig["datasets"][src["dataset_id"]]["provenance"]["sources"][0]
                if ref["sha256"] != state["tables"][key]["sha256"]:
                    if verified.get(key) != ref["sha256"]:
                        raise project.Conflict(f"{key}: rebuild before adding a panel.")
                    promoted[key] = ref["sha256"]
        lineage.record_checks(doc, promoted)
        target = req.get("grid_target", grid[0]["id"])
        group = next((g for g in grid if g["id"] == target), None)
        if not group or not added:
            raise ValueError("Select a grid group and supply figures.")
        if replacing:
            lifecycle.restore_slots(doc, grid, existing, added)
        else:
            group["panels"].extend(f["name"] for f in added)
    elif kind == "adjust":
        authorized = {}
        cache = {}
        for name, edits in body["edits"].items():
            try:
                if name not in existing:
                    raise ValueError(f"Unknown panel {name}.")
                updated, authorized[name] = adjust.apply(study, doc, existing[name], edits, cache)
                doc["figures"][doc["figures"].index(existing[name])] = updated
                if review:
                    review.ready[name] = updated
            except (ValueError, KeyError, TypeError, OSError, IndexError) as exc:
                if not review:
                    raise
                review.problem(name, exc)
        if review and review.issues:
            return authorized
        changes.finalize(doc)
        lifecycle.release_resized(grid, existing, doc, body["edits"])
        if not intermediate:
            validate_grid(grid, doc)
        return authorized
    elif kind == "revise":
        steps = body.get("steps", [body])
        for step in steps:
            if "panel" in step:
                step["plot_id"] = existing[step.pop("panel")]["plot_id"]
            if "op" not in step:
                step["op"] = (
                    "bind" if "profiles" in step else "intent" if "prepared" in step else "revise"
                )
            for row in step.get("refresh", []):
                if "source" not in row:
                    row["source"] = paths[row["table"]]
            inputs(study, step)
            for row in step.get("refresh", []):
                paths[row["table"]] = str(Path(row["source"]).relative_to(study.root))
        old_tracks = composer.defaults(doc)
        changes.prepare("revise", dict(steps=steps), doc, gen)
        if old_tracks != composer.defaults(doc):
            composer.change_journal(grid, doc, old_tracks)
    elif kind == "compose":
        return composer.compose(grid, body["group"], body["cells"], doc, tracks=body.get("tracks"))
    elif kind == "grid":
        groups = body["grid"]
        if any("plate" in g or "tracks" in g for g in groups):
            raise ValueError("Use compose to edit plates.")
        previous = {g["id"] for g in grid}
        for old in grid:
            if "plate" not in old:
                continue
            matches = [g for g in groups if g["id"] == old["id"]]
            if not matches:
                matches = [
                    g
                    for g in groups
                    if g["id"] not in previous
                    and sorted(g["panels"]) == sorted(old["panels"])
                    and "plate" not in g
                ]
            if len(matches) != 1:
                raise ValueError("Clear the plate with compose before removing this group.")
            matches[0]["plate"] = old["plate"]
            if "tracks" in old:
                matches[0]["tracks"] = old["tracks"]
        grid[:] = groups
    else:
        raise ValueError("Choose create, adjust, revise, replace, remove, rename, compose or grid.")
    if not intermediate or kind == "grid":
        validate_grid(grid, doc)
    if kind == "grid":
        for g in grid:
            if sections.reply(g):
                g["section"] = "rebuttal"


def validate_grid(grid, doc):
    if not grid or any(
        set(g) - {"plate", "tracks", "section"} != {"id", "title", "panels"}
        or not isinstance(g["panels"], list)
        or not all(isinstance(g[k], str) and g[k].strip() for k in ("id", "title"))
        for g in grid
    ):
        raise ValueError("Each group needs id, title and panels.")
    composer.validate(grid, doc)
    names = [p for g in grid for p in g["panels"]]
    if len({g["id"] for g in grid}) != len(grid) or sorted(names) != sorted(previews.panels(doc)):
        raise ValueError("Use distinct groups and place each project panel exactly once.")


def check_scale_locks(state, names):
    blocked = sorted(set(names).intersection(state["locked_panels"]))
    if blocked:
        error = ValueError(
            "locked_scale_group_conflict: synchronized range would redraw locked panel(s) "
            + ", ".join(blocked)
        )
        error.reason_code = "locked_scale_group_conflict"
        raise error


def review_kinds(changed, cascade, kind):
    for name in cascade:
        if changed.get(name) != ["presentation"]:
            raise ValueError(f"{name}: unexpected change in a synchronized panel.")
        changed[name] = ["linked_scale_sync"]
    if kind == "replace":
        for name in changed.keys() - cascade.keys():
            changed[name] = ["replaced", *changed[name]]


def check_locks(state, names, grid):
    composer.check_locks(state["locked_panels"], composer.positions(state["grid"]), grid, names)


def properties(fig):
    """Small semantic diff. Do not copy measured arrays into UI messages."""
    panel = Panel(fig)
    result = {
        "panel.size": panel_size(fig),
        "panel.journal": fig["spec"].get("journal", "house"),
        "panel.theme": style_name(fig["spec"]["rendering_contract"]),
        "panel.reference_lines": references(fig),
    }
    for name, axis in panel.axes.items():
        scale = panel.scales[name]
        prefix = name + "."
        result[prefix + "label"] = axis["label"]
        result[prefix + "range"] = scale["domain"]
        if "scale" in axis:
            result[prefix + "scale"] = axis["scale"]
            result[prefix + "direction"] = axis["direction"]
            continue
        result[prefix + "ticks"] = axis["ticks"]
        result[prefix + "padding"] = scale["domain_rule"].get("padding")
    for guide in fig["spec"]["guides"]:
        for k in ("visible", "columns", "location", "order", "labels"):
            result[guide["id"] + "." + k] = guide.get(k)
    for key, layer in panel.layers.items():
        result[f"{key}.label"] = layer["label"]
        result[f"{key}.n"] = len(fig["datasets"][layer["dataset_id"]]["columns"]["x"]["values"])
        for m in layer["marks"]:
            for k, v in m["style"].items():
                result[f"{key}.{m['type']}.{k}"] = v
    return result


def difference(before, after):
    left, right = properties(before) if before else {}, properties(after)
    return [
        dict(field=k, before=left.get(k), after=right.get(k))
        for k in sorted(left.keys() | right.keys())
        if left.get(k) != right.get(k)
    ]


def compare(base, doc, *, restoring=False):
    old, new = previews.panels(base), previews.panels(doc)
    if lifecycle.renames(base, doc):
        return {
            name: ["renamed"]
            for name in sorted(old.keys() | new.keys())
            if old.get(name) != new.get(name)
        }
    changes = {name: ["removed"] for name in old if name not in new}
    for name, fig in new.items():
        before = old.get(name)
        if restoring and before and before["plot_id"] != fig["plot_id"]:
            changes[name] = ["replaced"]
        elif kinds := figure.change_kinds(
            figure.token(before) if before else None, figure.token(fig)
        ):
            changes[name] = kinds
    return changes


def panel_groups(grid):
    return [{k: g[k] for k in ("id", "title", "panels", "section") if k in g} for g in grid]


def submission_target(state, obj):
    """Only a rebuild of the submitted paper and plate also updates the submission."""
    if (
        "rebuild" in obj
        and state.get("submission_generation") == obj["base_generation"]
        and state.get("submission_grid") == obj["base_grid_hash"]
    ):
        return state["submission_hash"]


def scoped_registration_digest(state, scope_paths):
    """Compatibility with proposals that sealed whole script records."""
    scope = set(scope_paths)
    scripts = {
        sid: s
        for sid, s in state["scripts"].items()
        if (set(s.get("outputs", ())) & scope) or s.get("path") in scope
    }
    raw_ids = {rid for s in scripts.values() for rid in s.get("inputs", ())}
    raws = {
        rid: r for rid, r in state["raw_files"].items() if rid in raw_ids or r.get("path") in scope
    }
    return project.digest([raws, scripts])


def tray_warnings(record, before, names):
    placed = {c["panel"] for g in record["grid"] for c in g.get("plate", ()) if "panel" in c}
    for group in before:
        for cell in group.get("plate", ()):
            if (name := cell.get("panel")) in names and name not in placed:
                record["warnings"].append(
                    dict(
                        code="returned_to_tray",
                        panel=name,
                        message=f"{name} 将移回待排托盘，请核对拼版。",
                    )
                )


def follows_plate(obj):
    """Only a plate-neutral adjustment can follow a newer manual layout."""
    return obj["kind"] == "adjust" and not obj.get("plates")


def stale(state, generation, obj, *, registry=True):
    grid_changed = (
        panel_groups(state["grid"]) != panel_groups(obj["grid"])
        if follows_plate(obj)
        else project.digest(state["grid"]) != obj["base_grid_hash"]
    )
    return (
        generation != obj["base_generation"]
        or grid_changed
        or obj.get("submission_hash") != submission_target(state, obj)
        or obj.get("study_id") not in (None, state.get("study_id"))
        or bool(obj.get("conflicts"))
        or (registry and bool(registration_changes(state, obj)))
    )


def registration_changes(state, obj):
    scope = obj.get("registration_scope")
    if isinstance(scope, dict):
        current = lineage.registration(state, scope)
        return {path for path in scope if current[path] != scope[path]}
    # A legacy digest cannot establish independence after a registry change.
    if obj["kind"] == "adjust":
        return set()
    digest = (
        scoped_registration_digest(state, scope)
        if scope is not None
        else project.digest([state["raw_files"], state["scripts"]])
    )
    return set() if digest == obj["registration_hash"] else {"registry"}


def evidence_inputs(state, doc, names, frozen, *, links=None):
    used, _, inputs = dependency_files(state, doc, names, links=links)
    for row in used.values():
        for key in row["tables"]:
            path = derivation.sidecar(state["tables"][key]["path"])
            if path in frozen:
                inputs[path] = frozen[path]
    for f in doc["figures"]:
        if f["name"] in used:
            for item in f.get("derivations", {}).values():
                inputs.update(derivation.inputs(item["receipt"], decode_json(item["text"])))
    return used, inputs


def seal_sources(state, base, doc, record, names):
    """Freeze the producer map, including absent producers, and each panel's read set."""
    if "study_id" in state:
        record["study_id"] = state["study_id"]
    record.pop("panel_inputs", None)
    record.pop("coupled", None)
    if "import_files" in record or "rebuild" in record or record["kind"] == "rollback":
        record.pop("registration_scope", None)
        record["registration_hash"] = project.digest([state["raw_files"], state["scripts"]])
        return
    record["registration_scope"] = lineage.registration(state, record["inputs"])
    record.pop("registration_hash", None)
    if names and record["kind"] in ("create", "adjust", "batch"):
        scoped = dict(state, tables=record["tables"])
        links = lineage.graph(scoped, doc)["panels"]
        record["panel_inputs"] = {}
        groups = []
        if record["kind"] == "adjust":
            record["dependencies"] = panel_dependencies(state, base, names)[0]
        for name in sorted(names):
            used, inputs = evidence_inputs(scoped, doc, [name], record["inputs"], links=links)
            record["panel_inputs"][name] = sorted(inputs)
            if len(used) > 1:
                groups.append(set(used))
        by_id = {f["plot_id"]: f["name"] for f in doc["figures"]}
        for f in doc["figures"]:
            for evidence in f.get("derivations", {}).values():
                groups.append(
                    {f["name"], *(by_id[i] for i in evidence["traces"].values() if i in by_id)}
                )
        for family in scale_groups.FAMILIES:
            for group in doc.get("paper", {}).get(family, {}).values():
                groups.append({target["panel"] for target in group["targets"]})
        members = set(names)
        record["coupled"] = [
            list(g)
            for g in sorted({tuple(sorted(g & members)) for g in groups if len(g & members) > 1})
        ]


def check_base(study, state, obj, *, preview=False, rebinding=False):
    doc, gen = study.document()
    adjust = obj["kind"] == "adjust"
    if paths := registration_changes(state, obj):
        raise project.Conflict("Source registration changed: " + ", ".join(sorted(paths)))
    if stale(state, gen, obj, registry=False):
        raise project.Conflict(
            "Paper or dependencies changed. Propose again from the latest generation."
        )
    check_scale_locks(
        state,
        (name for name, p in obj["panels"].items() if p["change_kinds"] == ["linked_scale_sync"]),
    )
    check_locks(
        state,
        set(obj["panels"]).union(obj["review_panels"], obj.get("upstream_panels", [])),
        state["grid"] if follows_plate(obj) else obj["grid"],
    )
    if "import_files" in obj:
        from . import consolidate

        consolidate.verify(obj["import_files"])
    files = obj["inputs"]
    if adjust or obj.get("dependencies"):
        # A preview may show the accepted snapshot during a refresh. Never
        # publish it without rechecking the actual dependencies, even for
        # proposals saved before the input list was populated.
        if isinstance(obj["dependencies"], dict):
            signature, expected = panel_dependencies(
                state, doc, obj["panels"] if adjust else obj["dependencies"]
            )
        else:
            signature, expected = dependencies(state, doc, obj["panels"], legacy=True)
        if signature != obj["dependencies"]:
            raise project.Conflict("Panel dependencies changed.")
        if preview:
            return
        files = {
            **files,
            **{
                path: None if lineage.frozen_only(study, state, path, digest) else digest
                for path, digest in expected.items()
            },
        }
    if rebinding:
        # A replacement may deliberately reread the same path. Check the successor's
        # complete set of input seals after binding and again under the write lease.
        return doc
    for path, digest in files.items():
        if digest is None:
            if path.startswith(("prepared/", "scripts/", "raw/")):
                missing = study.path(path, Path(path).parts[0], exists=False)
            elif path.endswith(".derivation.json"):
                missing = study.sidecar_path(path)
            else:
                missing = study.table_path(path, exists=False)
            if missing.exists():
                raise project.Conflict(f"{path} changed. Review the new source before proceeding.")
            continue
        actual = lineage.disk_hash(study, path)
        if actual != digest and actual != obj.get("equivalent_inputs", {}).get(path, digest):
            raise project.Conflict(f"{path} changed. Review the prepared data and propose again.")
    return doc


def dependency_files(state, doc, names, *, links=None):
    if links is None:
        links = lineage.graph(state, doc)["panels"]
    pending = list(names)
    used = {}
    for name in pending:
        if name not in used:
            used[name] = links[name]
            pending.extend(links[name]["reviews"])
    files = [
        state[source][key]
        for row in used.values()
        for target, source in (
            ("tables", "tables"),
            ("raw", "raw_files"),
            ("scripts", "scripts"),
        )
        for key in row[target]
    ]
    return used, files, {f["path"]: f["sha256"] for f in files}


def dependencies(state, doc, names, *, legacy=False, links=None):
    used, files, inputs = dependency_files(state, doc, sorted(names), links=links)
    affected = set(used)
    panels = previews.panels(doc)
    profiles = doc.get("paper", {}).get("samples", {})
    scoped = [
        {k: profiles.get(k) for r in used.values() for k in r["samples"]},
        {n: panels[n] for n in affected},
        sorted(affected.intersection(state["locked_panels"]))
        if legacy
        else [
            (family, key, group)
            for family in scale_groups.FAMILIES
            for key, group in sorted(doc.get("paper", {}).get(family, {}).items())
            if any(t["panel"] in affected for t in group["targets"])
        ],
        panel_groups(state["grid"])
        if legacy
        else [
            (g["id"], g["title"], sections.section(g), [n for n in g["panels"] if n in affected])
            for g in state["grid"]
            if affected.intersection(g["panels"])
        ],
        files if legacy else lineage.registration(state, inputs),
    ]
    return project.digest(scoped), inputs


def panel_dependencies(state, doc, names):
    """Keep each original edit seal across splits, including temporarily stale siblings."""
    links = lineage.graph(state, doc)["panels"]
    seals, inputs = {}, {}
    for name in names:
        seals[name], files = dependencies(state, doc, [name], links=links)
        inputs.update(files)
    return seals, inputs


def annotations(ctx, name):
    return project.digest([ctx["panel_notes"].get(name), ctx.get("panel_pins", {}).get(name)])


def palette_request(data):
    from sciplot_core.rendering_contract.palettes import swatches

    name = data.get("palette")
    if not isinstance(name, str) or not data.get("base_generation"):
        raise ValueError("Choose a built-in palette for the current generation.")
    swatches(name)
    return dict(
        op="propose",
        kind="palette",
        palette=name,
        base_generation=data["base_generation"],
        title="论文色卡 · " + name,
        agent="SciPlot",
    )


def _check_theme_science(base, doc):
    def science(document):
        return {f["plot_id"]: figure.token(f)["scientific_hash"] for f in document["figures"]}

    before, after = science(base), science(doc)
    if before != after:
        changed = {
            f["name"]
            for document in (base, doc)
            for f in document["figures"]
            if before.get(f["plot_id"]) != after.get(f["plot_id"])
        }
        names = "、".join(sorted(changed))
        raise ValueError(f"切换主题会改变以下分图的科学来源或成员：{names}。请先单独审阅来源更新。")


_ENVELOPE = {
    "op",
    "kind",
    "request",
    "agent",
    "note",
    "title",
    "grid_target",
    "proposal_id",
    "base_generation",
    "base_grid_hash",
    "resolve_pins",
}


def _check_body(req, review):
    """An old request wrapper owns the body. Never discard competing top-level input."""
    from .diagnostics import rejected
    from .proposal_review import problem

    body = req.get("request", req)
    issues = []

    def conflict(path, related):
        message = "Choose one definition and remove the conflicting field."
        issues.append(
            problem(
                None,
                "conflicting_fields",
                message,
                field=path,
                path=path,
                related_path=related,
                expected="one definition",
            )
        )

    prefix = "request." if "request" in req else ""
    if prefix:
        if not isinstance(body, dict):
            raise ValueError("Use an object for the request.")
        for key in req:
            if key not in _ENVELOPE:
                alt = {"paper": "paper_config", "paper_config": "paper"}.get(key)
                other = key if key in body else alt if alt in body else None
                if other is None or project.encode(body[other]) != project.encode(req[key]):
                    conflict(key, prefix + other if other else "request")
        if "kind" in body and body["kind"] != req["kind"]:
            conflict("kind", "request.kind")
        if (
            "resolve_pins" in body
            and "resolve_pins" in req
            and body["resolve_pins"] != req["resolve_pins"]
        ):
            conflict("resolve_pins", "request.resolve_pins")
    if (
        "paper_config" in body
        and "paper" in body
        and project.encode(body["paper"]) != project.encode(body["paper_config"])
    ):
        conflict(prefix + "paper_config", prefix + "paper")
    if req["kind"] == "adjust":
        if "edits" in body:
            for key in ("panel", "ops", "patch"):
                if key in body:
                    conflict(prefix + key, prefix + "edits")
        elif "ops" in body and "patch" in body:
            conflict(prefix + "patch", prefix + "ops")
    if issues:
        if review:
            # Envelope diagnostics already address the whole request, including its wrapper.
            if review.step is None:
                review.wrapper = ""
            review.issues.extend(issues)
            return False
        raise rejected(issues[0]["message"], issues)
    return True


def _adjust_body(body):
    if "figures" in body:
        raise ValueError(
            "kind=adjust rejects figures. Use panel with ops/patch or edits. "
            'Example {"kind":"adjust","panel":"Fig1a","patch":{"axis:main:y.limits":[0,100]}}'
        )
    if body.keys() & {"panel", "ops", "patch"}:
        if "panel" not in body or not body.keys() & {"ops", "patch"}:
            raise ValueError("Use edits or one panel and ops/patch.")
        body["edits"] = {body.pop("panel"): body.pop("ops" if "ops" in body else "patch")}
    proposal_fields("adjust", body)


def direct_sources(study, doc, tables, affected):
    """Apply the same direct-table unit checks to first proposals and review edits."""
    used = {
        lineage.table_key(src)
        for fig in doc["figures"]
        if fig["name"] in affected
        for src in fig["sources"]
    }
    direct = {
        k
        for k in used
        if tables[k]["path"] in study.source_stamps
        and not tables[k]["path"].startswith("prepared/")
    }
    if direct:
        # A missing header is not permission to adopt a rule's default unit.
        for issue in unit_review.pending(doc["figures"], undeclared_only=True):
            if issue["table"] in direct and set(issue["panels"]).intersection(affected):
                raise ValueError(
                    f"Confirm the unit for column {issue['column']} ({issue['header']}) "
                    "in the source or supply its axis unit explicitly. "
                    "Use registered prepared/ data for unreported units."
                )
    return direct


def propose(study, req, renderer=None, *, rebuild=None, review=None, workbench_theme=False):
    study = copy(study)
    study.source_stamps = {}
    identity = study.fresh_identity() if req.get("kind") == "create" else None
    creating = identity is not None
    submitted = req
    if not _check_body(req, review):
        return
    body = req.get("request", req)
    candidate = "proposal_id" in req
    if "proposal_id" in req.get("request", {}):
        raise ValueError("Pass proposal_id at the top level.")
    if candidate and req["kind"] not in revisions.CANDIDATE_KINDS:
        raise ValueError(
            "Edit a pending proposal with adjust, replace, revise, remove, rename or batch."
        )
    from . import review_edit

    targets = set()
    if creating:
        state = study.initial_state(None, [])
        ctx, base, gen = initial_context(state), project.new(), None
    else:
        with study.locked(readonly=review is not None):
            state, ctx = read(study.state), read(study.context)
            base, gen = study.document()
            if not candidate and not rebuild and req["kind"] in revisions.CANDIDATE_KINDS:
                names = lifecycle.targets(req["kind"], body)
                if isinstance(names, list) and all(isinstance(n, str) for n in names):
                    targets = set(names)
                if (
                    gen
                    and req.get("base_generation") == gen
                    and targets <= previews.panels(base).keys()
                ):
                    targets.clear()  # Explicit accepted-paper repair.
                if key := review_edit.resolve(study, state, gen, targets):
                    req = dict(req, proposal_id=key)
                    candidate = True
    if "resolve_pins" in req or "resolve_pins" in body:
        if not candidate and (req["kind"] not in revisions.KINDS or rebuild):
            raise ValueError("resolve_pins requires adjust, replace or revise.")
        req = deepcopy(req)
        selection = req.pop("resolve_pins", None)
        if "request" in req and "resolve_pins" in req["request"]:
            selection = req["request"].pop("resolve_pins")
        resolution = dict(resolve_pins=selection)
    else:
        resolution = {}
    if not candidate and req.get("base_generation", gen) != gen:
        raise project.Conflict("Reopen the current paper.")
    if "base_grid_hash" in req and req["base_grid_hash"] != project.digest(state["grid"]):
        raise project.Conflict("图组已更新，请重新确认位置。")
    doc, grid = rebuild[0] if rebuild else deepcopy(base), deepcopy(state["grid"])
    paths = {k: v["path"] for k, v in state["tables"].items()}
    if req["kind"] == "adjust":
        req = deepcopy(req)
        body = req.get("request", req)
        _adjust_body(body)
        check_locks(state, body["edits"], grid)
    if candidate:
        return review_edit.update(
            study, req, resolution, renderer, review, submitted=submitted, targets=targets
        )
    cascade = rebuild[3] if rebuild else {}
    imported = None
    if req["kind"] == "batch":
        steps, imported = batch(
            study, doc, gen, body, grid, paths, state, review=review, wrapped="request" in req
        )
        if review and review.issues:
            return
    elif req["kind"] == "import":
        imported = draw(study, doc, gen, req, grid, paths, state)
        validate_grid(grid, doc)
    elif req["kind"] == "palette":
        from sciplot_core.current.themes import switch_palette

        switch_palette(doc, palette_request(req)["palette"], state["locked_panels"])
        validate_grid(grid, doc)
    elif req["kind"] == "rollback":
        doc, row = history.restore(study, req["history_id"], base)
        grid, paths = row["grid"], row["paths"]
        validate_grid(grid, doc)
        title = str(row["title"])
        if title.startswith("回退至「"):
            title = f"{row['created_at'][:19].replace('T', ' ')} UTC 的回退"
        req = dict(req, title=f"回退至「{title}」之前", agent="SciPlot")
    elif not rebuild:
        if req["kind"] in {
            "create",
            "replace",
            "revise",
            "adjust",
            "remove",
            "preference",
            "retarget",
        }:
            grouping = {}
            scale_groups.release(doc)
            authorized = draw(
                study,
                doc,
                gen,
                req,
                grid,
                paths,
                state,
                grouping,
                review=review,
                submitted=submitted,
            )
            if review and review.issues:
                return
            cascade = scale_groups.synchronize(base, doc, grouping)
            if req["kind"] == "adjust":
                authorized.update(cascade)
        else:
            authorized = draw(study, doc, gen, req, grid, paths, state)
    check_scale_locks(state, cascade)
    affected = compare(base, doc, restoring=req["kind"] in ("rollback", "batch"))
    tables = lineage.tables(doc, paths)
    if creating and (
        not tables
        or any(Path(t["path"]).suffix.casefold() not in {".csv", ".xlsx"} for t in tables.values())
    ):
        raise ValueError("Choose a clean relative CSV/XLSX or initialize the study first.")
    direct = direct_sources(study, doc, tables, affected)
    evidence = (
        {}
        if imported
        else derivation.freeze(study, state, base, doc, tables, affected, req["kind"])
    )
    if workbench_theme:
        # A re-registered method can change the evidence even when measurements match.
        _check_theme_science(base, doc)
    affected = compare(base, doc, restoring=req["kind"] in ("rollback", "batch"))
    moves = lifecycle.moves_by_id(base, doc)
    reuse = bool(moves and lifecycle.renames(base, doc))
    pending = external_stats.pending(doc)
    before = external_stats.pending(base)
    reviews = sorted({row["name"] for row in pending if row not in before})
    check_locks(state, set(affected).union(reviews), grid)
    if doc == base and grid == state["grid"] and req["kind"] != "preference":
        raise ValueError("No change to review.")
    added = {
        lineage.table_key(src)
        for f in doc["figures"]
        if affected.get(f["name"]) == ["added"]
        for src in f["sources"]
    }
    changed_figures = [f for f in doc["figures"] if f["name"] in affected]
    from . import consistency

    if review:
        review.consistency = consistency.by_panel(doc, affected)
        review.ready.update({f["name"]: f for f in changed_figures})
        review.check_capacity(doc, base)
        return
    if any(f["spec"].get("resources") for f in doc["figures"]):
        from .proposal_review import Report

        capacity = Report([])
        capacity.check_capacity(doc, base)
        if capacity.issues:
            capacity.reject()
    inputs_used = {
        v["path"]: v["sha256"]
        for k, v in tables.items()
        if k in added or v != state["tables"].get(k)
    }
    record = dict(
        status="pending",
        kind=req["kind"],
        title=req.get("title", req["kind"]),
        agent=req.get("agent", "AI"),
        note=req.get("note", ""),
        created_at=now(),
        nonce=uuid4().hex,
        base_generation=gen,
        base_grid_hash=project.digest(state["grid"]),
        grid=grid,
        annotations={n: annotations(ctx, n) for n in affected},
        registration_hash=project.digest([state["raw_files"], state["scripts"]]),
        panels={},
        review_panels=reviews,
        tables=tables,
        inputs=inputs_used,
        warnings=[
            dict(code="statistics_pending", message=f"{name} 的统计表需要复核") for name in reviews
        ],
    )
    if imported:
        for batch_info in imported.batches:
            for name in batch_info["frozen_only"]:
                record["warnings"].append(
                    dict(
                        code="frozen_only",
                        message=f"{name}: source file unavailable. Using accepted observations.",
                    )
                )
    if req["kind"] in revisions.KINDS and not rebuild:
        # A theme-only review must retain all comments.
        scope = () if workbench_theme else affected.keys() - cascade.keys()
        record["resolution"] = revisions.freeze(ctx, scope, resolution)
    if req["kind"] == "batch":
        record["steps"] = steps
    if req["kind"] == "retarget":
        record["retarget"] = retarget.proof(base, doc, body)
    if req["kind"] == "preference":
        record["preference"] = authorized
    if req["kind"] in ("create", "replace"):
        for panel in doc["figures"]:
            views = panel.get("recipe_origin", {}).get("review_annotations")
            if panel["name"] in affected and views:
                record["warnings"].append(
                    dict(
                        code="recipe_annotations",
                        panel=panel["name"],
                        views=views,
                        message="Provide new annotations in view overrides. The source panel's evidence was not copied.",
                    )
                )
    if moves:
        record["renames"] = moves
    review_kinds(affected, cascade, req["kind"])
    if req["kind"] in {"adjust", "replace", "revise", "batch"}:
        tray_warnings(record, state["grid"], affected.keys() & previews.panels(doc).keys())
    if rebuild:
        record["rebuild"] = rebuild[1]
        record["upstream_panels"] = sorted(
            {n for d in rebuild[2].values() for n in d["direct_panels"] + d["review_panels"]}
        )
        for item in rebuild[2].values():
            if inputs_used.get(item["path"]) != item["actual"]:
                raise project.Conflict("Input changed while preparing rebuild.")
        record["inputs"].update(
            {
                v["path"]: v["sha256"]
                for container in (state["scripts"], state["raw_files"])
                for v in container.values()
            }
        )
        for v in tables.values():
            record["inputs"].setdefault(v["path"], v["sha256"])
    if req["kind"] == "rollback":
        history.guard_inputs(study, record)
        if row.get("annotations"):
            record["restore_annotations"] = {
                key: {n: v for n, v in values.items() if n in previews.panels(doc)}
                for key, values in row["annotations"].items()
            }
    if (
        req["kind"] in {"create", "replace", "revise", "batch", "retarget", "palette"}
        and not rebuild
        and not imported
    ):
        _, _, inputs = dependency_files(
            dict(state, tables=tables), doc, sorted(affected.keys() & previews.panels(doc).keys())
        )
        record["inputs"].update(inputs)
    if req["kind"] == "remove" and cascade:
        record["inputs"].update(dependency_files(state, doc, cascade)[2])
    if req["kind"] == "adjust":
        record["edits"] = req.get("request", req)["edits"]
        _, _, linked_files = dependency_files(state, base, affected)
        record["inputs"].update(linked_files)
    if req["kind"] in ("adjust", "revise") and state.get("equivalent_inputs"):
        # Seal equivalence against the proposed bindings. A later rebuild of the
        # current paper cannot vouch for a new column used only in the proposal.
        alternatives = lineage.alternatives(state, doc, tables, record["inputs"])
        if alternatives:
            record["equivalent_inputs"] = alternatives
    record["inputs"].update(evidence)
    if state.get("import_batches") and not imported:
        for path, digest in record["inputs"].items():
            if lineage.frozen_only(study, state, path, digest):
                record["inputs"][path] = None
    if grid != state["grid"] and req["kind"] in (
        "adjust",
        "import",
        "grid",
        "batch",
        "retarget",
        "rollback",
        "compose",
        "remove",
        "rename",
        "replace",
    ):
        record["before_grid"] = state["grid"]
        if plates := composer.difference(state["grid"], grid):
            record["plates"] = plates
    with (
        TemporaryDirectory(dir=study.root if creating else study.meta, prefix=".candidate-") as tmp,
        publication.worker(renderer) as worker,
    ):
        folder = Path(tmp) / "review"
        folder.mkdir()
        paint_study = copy(study)
        if creating:
            paint_study.meta = Path(tmp)
        if imported:
            from . import consolidate

            consolidate.seal(imported, record, folder, study, state)
        if affected:
            for child in ("figures", "before", "after"):
                (folder / child).mkdir()
        old, new = previews.panels(base), previews.panels(doc)
        formats = ()
        if target := submission_target(state, record):
            record["submission_hash"] = target
            formats = state["submission_formats"]

        # Return a read-only view of the final painted IR. Keep sealed records unchanged.
        readback = {name: {} for name in affected if name in new and not reuse}

        def render_pair(lane, name):
            prev, f = old.get(name), new.get(name)
            before = None
            if prev:
                previews.link_bytes(
                    previews.svg_path(study, base, prev), state.get("renders", {}).get(name, {})
                )
                before = previews.render(
                    study, base, prev, lane, state.get("renders", {}).get(name)
                )[1]
            if not f:
                return before, None
            dest = folder / "figures" / previews.pdf_path(study, doc, f).stem
            if reuse:
                original = next(o for o in old.values() if o["plot_id"] == f["plot_id"])
                return before, lifecycle.reuse(study, base, original, f, state, lane, dest)
            return before, render_candidate(
                paint_study, doc, f, lane, dest, req["kind"], formats, readback[name]
            )

        painted = paint_panels(worker, affected, render_pair, submitted) if affected else []
        if doc == base:
            record["generation"] = gen
        else:
            raw, record["generation"] = project.pack(doc)
            project.unpack(raw)
            (folder / "candidate.sciplot").write_bytes(raw)
        seal_sources(state, base, doc, record, affected.keys() & new.keys())
        comparisons = consistency.by_panel(doc, affected)
        for (name, kinds), (old_image, output) in zip(affected.items(), painted, strict=True):
            prev, f = old.get(name), new.get(name)
            slug = previews.pdf_path(study, doc if f else base, f or prev).stem
            before = f"before/{slug}.png"
            if prev:
                (folder / before).write_bytes(old_image)
                before_hash = previews.sha(old_image)
            if not f:
                record["panels"][name] = dict(
                    change_kinds=kinds,
                    before_size=panel_size(prev),
                    after_size=None,
                    before_png=before,
                    before_sha256=before_hash,
                    changes=[],
                    warnings=[],
                )
                continue
            proof = (
                (prev, authorized[name], state["grid"], old_image)
                if req["kind"] == "adjust"
                else None
            )
            record_panel(
                record,
                folder,
                f,
                prev,
                kinds,
                slug,
                before_hash if prev else None,
                output,
                comparisons,
                reuse=reuse,
                proof=proof,
            )
        key = record["proposal_id"] = project.digest(record)[:32]
        (folder / "proposal.json").write_bytes(project.encode(record))
        receipt = receipt_for(record, changed_figures, state, readback, direct)
        if creating:
            study.publish_first(
                state,
                ctx,
                folder,
                key,
                identity,
                lambda: check_base(study, state, record, preview=True),
            )
            notices = []
            receipt["initialized"] = True
            from . import recent

            try:
                recent.papers(study, state["title"])
            except (ValueError, OSError):
                notices.append(
                    dict(
                        code="recent_unavailable",
                        message="Proposal saved. Open this study by path.",
                    )
                )
        else:
            with study.locked():
                latest = read(study.state)
                if latest.get("study_id") != state.get("study_id"):
                    raise project.Conflict("Study changed before publication.")
                check_base(study, latest, record, preview=True)
                if review_edit.resolve(study, latest, gen, targets):
                    raise project.Conflict("Review selection changed during proposal.")
                notices = profile_advice(study, latest, record, doc)
                with study.publish():
                    os.replace(folder, study.proposals / key)
    receipt["warnings"] = record["warnings"] + notices
    return receipt


def record_panel(
    record,
    folder,
    f,
    prev,
    kinds,
    slug,
    before_hash,
    output,
    comparisons,
    *,
    reuse=False,
    proof=None,
):
    from . import consistency
    from sciplot_core.current.series import BAR_NOTICE_CODES

    name = f["name"]
    before, after = f"before/{slug}.png", f"after/{slug}.png"
    pdf, image, receipt = output
    receipt = dict(receipt)
    correction = receipt.pop("layout_repair", None)
    # Reused previews may have had other peers or a different panel name.
    soft = [
        w
        for w in receipt.get("soft_warnings", [])
        if w["code"] not in {consistency.DRIFT, consistency.SCALE, *BAR_NOTICE_CODES}
    ]
    if soft or name in comparisons or "soft_warnings" in receipt:
        receipt = dict(receipt, soft_warnings=soft + comparisons.get(name, []))
    (folder / after).write_bytes(image)
    (folder / "figures" / (slug + ".pdf")).write_bytes(pdf)
    record["warnings"].extend(receipt["warnings"])
    record["panels"][name] = dict(
        change_kinds=kinds,
        before_size=panel_size(prev) if prev else None,
        after_size=panel_size(f),
        has_derivation=derivation.has_cards(f),
        changes=[] if reuse else difference(prev, f),
        before_png=before if prev else None,
        before_sha256=before_hash if prev else None,
        after_png=after,
        receipt=receipt,
        warnings=receipt["warnings"],
    )
    # Preserve native warnings. Only a deliberately cropped trace in
    # an explicit zoom is expected to have vertices outside its window.
    zoom_layers = feedback.zoom_layers(f)
    if zoom_layers:
        record["panels"][name]["zoom_layers"] = zoom_layers
    from sciplot_core.current.clearance import resolution as resolved

    if repair_record := correction or resolved(f["spec"]):
        record["panels"][name]["layout_repair"] = repair_record
    if proof:
        original, targets, grid, old_image = proof
        report = invariance.proof(original, f, targets, grid, record["grid"], old_image, image)
        record.setdefault("invariance_report", {})[name] = report
        if report["unexpected_drift"]:
            record["warnings"].append(
                dict(code="unexpected_drift", panel=name, message=f"{name} · 请复核联动变化")
            )


def render_candidate(study, doc, f, lane, dest, kind, formats, readback):
    return previews.render(
        study,
        doc,
        f,
        lane,
        readback=readback,
        vector=dest.with_suffix(".svg"),
        review=kind not in {"rollback", "import", "rename"},
        tiff=dest.with_suffix(".tiff") if "tiff" in formats else None,
    )


def paint_panels(worker, names, render, submitted):
    """Report all measured conflicts in submission order before publishing any panel."""
    from sciplot_core.plot_backends.managed import NativeLayoutConflict
    from .proposal_review import Report, layout_problems

    def attempt(lane, name):
        try:
            return render(lane, name)
        except NativeLayoutConflict as exc:
            return exc

    results = previews.batch(worker, names, attempt)
    failures = [
        (n, r) for n, r in zip(names, results, strict=True) if isinstance(r, NativeLayoutConflict)
    ]
    if failures:
        report = Report([])
        report.begin(submitted)
        for name, exc in failures:
            report.issues.extend(layout_problems(name, exc.issues))
        report.locate()
        error = failures[0][1]
        error.issues = report.issues
        error.state = "unchanged"
        raise error
    return results


def profile_advice(study, state, record, doc, *, replacing=None):
    """Compare simultaneous additions without changing a seal or reserving a profile."""
    if not selection.additions(record) or not doc.get("paper", {}).get("samples"):
        return []
    incoming, profiles = selection.review_profiles(doc, record["panels"])
    if not profiles:
        return []
    notices, scanned = [], {}
    try:
        for peer in listing(study, pending=True):
            key = peer["proposal_id"]
            if key == replacing or not selection.additions(peer):
                continue
            status = selection.status(study, state, record["base_generation"], peer, scanned)
            if status["stale"]:
                continue
            source, _ = candidate_document(study, peer)
            names = peer["panels"].keys() - status["blocked_panels"].keys()
            existing, other = selection.review_profiles(source, names)
            if diff := selection.profile_differences(other, profiles):
                notices.append(selection.profile_notice(key, diff, existing, incoming))
    except (ValueError, OSError, KeyError):
        notices.append(dict(code="profile_comparison_incomplete", message="部分待审候选无法核对。"))
    return notices


def receipt_for(record, changed_figures, state, readback, direct, *, added_names=None):
    from .inspection import edit_targets

    # Advisory only. Registration is optional and cannot prove scientific intent.
    unlinked = {}
    if state["raw_files"] or state["scripts"]:
        outputs = {p for script in state["scripts"].values() for p in script["outputs"]}
        for f in changed_figures:
            files = {record["tables"][lineage.table_key(s)]["path"] for s in f["sources"]}
            if missing := sorted(files - outputs):
                unlinked[f["name"]] = missing
    issues = [
        f"{n} · {code}"
        for n, row in record["panels"].items()
        for code in feedback.layout_issues(row)
    ]
    soft = {
        name: hints
        for name, row in record["panels"].items()
        if (hints := row.get("receipt", {}).get("soft_warnings"))
    }
    added = [
        f
        for f in changed_figures
        if record["panels"][f["name"]]["change_kinds"] == ["added"]
        and (added_names is None or f["name"] in added_names)
    ]
    addresses = {f["name"]: edit_targets(f) for f in added[:6]}
    receipt = dict(
        record,
        **({"projection": readback} if readback else {}),
        **({"edit_targets": addresses} if addresses else {}),
        **({"edit_target_panel_count": len(added)} if len(added) > len(addresses) else {}),
        **({"unlinked_tables": unlinked} if unlinked else {}),
        **unit_review.receipt(changed_figures),
        **display_gaps.receipt(changed_figures),
        layout_ok=not issues,
        soft_warnings=soft,
        **({"layout_issues": issues} if issues else {}),
    )
    if direct:
        receipt["direct_sources"] = lineage.direct_receipts(
            changed_figures, record["tables"], direct
        )
        if len(direct) > len(receipt["direct_sources"]):
            receipt["direct_source_count"] = len(direct)
    return receipt


def artifact(study, obj, name, side):
    if side not in ("before", "after", "figures"):
        raise ValueError("Unknown proposal view.")
    info = obj["panels"][name]
    receipt = info.get("receipt", {})
    if side == "figures":
        path = "figures/" + Path(info["after_png"]).stem + ".pdf"
        digest = receipt["pdf_sha256"]
    else:
        path = info.get(side + "_png")
        if not path:
            raise ValueError("No such preview.")
        digest = info["before_sha256"] if side == "before" else receipt["png_sha256"]
    if not path or Path(path).parent != Path(side):
        raise ValueError("No such preview.")
    raw = study.path(f".sciplot/proposals/{obj['proposal_id']}/{path}", ".sciplot").read_bytes()
    if previews.sha(raw) != digest:
        raise ValueError("Reviewed files changed.")
    return raw


def preview(study, proposal_id, panels=None, *, renderer=None):
    """Snapshot digest-verified candidate PDFs. Release the read lock before rasterizing."""
    with study.locked(readonly=True):
        record = load(study, proposal_id)
        if record["status"] != "pending":
            raise ValueError("Choose a pending proposal.")
        candidates = {k: v for k, v in record["panels"].items() if v.get("after_png")}
        if not candidates:
            raise ValueError("This proposal has no candidate panel PDFs.")
        if panels is None:
            order = [n for group in record["grid"] for n in group["panels"] if n in candidates]
            panels = list(dict.fromkeys([*order, *candidates]))[:6]
        if not (
            isinstance(panels, list)
            and 1 <= len(panels) <= 6
            and all(isinstance(n, str) and n in candidates for n in panels)
            and len(set(panels)) == len(panels)
        ):
            raise ValueError("Select one to six distinct candidate panel names from this proposal.")
        items = []
        for name in panels:
            width, height = map(float, candidates[name]["after_size"].split("x"))
            items.append((name, artifact(study, record, name, "figures"), width, height))
    with publication.worker(renderer) as worker:
        raw, info = worker.contact_sheet(items)
    return raw, dict(info, total_panels=len(candidates))


def stage_accept(study, state, base, obj, folder, renderer, restore, projected=None):
    """Validate private artifacts and prepare expensive derived outputs without a write lease."""
    files = {}
    if "submission_hash" in obj and "submission_keys" not in state:
        from .exports import Publication, location

        state["submission_keys"] = Publication(
            study,
            state,
            base,
            set(state["submission_formats"]),
            location(study, state, "submission"),
            {},
        ).keys
    doc = base
    if obj["generation"] and obj["generation"] != obj["base_generation"]:
        doc, raw = projected or candidate_document(study, obj)
        linked.validate_links(doc)
        files[study.file] = raw
    validate_grid(obj["grid"], doc)
    if obj["kind"] in ("create", "replace"):
        for fig in doc["figures"]:
            if fig["name"] not in obj["panels"]:
                continue
            for src in fig["sources"]:
                path = obj["tables"][lineage.table_key(src)]["path"]
                if path not in obj["inputs"]:
                    raise project.Conflict(f"Review the new binding for {path} before accepting.")
    if lineage.ambiguous(study, state, doc):
        raise project.Conflict("Rebind ambiguous prepared paths before accepting.")
    expected = {n: r["change_kinds"] for n, r in obj["panels"].items()}
    actual = compare(base, doc, restoring=obj["kind"] in ("rollback", "batch"))
    review_kinds(
        actual, {k: True for k, v in expected.items() if v == ["linked_scale_sync"]}, obj["kind"]
    )
    if actual != expected or lifecycle.moves_by_id(base, doc) != obj.get("renames", {}):
        raise ValueError("Changed panels do not match the review.")
    figures = previews.panels(doc)
    for name, info in obj["panels"].items():
        if name not in figures:
            state.get("renders", {}).pop(name, None)
            continue
        f = figures[name]
        evidence = info["receipt"]
        if (
            not previews.matches_ir(f, evidence["ir_hash"])
            or evidence["publication_qa"] != "passed"
            or evidence["scientific_audit"] != "passed"
        ):
            raise ValueError(f"Unaudited panel: {name}. Reopen and review a current proof.")
        files[previews.pdf_path(study, doc, f)] = artifact(study, obj, name, "figures")
        files[study.meta / "cache" / (evidence["pdf_sha256"] + ".png")] = artifact(
            study, obj, name, "after"
        )
        raw = candidate_svg(study, obj, name)
        files[previews.svg_path(study, doc, f)] = raw
        files[previews.vector_path(study, evidence)] = raw + previews.vector_seal(
            evidence, evidence["svg_sha256"]
        )
        state.setdefault("renders", {})[name] = evidence
    lifecycle.stage_prints(study, state, base, doc, files, renderer)
    previous = None
    if "submission_hash" in obj:
        from .exports import cascade

        previous = cascade(study, state, doc, obj, folder, files, renderer, restore)
    return doc, files, previous


def prepare_panel_files(study, state, base, doc, changed, files):
    """Verify both originals before installing either. Resolve slug moves as a set."""
    old, new = previews.panels(base), previews.panels(doc)
    for locate in (previews.pdf_path, previews.svg_path):
        sources = {name: locate(study, base, f) for name, f in old.items()}
        targets = {name: locate(study, doc, f) for name, f in new.items()}
        owned = set(sources.values())
        kept = set(targets.values())
        if len(kept) != len(targets):
            raise project.Conflict("Panel filenames collide.")
        for name, source in sources.items():
            target = targets.get(name)
            if source == target and name not in changed:
                continue
            receipt = state.get("renders", {}).get(name, {})
            raw = previews.link_bytes(source, receipt)
            if source not in kept and raw is not None:
                files[source] = None
            if target and target not in files:
                if raw is None and locate is previews.svg_path and receipt.get("svg_sha256"):
                    raw = previews.read_vector(
                        study, previews.vector_path(study, receipt), receipt, persist=False
                    )
                    if raw:
                        raw = raw.rpartition(previews.SEAL_PREFIX)[0]
                        if previews.sha(raw) != receipt["svg_sha256"]:
                            raise project.Conflict("Unverified SVG.")
                if raw is None:
                    raise project.Conflict(f"Missing {source.name}. Sync first.")
                files[target] = raw
        for path in kept - owned:
            if path.exists():
                raise project.Conflict(f"{path.suffix[1:].upper()} already exists: {path.name}")


def decide(
    study,
    key,
    *,
    accept,
    reason="",
    renderer=None,
    restore=False,
    interactive=False,
    options=None,
    temp=None,
):
    files = {}
    remainder = None
    projected = None
    if accept:
        with study.locked():
            original = obj = pending(study, key)
            if obj["kind"] == "preference" and not interactive:
                raise ValueError("Only a human review in the Workbench can accept preferences.")
            snapshot = read(study.state)
            names = selection.validate(study, snapshot, original, options or {}, interactive)
            if len(names) < len(obj["panels"]):
                source, reviewed_raw = candidate_document(study, original)
                scoped = selection.scoped(snapshot, study.document()[0], source, original)
                obj = selection.narrow(scoped, names)
            base = check_base(study, snapshot, obj)
        if obj is not original:
            obj, doc, raw = selection.project_review(
                snapshot, base, obj["base_generation"], scoped, source, names
            )
            projected = doc, raw
            left = [n for n in original["panels"] if n not in names]
            after = dict(snapshot, tables=obj["tables"], grid=obj["grid"])
            remainder, _, raw = selection.project_review(
                after, doc, obj["generation"], scoped, source, left
            )
            successor = selection.remainder(study, temp / "remainder", original, remainder, raw)
            files[study.proposals / successor] = temp / "remainder"
        doc, staged, previous = stage_accept(
            study,
            snapshot,
            base,
            obj,
            proposal_dir(study, key),
            renderer,
            restore,
            projected,
        )
        files.update(staged)
        if not interactive and doc.get("paper", {}).get("preferences") != base.get("paper", {}).get(
            "preferences"
        ):
            raise ValueError("Confirm changes to plotting preferences in the Workbench.")
    with study.locked():
        folder = proposal_dir(study, key)
        current = load(study, key)
        if current["status"] != "pending" or (accept and current != original):
            raise project.Conflict("Review is no longer current.")
        if not accept:
            obj = current
        ctx = read(study.context)
        resolved = 0
        if ctx["selected_proposal"] == key:
            ctx["selected_proposal"] = successor if remainder else None
            if remainder and ctx["selected_panel"] not in remainder["panels"]:
                ctx["selected_panel"] = None
            if not accept:
                ctx["selected_panel"] = None
            files[study.context] = ctx
        state = read(study.state)
        if accept:
            selection.validate(study, state, original, options or {}, interactive)
            if study.file in staged:
                expected = reviewed_raw if projected else staged[study.file]
                if study.path(folder / "candidate.sciplot", ".sciplot").read_bytes() != expected:
                    raise project.Conflict("The reviewed candidate changed during acceptance.")
        if state.get("renewals", {}).pop(key, None):
            files[study.state] = state
        if accept:
            check_base(study, state, obj)
            if follows_plate(obj) and obj["grid"] != state["grid"]:
                try:
                    composer.validate(state["grid"], doc)
                except ValueError as exc:
                    raise project.Conflict(f"Plate changed during review: {exc}") from exc
                obj["grid"] = state["grid"]
            if "submission_hash" in obj:
                from .exports import verify_submission

                root, current_files = verify_submission(study, state, restore)
                if current_files != previous:
                    raise project.Conflict("Submission changed during recovery.")
                state.update({k: v for k, v in snapshot.items() if k.startswith("submission_")})
            prepare_panel_files(study, state, base, doc, obj["panels"], files)
            if not obj["base_generation"] and (remainder or obj["kind"] in ("batch", "import")):
                files.update(
                    history.snapshot(study, state, obj, dict(base, project_id=doc["project_id"]))
                )
            if obj["base_generation"] and not (obj["kind"] == "preference" and doc == base):
                files.update(history.snapshot(study, state, obj, base))
            if moves := obj.get("renames"):
                lifecycle.context(ctx, moves)
                files[study.context] = ctx
            if ctx["selected_panel"] in obj["panels"] and ctx[
                "selected_panel"
            ] not in previews.panels(doc):
                ctx["selected_panel"] = None
                files[study.context] = ctx
            for name, info in obj["panels"].items():
                if "receipt" in info:
                    state.setdefault("renders", {})[name] = info["receipt"]
                else:
                    state.get("renders", {}).pop(name, None)
            lifecycle.publish_prints(study, state, doc, files)
            remaining = previews.panels(doc)
            for name in () if "rebuild" in obj else obj["panels"]:
                if name in obj.get("renames", {}):
                    continue
                if name not in remaining:
                    if annotations(ctx, name) != obj.get("annotations", {}).get(name):
                        raise project.Conflict(f"{name} 的批注已更新，请重新审阅删除操作。")
                    resolved += revisions.retire(ctx, name)
                elif "resolution" in obj:
                    resolved += revisions.retire(ctx, name, obj["resolution"])
                elif obj["kind"] in revisions.KINDS and annotations(ctx, name) == obj.get(
                    "annotations", {}
                ).get(name):
                    # v4 proposals sealed before per-pin resolution.
                    resolved += revisions.retire(ctx, name)
            revisions.restore(ctx, obj.get("restore_annotations", {}))
            if resolved or obj.get("restore_annotations"):
                files[study.context] = ctx
            if "import_files" in obj:
                from . import consolidate

                consolidate.publish(study, folder, obj, files, state)
            state.update(grid=obj["grid"], tables=obj["tables"])
            if ctx["selected_group"] not in {g["id"] for g in state["grid"]}:
                ctx["selected_group"] = state["grid"][0]["id"]
                files[study.context] = ctx
            for group in state["grid"]:
                if (
                    ctx["selected_panel"] in group["panels"]
                    and group["id"] != ctx["selected_group"]
                ):
                    ctx["selected_group"] = group["id"]
                    files[study.context] = ctx
            files[study.state] = state
            files.update(gc.cleanup(study, state, doc))
        elif reason:
            ctx["last_feedback"] = reason
            existing = {n for group in state["grid"] for n in group["panels"]}
            for name in existing.intersection(obj["panels"]):
                ctx.setdefault("panel_feedback", {})[name] = reason
            files[study.context] = ctx
        if key in ctx.get("proposal_annotations", {}):
            if remainder:
                revisions.split_candidate(ctx, key, successor, remainder["panels"])
            revisions.finish_candidate(ctx, key, accept=accept)
            files[study.context] = ctx
        if study.context in files:
            ctx["updated_at"] = now()
        with study.publish():
            if accept and restore and previous is not None:
                for parent in {p.parent for p in files if p.is_relative_to(root)}:
                    if parent.resolve() != parent:
                        raise ValueError("输出目录不能是链接。")
                    parent.mkdir(parents=True, exist_ok=True)
            generation = obj["generation"] if accept else study.view_document()[1]
            if accept:
                with preferences.publication(obj):
                    generation = study.commit(files, retire=[folder], generation=generation)
            else:
                install(study.meta, files, retire=[folder], generation=generation)
    result = dict(
        proposal_id=key,
        status="accepted" if accept else "rejected",
        resolved_annotations=resolved,
        generation=generation,
    )
    if accept:
        result.update(accepted_panels=names, reviewed_generation=original["generation"])
    if remainder:
        result.update(remaining_proposal_id=successor, remaining_panels=left)
    return obj, result


def renew(study, other, accepted, gen, temp):
    """Carry unchanged drawings forward. Keep conflicting versions available for inspection."""
    key = other["proposal_id"]
    with study.locked(readonly=True):
        if pending(study, key) != other:
            raise project.Conflict("Review changed during renewal.")
        state = read(study.state)
        base, _ = study.view_document(gen)
        source, raw = candidate_document(study, other)
    if other["base_grid_hash"] != accepted["base_grid_hash"] or other.get("study_id") not in (
        None,
        state.get("study_id"),
    ):
        raise project.Conflict("The original group or paper changed.")
    record = selection.scoped(state, base, source, other)
    blocked, differences = selection.conflicts(study, state, base, record, source)
    detail = None
    if blocked:
        detail = dict(proposal_id=key, code="panel_conflict")
        covered = set()
        if differences:
            figs = [f for f in source["figures"] if f["name"] in blocked]
            detail = selection.profile_notice(key, differences, base["figures"], figs)
            covered = {n for d in detail["differences"] for n in d["candidate_panels"]}
        if reasons := {n: v for n, v in blocked.items() if n not in covered}:
            detail["blocked_panels"] = reasons
        if not selection.independent(record) or len(blocked) == len(record["panels"]):
            return False, detail
    names = [n for n in record["panels"] if n not in blocked]
    initial = (
        not other["base_generation"]
        and selection.additions(accepted)
        and bool(accepted.get("plates") or record.get("plates"))
    )
    part, _, packed = selection.project_review(
        state, base, gen, record, source, names, initial=initial
    )
    part["renewed_from"] = other["generation"]
    files = {study.proposals / key / "candidate.sciplot": packed}
    if blocked:
        retained = selection.narrow(record, list(blocked))
        retained["conflicts"] = blocked
        folder = temp / key
        successor = selection.remainder(study, folder, other, retained, raw)
        files[study.proposals / successor] = folder
        part["partitioned"] = detail["partitioned"] = successor
    seal = project.digest({k: v for k, v in part.items() if k != "proposal_id"})[:32]
    files[study.proposals / key / "proposal.json"] = project.encode(part)
    with study.locked():
        if pending(study, key) != other:
            raise project.Conflict("Review changed during renewal.")
        latest = read(study.state)
        check_base(study, latest, part)
        if blocked:
            ctx = read(study.context)
            revisions.split_candidate(ctx, key, successor, blocked)
            if ctx.get("selected_proposal") == key and ctx.get("selected_panel") in blocked:
                ctx["selected_proposal"] = successor
            files[study.context] = ctx
        latest.setdefault("renewals", {})[key] = seal
        files[study.state] = latest
        with study.publish():
            install(study.meta, files)
    return True, detail


def accept(study, key, renderer=None, *, restore=False, interactive=False, **options):
    if options.keys() - {"panels", "review_token"}:
        raise ValueError("Unknown acceptance field.")
    with TemporaryDirectory(dir=study.meta) as temp:
        accepted, result = decide(
            study,
            key,
            accept=True,
            renderer=renderer,
            restore=restore,
            interactive=interactive,
            options=options,
            temp=Path(temp),
        )
        result.update(renewed=[], renewal_conflicts=[])
        try:
            with study.locked():
                others = listing(study, pending=True)
        except (OSError, ValueError, KeyError) as exc:
            result["renewal_error"] = str(exc)
            return result
        for other in others:
            if (
                other["base_generation"] != accepted["base_generation"]
                or other["base_generation"] == result["generation"]
                or other.get("conflicts")
            ):
                continue
            # A composed batch is indivisible. Only add its original, complete plate
            # alongside a different group's independent first additions.
            composed = (
                other["kind"] == "batch"
                and not other["base_generation"]
                and selection.additions(other)
                and other.get("plates")
                and all(
                    s["kind"] in {"create", "adjust", "grid", "compose"} for s in other["steps"]
                )
            )
            if not (selection.independent(other) or composed):
                continue
            try:
                renewed, detail = renew(study, other, accepted, result["generation"], Path(temp))
            except (ValueError, KeyError, RuntimeError, OSError) as exc:
                renewed = False
                detail = dict(
                    proposal_id=other["proposal_id"],
                    code="renewal_error",
                    message=str(exc) if isinstance(exc, project.Conflict) else type(exc).__name__,
                )
            result["renewed" if renewed else "renewal_conflicts"].append(other["proposal_id"])
            if detail:
                result.setdefault("renewal_details", []).append(detail)
        return result


def reject(study, key, reason=""):
    _, result = decide(study, key, accept=False, reason=reason)
    return result


def batch(
    study,
    doc,
    gen,
    body,
    grid,
    paths,
    state,
    *,
    candidate_ids=None,
    append_edits=None,
    review=None,
    wrapped=False,
):
    """Run ordered operations on one private generation. Publish only the final diff."""
    proposal_fields("batch", body)
    steps = body["steps"]
    if not 2 <= len(steps) <= 12:
        raise ValueError("Supply 2–12 proposal steps.")
    summary = []
    imported = None
    allowed = {
        "create",
        "adjust",
        "revise",
        "replace",
        "remove",
        "rename",
        "grid",
        "compose",
        "import",
    }
    if candidate_ids is not None:
        allowed &= revisions.CANDIDATE_KINDS
    for i, step in enumerate(deepcopy(steps), 1):
        if append_edits is not None:
            allowed = {"create"} if i == len(steps) else {"adjust"}
        if review:
            review.step = i
            review.step_count = len(steps)
            review.begin(steps[i - 1] if isinstance(step, dict) else {})
        try:
            if (
                not isinstance(step, dict)
                or not isinstance(step.get("kind"), str)
                or step["kind"] not in allowed
                or step.keys()
                & {
                    "op",
                    "request",
                    "proposal_id",
                    "resolve_pins",
                    "base_generation",
                    "base_grid_hash",
                    "return_preview",
                }
            ):
                from sciplot_core.current.contracts import invalid_field

                raise invalid_field(
                    "kind",
                    f"Invalid batch step {i}. Supply a flat proposal with kind from {sorted(allowed)}.",
                    step.get("kind", "missing") if isinstance(step, dict) else "non-object",
                    sorted(allowed),
                )
            kind = step["kind"]
            before = deepcopy(doc)
            if (kind == "import" and i != 1) or (imported and kind not in ("grid", "compose")):
                raise ValueError("Use one initial import followed by grid or compose.")
            if not _check_body(step, review):
                return summary, imported
            if kind == "adjust":
                _adjust_body(step)
                check_locks(state, step["edits"], grid)
            working = dict(state, tables=lineage.tables(doc, paths))
            groups = {}
            scale_groups.release(doc)
            result = draw(
                study,
                doc,
                gen,
                step,
                grid,
                paths,
                working,
                groups,
                intermediate=i < len(steps),
                review=review,
                submitted=steps[i - 1],
            )
            if review and review.issues:
                return summary, imported
            if kind == "import":
                imported = result
            if append_edits is not None and kind == "create":
                for family, incoming in groups.items():
                    for key, definition in before.get("paper", {}).get(family, {}).items():
                        selection.keep(incoming, key, definition, family)
            cascade = scale_groups.synchronize(before, doc, groups)
            check_scale_locks(state, cascade)
            changed = compare(before, doc, restoring=True)
            if candidate_ids is not None:
                if append_edits is not None:
                    if kind == "adjust":
                        for name, edits in result.items():
                            append_edits.setdefault(name, set()).update(edits)
                    else:
                        candidate_ids.update(
                            f["plot_id"]
                            for f in doc["figures"]
                            if changed.get(f["name"]) == ["added"]
                        )
                revisions.check_scope(before, doc, candidate_ids)
            check_locks(state, changed, grid)
            row = dict(kind=kind, panels=list(changed))
            if kind == "compose":
                row.update(
                    group=step["group"], panels=[c["panel"] for c in step["cells"] if "panel" in c]
                )
            if kind == "grid":
                row.update(group=", ".join(g["id"] for g in grid))
            summary.append(row)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            exc.step = i
            if review is None and not isinstance(exc, project.Conflict):
                if not getattr(exc, "issues", None) or not getattr(exc, "state", None):
                    from .proposal_review import details
                    from .diagnostics import rejected

                    exc = rejected(
                        str(exc),
                        list(details(None, exc)),
                        code=getattr(exc, "reason_code", "invalid_request"),
                    )
                    exc.step = i
                for issue in exc.issues:
                    issue.setdefault("path", issue["field"])
                    issue["step"] = i
                    for key in ("path", "related_path"):
                        if key in issue:
                            issue[key] = (
                                ("request." if wrapped else "") + f"steps[{i - 1}]." + issue[key]
                            )
                exc.skipped_steps = list(range(i + 1, len(steps) + 1))
                raise exc
            raise
    if review:
        review.step = None
    validate_grid(grid, doc)
    return summary, imported
