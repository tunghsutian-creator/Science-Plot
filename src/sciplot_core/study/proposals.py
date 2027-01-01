"""Private candidates and a short, generation-checked publication transaction."""

from copy import deepcopy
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
from sciplot_core.current.panel import panel_size, references
from sciplot_core.current.themes import label as style_name
from sciplot_core.current.scene import Panel
from sciplot_core.current.tables import ScopedSource
from . import (
    revisions,
    sections,
    preferences,
    adjust,
    composer,
    gc,
    history,
    invariance,
    lineage,
    derivation,
    previews,
    lifecycle,
    retarget,
)
from .state import install, now, read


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


def inputs(study, data):
    """Resolve only declared study paths, never infer a source from a working directory."""
    if isinstance(data, list):
        for item in data:
            inputs(study, item)
    elif isinstance(data, dict):
        for key, value in data.items():
            if key in ("source", "script") and isinstance(value, str):
                full = study.path(value, "prepared" if key == "source" else "scripts")
                data[key] = ScopedSource(study.root, full) if key == "source" else str(full)
            elif (
                key == "derived"
                and isinstance(value, dict)
                and {"inputs", "method"} <= value.keys()
            ):
                continue
            elif key not in ("samples", "profiles", "edits", "units"):
                inputs(study, value)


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
        raise ValueError(f"Use kind='{kind}' with {key} as an {shape}.")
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
    study, doc, gen, req, grid, paths, state, grouping=None, *, intermediate=False, review=None
):
    kind = req["kind"]
    body = deepcopy(
        req.get(
            "request",
            {
                k: v
                for k, v in req.items()
                if k
                not in {
                    "op",
                    "title",
                    "agent",
                    "note",
                    "grid_target",
                    "kind",
                    "proposal_id",
                    "base_generation",
                    "base_grid_hash",
                }
            },
        )
    )
    if "paper_config" in body:
        if "paper" in body:
            raise ValueError("Supply paper or paper_config once.")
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

        from sciplot_core.current.prepare import validate_strokes, named_bindings
        from sciplot_core.current import samples
        from sciplot_core.rendering_contract.registry import unified

        validate_strokes(body.get("figures"))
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
        report = review or proposal_review.Report(body["figures"])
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
                if not review:
                    raise
                report.problem(row.get("name"), exc, field="source")

        for figure_req in rows:
            keys = [figure_req.get("table")] + [
                g.get("table") for g in figure_req.get("groups", []) if isinstance(g, dict)
            ]
            for name in keys:
                if name in paths and name in doc.get("paper", {}).get("tables", {}):
                    config = body.setdefault("paper", config)
                    config.setdefault("tables", {}).setdefault(name, dict(source=paths[name]))
            from sciplot_core.current.intervals import ROLES

            for binding in figure_req.get("bindings", {}).values():
                for entry in [
                    binding,
                    *(binding[k] for k in ("summary", "replicates", *ROLES) if k in binding),
                ]:
                    name = entry.get("table")
                    if name in paths and name in doc.get("paper", {}).get("tables", {}):
                        config = body.setdefault("paper", config)
                        config.setdefault("tables", {}).setdefault(name, dict(source=paths[name]))
        for key, table in list(config.get("tables", {}).items()):
            try:
                inputs(study, table)
                path = Path(table["source"]).relative_to(study.root).as_posix()
                if key in paths and paths[key] != path:
                    raise ValueError(f"{key}: refresh the named table before changing its path.")
                paths[key] = path
            except proposal_review.INVALID as exc:
                if not review:
                    raise
                review.table_error(key, exc)
                del config["tables"][key]
        if review and review.issues and not config.get("tables"):
            config.pop("tables", None)
            if not config:
                body.pop("paper", None)
        verified = lineage.verified_versions(state, doc)
        replacing = existing if kind == "replace" else None
        if replacing:
            doc["figures"] = [f for name, f in existing.items() if name not in names]
        if any("assets" in row for row in rows):
            media_preflight.scan(doc, rows, report, intermediate=intermediate)
            if report.issues and not review:
                report.reject()
        if review and review.issues:
            rejected = {i["panel_id"] for i in review.issues if i.get("scope") != "table"}
            if None in rejected:
                return
            rows = [row for row in rows if row.get("name") not in rejected]
        added, _, _ = service.assemble(
            doc, body, rows, verified=verified, replacing=replacing, author=author, review=review
        )
        if review and review.issues:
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


def registration_scope(inputs_map, doc, affected, tables):
    """Collect the exact relative paths whose registration status affects this proposal."""
    scope = set(inputs_map)
    for fig in doc["figures"]:
        if fig["name"] not in affected:
            continue
        for src in fig["sources"]:
            key = lineage.table_key(src)
            if key in tables and "path" in tables[key]:
                scope.add(tables[key]["path"])
        if script := fig.get("script"):
            scope.add(script)
    return sorted(scope)


def scoped_registration_digest(state, scope_paths):
    """Hash only the scripts and raw files transitively feeding this proposal's scope."""
    scope = set(scope_paths)
    scripts = {
        sid: s
        for sid, s in state["scripts"].items()
        if (set(s.get("outputs", ())) & scope) or s.get("path") in scope
    }
    raw_ids = {rid for s in scripts.values() for rid in s.get("inputs", ())}
    raws = {
        rid: r
        for rid, r in state["raw_files"].items()
        if rid in raw_ids or r.get("path") in scope
    }
    return project.digest([raws, scripts])


def stale(state, generation, obj):
    # A panel edit has no authority over the independently reviewed plate.
    grid_changed = (
        panel_groups(state["grid"]) != panel_groups(obj["grid"])
        if obj["kind"] == "adjust"
        else project.digest(state["grid"]) != obj["base_grid_hash"]
    )
    reg_changed = (
        obj["kind"] != "adjust"
        and (
            scoped_registration_digest(state, obj["registration_scope"]) != obj["registration_hash"]
            if "registration_scope" in obj
            else project.digest([state["raw_files"], state["scripts"]]) != obj["registration_hash"]
        )
    )
    return (
        generation != obj["base_generation"]
        or grid_changed
        or obj.get("submission_hash") != submission_target(state, obj)
        or reg_changed
    )


def check_base(study, state, obj, *, preview=False, rebinding=False):
    doc, gen = study.document()
    adjust = obj["kind"] == "adjust"
    if stale(state, gen, obj):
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
        state["grid"] if adjust else obj["grid"],
    )
    if "import_files" in obj:
        from . import consolidate

        consolidate.verify(obj["import_files"])
    files = obj["inputs"]
    if adjust:
        # A preview may show the accepted snapshot during a refresh. Never
        # publish it without rechecking the actual dependencies, even for
        # proposals saved before the input list was populated.
        signature, expected = dependencies(state, doc, obj["panels"])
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
        actual = lineage.disk_hash(study, path)
        if actual != digest and actual != obj.get("equivalent_inputs", {}).get(path, digest):
            raise project.Conflict(f"{path} changed. Review the prepared data and propose again.")
    return doc


def dependency_files(state, doc, names):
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


def dependencies(state, doc, names):
    used, files, inputs = dependency_files(state, doc, sorted(names))
    affected = set(used)
    panels = previews.panels(doc)
    profiles = doc.get("paper", {}).get("samples", {})
    scoped = [
        {k: profiles.get(k) for r in used.values() for k in r["samples"]},
        {n: panels[n] for n in affected},
        sorted(affected.intersection(state["locked_panels"])),
        panel_groups(state["grid"]),
        files,
    ]
    return project.digest(scoped), inputs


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


def propose(
    study, req, renderer=None, *, renew=None, rebuild=None, review=None, workbench_theme=False
):
    state, ctx, base, gen = study.snapshot(readonly=review is not None)
    body = req.get("request", req)
    candidate = "proposal_id" in req
    if "proposal_id" in req.get("request", {}):
        raise ValueError("Pass proposal_id at the top level.")
    if candidate and req["kind"] not in revisions.CANDIDATE_KINDS:
        raise ValueError(
            "Edit a pending proposal with adjust, replace, revise, remove, rename or batch."
        )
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
        if "figures" in req or "figures" in body:
            raise ValueError(
                "kind=adjust rejects figures. Use panel with ops/patch or edits. "
                'Example {"kind":"adjust","panel":"Fig1a","patch":{"axis:main:y.limits":[0,100]}}'
            )
        if body.keys() & {"panel", "ops", "patch"}:
            if "edits" in body or "panel" not in body or len(body.keys() & {"ops", "patch"}) != 1:
                raise ValueError("Use edits or one panel and ops/patch.")
            body["edits"] = {body.pop("panel"): body.pop("ops" if "ops" in body else "patch")}
        proposal_fields("adjust", req.get("request", req))
        check_locks(state, body["edits"], grid)
    if candidate:
        from .review_edit import update

        return update(study, req, resolution, renderer, review)
    cascade = rebuild[3] if rebuild else {}
    imported = None
    if req["kind"] == "batch":
        steps, imported = batch(study, doc, gen, body, grid, paths, state, review=review)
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
            authorized = draw(study, doc, gen, req, grid, paths, state, grouping, review=review)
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
        annotations=renew.get("annotations", {})
        if renew
        else {n: annotations(ctx, n) for n in affected},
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
        if renew:
            if "resolution" in renew:
                record["resolution"] = renew["resolution"]
        else:
            # An explicit empty scope also excludes notes and rejection feedback.
            # Omitting resolution would trigger the legacy whole-panel fallback.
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
    if req["kind"] in {"replace", "revise"}:
        placed = {c["panel"] for g in grid for c in g.get("plate", []) if "panel" in c}
        for g in state["grid"]:
            for c in g.get("plate", []):
                if (name := c.get("panel")) in affected and name not in placed:
                    record["warnings"].append(
                        dict(
                            code="returned_to_tray",
                            panel=name,
                            message=f"{name} 尺寸已变，已移回待排托盘。",
                        )
                    )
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
        record["dependencies"], linked_files = dependencies(state, base, affected)
        if renew:
            if record["dependencies"] != renew["dependencies"] or set(affected) != set(
                renew["panels"]
            ):
                raise project.Conflict("Panel dependencies changed.")
            record.update(created_at=renew["created_at"], renewed_from=renew["generation"])
        record["inputs"].update(linked_files)
    if req["kind"] in ("adjust", "revise") and state.get("equivalent_inputs"):
        # Seal equivalence against the proposed bindings. A later rebuild of the
        # current paper cannot vouch for a new column used only in the proposal.
        alternatives = lineage.alternatives(state, doc, tables, record["inputs"])
        if alternatives:
            record["equivalent_inputs"] = alternatives
    record["inputs"].update(evidence)
    scope = registration_scope(record["inputs"], doc, affected, tables)
    record["registration_scope"] = scope
    record["registration_hash"] = scoped_registration_digest(state, scope)
    if state.get("import_batches") and not imported:
        for path, digest in record["inputs"].items():
            if lineage.frozen_only(study, state, path, digest):
                record["inputs"][path] = None
    if grid != state["grid"] and req["kind"] in (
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
        TemporaryDirectory(dir=study.meta) as tmp,
        publication.worker(renderer) as worker,
    ):
        folder = Path(tmp) / "review"
        folder.mkdir()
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
            return before, render_candidate(study, doc, f, lane, dest, req["kind"], formats)

        painted = previews.batch(worker, affected, render_pair) if affected else []
        if doc == base:
            record["generation"] = gen
        else:
            raw, record["generation"] = project.pack(doc)
            project.unpack(raw)
            (folder / "candidate.sciplot").write_bytes(raw)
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
        seal = project.digest(record)[:32]
        key = record["proposal_id"] = renew["proposal_id"] if renew else seal
        (folder / "proposal.json").write_bytes(project.encode(record))
        with study.locked():
            latest = read(study.state)
            check_base(study, latest, record, preview=renew is None)
            if renew:
                if load(study, key) != renew:
                    raise project.Conflict("Review changed during renewal.")
                latest.setdefault("renewals", {})[key] = seal
                files = {
                    study.proposals / key / p.relative_to(folder): p.read_bytes()
                    for p in folder.rglob("*")
                    if p.is_file()
                }
                with study.publish():
                    install(study.meta, {**files, study.state: latest})
            else:
                with study.publish():
                    os.replace(folder, study.proposals / key)
    return receipt_for(record, changed_figures)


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


def render_candidate(study, doc, f, lane, dest, kind, formats):
    from sciplot_core.current.measurement import resolve_automatic
    from sciplot_core.plot_backends.managed import NativeLayoutConflict
    from sciplot_core.current.clearance import repair

    def paint():
        return previews.render(
            study,
            doc,
            f,
            lane,
            vector=dest.with_suffix(".svg"),
            refine=kind not in {"rollback", "import", "rename"},
            tiff=dest.with_suffix(".tiff") if "tiff" in formats else None,
        )

    if kind == "rollback":
        return paint()
    resolve_automatic(f, lane)
    try:
        return paint()
    except NativeLayoutConflict as exc:
        if not repair(f, lane, figure.compile_plot(f), exc.issues):
            from sciplot_core.current.clearance import describe

            describe(f["spec"], exc.issues)
            raise
        return paint()


def receipt_for(record, changed_figures):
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
    return dict(
        record,
        **unit_review.receipt(changed_figures),
        **display_gaps.receipt(changed_figures),
        layout_ok=not issues,
        soft_warnings=soft,
        **({"layout_issues": issues} if issues else {}),
    )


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


def stage_accept(study, state, base, obj, folder, renderer, restore):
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
        doc, raw = candidate_document(study, obj)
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
            raise ValueError("Unaudited panel.")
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


def decide(study, key, *, accept, reason="", renderer=None, restore=False, interactive=False):
    files = {}
    if accept:
        with study.locked():
            obj = load(study, key)
            if obj["kind"] == "preference" and not interactive:
                raise ValueError("Only a human review in the Workbench can accept preferences.")
            snapshot = read(study.state)
            base = check_base(study, snapshot, obj)
            if obj["status"] != "pending":
                raise project.Conflict("Already reviewed.")
        doc, files, previous = stage_accept(
            study, snapshot, base, obj, proposal_dir(study, key), renderer, restore
        )
        if not interactive and doc.get("paper", {}).get("preferences") != base.get("paper", {}).get(
            "preferences"
        ):
            raise ValueError("Confirm changes to plotting preferences in the Workbench.")
    with study.locked():
        folder = proposal_dir(study, key)
        current = load(study, key)
        if current["status"] != "pending" or (accept and current != obj):
            raise project.Conflict("Review is no longer current.")
        obj = current
        ctx = read(study.context)
        resolved = 0
        if ctx["selected_proposal"] == key:
            ctx["selected_proposal"] = None
            if not accept:
                ctx["selected_panel"] = None
            files[study.context] = ctx
        state = read(study.state)
        if state.get("renewals", {}).pop(key, None):
            files[study.state] = state
        if accept:
            check_base(study, state, obj)
            if obj["kind"] == "adjust" and obj["grid"] != state["grid"]:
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
            if not obj["base_generation"] and obj["kind"] in ("batch", "import"):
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
    return obj, dict(
        proposal_id=key,
        status="accepted" if accept else "rejected",
        resolved_annotations=resolved,
        generation=generation,
    )


def _coupled_groups(doc):
    """Return list of panel-name sets coupled via scale_groups or color_groups."""
    groups = []
    paper = doc.get("paper", {})
    for field in ("scale_groups", "color_groups"):
        for cfg in paper.get(field, {}).values():
            members = {
                t["panel"]
                for t in cfg.get("targets", ())
                if isinstance(t, dict) and "panel" in t
            }
            if len(members) > 1:
                groups.append(members)
    return groups


def _merge_panel_paper(target_doc, source_doc, selected_names):
    """Merge non-conflicting paper.samples and paper.tables needed by selected_names."""
    figs = [f for f in source_doc["figures"] if f["name"] in selected_names]
    used_tables = {
        s["link"]["table"] if "link" in s else s["paper_table"]
        for f in figs
        for s in f["sources"]
        if "link" in s or "paper_table" in s
    }
    used_samples = {sid for f in figs for sid in f.get("sample_contract", {})}
    src_paper = source_doc.get("paper", {})
    dst_paper = target_doc.setdefault("paper", {"samples": {}, "units": {}})
    if "palette" in src_paper and "palette" not in dst_paper:
        dst_paper["palette"] = src_paper["palette"]
    if "conditions" in src_paper and "conditions" not in dst_paper:
        dst_paper["conditions"] = deepcopy(src_paper["conditions"])
    dst_tables = dst_paper.setdefault("tables", {})
    for tname in used_tables:
        if tname in src_paper.get("tables", {}):
            tval = src_paper["tables"][tname]
            if tname in dst_tables and dst_tables[tname].get("sha256") != tval.get("sha256"):
                raise project.Conflict(f"Table {tname} conflicts with current paper.")
            dst_tables.setdefault(tname, deepcopy(tval))
    dst_samples = dst_paper.setdefault("samples", {})
    for sid in used_samples:
        if sid in src_paper.get("samples", {}):
            sval = src_paper["samples"][sid]
            if sid in dst_samples and dst_samples[sid] != sval:
                raise project.Conflict(f"Sample profile {sid} conflicts with current paper.")
            dst_samples.setdefault(sid, deepcopy(sval))


def _apply_panel_grid(base_grid, cand_grid, selected_names, existing_names):
    """Add newly created panels in selected_names into matching groups of base_grid."""
    grid = deepcopy(base_grid)
    by_id = {g["id"]: g for g in grid}
    for group in cand_grid:
        for pname in group["panels"]:
            if pname in selected_names and pname not in existing_names:
                dest = by_id.get(group["id"], grid[0])
                if pname not in dest["panels"]:
                    dest["panels"].append(pname)
    return grid


def _link_panel_artifacts(study, src_obj, dst_folder, panel_names):
    """Hardlink audited candidate PDF/SVG/PNG files for panel_names into dst_folder."""
    src_folder = proposal_dir(study, src_obj["proposal_id"])
    for child in ("figures", "before", "after"):
        (dst_folder / child).mkdir(exist_ok=True)
    for name in panel_names:
        info = src_obj["panels"][name]
        for key in ("before_png", "after_png"):
            rel = info.get(key)
            if rel and (src_folder / rel).is_file():
                os.link(study.path(src_folder / rel, ".sciplot"), dst_folder / rel)
        after = info.get("after_png")
        if after:
            stem = Path(after).stem
            for ext in ("pdf", "svg", "tiff"):
                rel = f"figures/{stem}.{ext}"
                if (src_folder / rel).is_file():
                    os.link(study.path(src_folder / rel, ".sciplot"), dst_folder / rel)


def _rebase_create(study, other, accepted, new_gen):
    """Rebase a strictly disjoint pending create proposal onto the newly accepted paper."""
    key = other["proposal_id"]
    with study.locked(readonly=True):
        current = load(study, key)
        if current != other or current["status"] != "pending":
            return False
        new_base, gen = study.view_document()
        if gen != new_gen:
            return False
        state = read(study.state)
        other_doc, _ = candidate_document(study, other)
    new_names = set(other["panels"])
    existing_names = {f["name"] for f in new_base["figures"]}
    if new_names & existing_names:
        return False
    for coupled in _coupled_groups(other_doc) + _coupled_groups(new_base):
        if (coupled & new_names) and (coupled - new_names):
            return False
    merged_doc = deepcopy(new_base)
    if not merged_doc.get("figures") and other_doc.get("project_id"):
        merged_doc["project_id"] = other_doc["project_id"]
    try:
        _merge_panel_paper(merged_doc, other_doc, new_names)
    except project.Conflict:
        return False
    other_figs = [deepcopy(f) for f in other_doc["figures"] if f["name"] in new_names]
    merged_doc["figures"].extend(other_figs)
    merged_grid = _apply_panel_grid(state["grid"], other["grid"], new_names, existing_names)
    merged_tables = {**state["tables"], **other["tables"]}
    try:
        linked.validate_links(merged_doc)
        validate_grid(merged_grid, merged_doc)
    except (ValueError, KeyError, project.Conflict):
        return False
    raw, merged_gen = project.pack(merged_doc)
    project.unpack(raw)
    rebased = deepcopy(other)
    rebased.update(
        base_generation=gen,
        base_grid_hash=project.digest(state["grid"]),
        generation=merged_gen,
        grid=merged_grid,
        tables=merged_tables,
        renewed_from=other["generation"],
    )
    scope = registration_scope(rebased["inputs"], merged_doc, rebased["panels"], merged_tables)
    rebased["registration_scope"] = scope
    rebased["registration_hash"] = scoped_registration_digest(state, scope)
    seal = project.digest({k: v for k, v in rebased.items() if k != "proposal_id"})[:32]
    with study.locked():
        if load(study, key) != other or study.view_document()[1] != gen:
            return False
        live_state = read(study.state)
        if project.digest(live_state["grid"]) != rebased["base_grid_hash"]:
            return False
        live_state.setdefault("renewals", {})[key] = seal
        files = {
            study.proposals / key / "candidate.sciplot": raw,
            study.proposals / key / "proposal.json": project.encode(rebased),
            study.state: live_state,
        }
        with study.publish():
            install(study.meta, files)
    return True


def _accept_subset(study, key, selected_list, renderer, *, restore=False, interactive=False):
    """Atomically accept a verified subset of panels and keep unselected panels pending."""
    selected = list(dict.fromkeys(selected_list))
    with study.locked():
        obj = load(study, key)
        if obj["status"] != "pending":
            raise project.Conflict("Already reviewed.")
        if obj["kind"] not in ("create", "replace", "adjust") or obj.get("plates"):
            raise ValueError(
                "Partial panel acceptance is supported on create, replace and adjust proposals without plate changes."
            )
        unknown = [n for n in selected if n not in obj["panels"]]
        if not selected or unknown:
            raise ValueError(f"Select valid panel names from this proposal: {unknown or 'empty'}.")
        snapshot = read(study.state)
        base = check_base(study, snapshot, obj)
        cand_doc, _ = candidate_document(study, obj)
    sel_set = set(selected)
    rem_set = set(obj["panels"]) - sel_set
    if not rem_set:
        return decide(
            study, key, accept=True, renderer=renderer, restore=restore, interactive=interactive
        )
    for coupled in _coupled_groups(base) + _coupled_groups(cand_doc):
        if (coupled & sel_set) and (coupled & rem_set):
            names = ", ".join(sorted(coupled))
            raise project.Conflict(
                f"Coupled scale/color group ({names}) must be accepted together."
            )
    if any(obj["panels"][n]["change_kinds"] == ["linked_scale_sync"] for n in rem_set):
        raise project.Conflict("Panels synchronized via scale_groups must be accepted together.")
    existing = previews.panels(base)
    cand_by_name = previews.panels(cand_doc)
    sel_doc = deepcopy(base)
    if not sel_doc["figures"] and cand_doc.get("project_id"):
        sel_doc["project_id"] = cand_doc["project_id"]
    _merge_panel_paper(sel_doc, cand_doc, sel_set)
    for name in selected:
        fig = deepcopy(cand_by_name[name])
        if name in existing:
            idx = next(i for i, f in enumerate(sel_doc["figures"]) if f["name"] == name)
            sel_doc["figures"][idx] = fig
        else:
            sel_doc["figures"].append(fig)
    sel_grid = _apply_panel_grid(snapshot["grid"], obj["grid"], sel_set, set(existing))
    linked.validate_links(sel_doc)
    validate_grid(sel_grid, sel_doc)
    sel_raw, sel_gen = project.pack(sel_doc)
    project.unpack(sel_raw)
    sel_tables = lineage.tables(
        sel_doc,
        {
            **{k: v["path"] for k, v in snapshot["tables"].items()},
            **{k: v["path"] for k, v in obj["tables"].items()},
        },
    )
    sel_inputs = dependency_files(dict(snapshot, tables=sel_tables), sel_doc, sorted(sel_set))[2]
    sel_obj = deepcopy(obj)
    sel_obj.update(
        generation=sel_gen,
        grid=sel_grid,
        tables=sel_tables,
        inputs={k: obj["inputs"].get(k, v) for k, v in sel_inputs.items()},
        panels={n: obj["panels"][n] for n in selected},
        warnings=[w for w in obj["warnings"] if w.get("panel") in sel_set],
    )
    if "edits" in sel_obj:
        sel_obj["edits"] = {n: v for n, v in sel_obj["edits"].items() if n in sel_set}
    # Build remainder candidate on top of sel_doc.
    rem_doc = deepcopy(sel_doc)
    _merge_panel_paper(rem_doc, cand_doc, rem_set)
    for name in sorted(rem_set):
        fig = deepcopy(cand_by_name[name])
        if name in previews.panels(rem_doc):
            idx = next(i for i, f in enumerate(rem_doc["figures"]) if f["name"] == name)
            rem_doc["figures"][idx] = fig
        else:
            rem_doc["figures"].append(fig)
    rem_grid = _apply_panel_grid(sel_grid, obj["grid"], rem_set, set(previews.panels(sel_doc)))
    linked.validate_links(rem_doc)
    validate_grid(rem_grid, rem_doc)
    rem_raw, rem_gen = project.pack(rem_doc)
    project.unpack(rem_raw)
    rem_tables = lineage.tables(
        rem_doc,
        {
            **{k: v["path"] for k, v in sel_tables.items()},
            **{k: v["path"] for k, v in obj["tables"].items()},
        },
    )
    rem_inputs = dependency_files(dict(snapshot, tables=rem_tables), rem_doc, sorted(rem_set))[2]
    rem_obj = deepcopy(obj)
    rem_obj.pop("proposal_id", None)
    rem_obj.update(
        supersedes=key,
        nonce=uuid4().hex,
        base_generation=sel_gen,
        base_grid_hash=project.digest(sel_grid),
        generation=rem_gen,
        grid=rem_grid,
        tables=rem_tables,
        inputs={k: obj["inputs"].get(k, v) for k, v in rem_inputs.items()},
        panels={n: obj["panels"][n] for n in obj["panels"] if n in rem_set},
        warnings=[w for w in obj["warnings"] if w.get("panel") in rem_set],
        annotations={n: v for n, v in obj.get("annotations", {}).items() if n in rem_set},
    )
    if "edits" in rem_obj:
        rem_obj["edits"] = {n: v for n, v in rem_obj["edits"].items() if n in rem_set}
    rem_scope = registration_scope(rem_obj["inputs"], rem_doc, rem_obj["panels"], rem_tables)
    rem_obj["registration_scope"] = rem_scope
    rem_obj["registration_hash"] = scoped_registration_digest(snapshot, rem_scope)
    rem_key = rem_obj["proposal_id"] = project.digest(rem_obj)[:32]
    files = {study.file: sel_raw}
    figures = previews.panels(sel_doc)
    staged_state = deepcopy(snapshot)
    for name, info in sel_obj["panels"].items():
        f = figures[name]
        evidence = info["receipt"]
        if (
            not previews.matches_ir(f, evidence["ir_hash"])
            or evidence["publication_qa"] != "passed"
            or evidence["scientific_audit"] != "passed"
        ):
            raise ValueError("Unaudited panel.")
        files[previews.pdf_path(study, sel_doc, f)] = artifact(study, obj, name, "figures")
        files[study.meta / "cache" / (evidence["pdf_sha256"] + ".png")] = artifact(
            study, obj, name, "after"
        )
        raw_svg = candidate_svg(study, obj, name)
        files[previews.svg_path(study, sel_doc, f)] = raw_svg
        files[previews.vector_path(study, evidence)] = raw_svg + previews.vector_seal(
            evidence, evidence["svg_sha256"]
        )
        staged_state.setdefault("renders", {})[name] = evidence
    lifecycle.stage_prints(study, staged_state, base, sel_doc, files, renderer)
    with TemporaryDirectory(dir=study.meta) as tmp:
        rem_folder = Path(tmp) / "remainder"
        rem_folder.mkdir()
        _link_panel_artifacts(study, obj, rem_folder, rem_set)
        (rem_folder / "candidate.sciplot").write_bytes(rem_raw)
        (rem_folder / "proposal.json").write_bytes(project.encode(rem_obj))
        with study.locked():
            folder = proposal_dir(study, key)
            current = load(study, key)
            if current["status"] != "pending" or current != obj:
                raise project.Conflict("Review is no longer current.")
            state = read(study.state)
            check_base(study, state, obj)
            ctx = read(study.context)
            resolved = 0
            prepare_panel_files(study, state, base, sel_doc, sel_obj["panels"], files)
            if obj["base_generation"]:
                files.update(history.snapshot(study, state, sel_obj, base))
            for name, info in sel_obj["panels"].items():
                if "receipt" in info:
                    state.setdefault("renders", {})[name] = info["receipt"]
            lifecycle.publish_prints(study, state, sel_doc, files)
            for name in sel_obj["panels"]:
                if "resolution" in obj:
                    resolved += revisions.retire(ctx, name, obj["resolution"])
                elif obj["kind"] in revisions.KINDS and annotations(ctx, name) == obj.get(
                    "annotations", {}
                ).get(name):
                    resolved += revisions.retire(ctx, name)
            # Split candidate annotations: accept selected, migrate remaining to rem_key.
            cand_notes = ctx.get("proposal_annotations", {}).pop(key, None)
            if cand_notes:
                rem_notes = {"panel_notes": {}, "panel_pins": {}}
                for field in ("panel_notes", "panel_pins"):
                    for pname, val in cand_notes.get(field, {}).items():
                        if pname in rem_set:
                            rem_notes[field][pname] = val
                        elif pname in sel_set:
                            if field == "panel_pins":
                                ctx.setdefault("panel_pins", {}).setdefault(pname, []).extend(val)
                            elif val:
                                prev_note = ctx.setdefault("panel_notes", {}).get(pname, "")
                                ctx["panel_notes"][pname] = (
                                    f"{prev_note}\n{val}" if prev_note else val
                                )
                if rem_notes["panel_notes"] or rem_notes["panel_pins"]:
                    ctx.setdefault("proposal_annotations", {})[rem_key] = rem_notes
            if ctx.get("selected_proposal") == key:
                ctx["selected_proposal"] = rem_key
            ctx["updated_at"] = now()
            files[study.context] = ctx
            state.update(grid=sel_grid, tables=sel_tables)
            files[study.state] = state
            files[study.proposals / rem_key] = rem_folder
            files.update(gc.cleanup(study, state, sel_doc))
            with study.publish():
                generation = study.commit(files, retire=[folder], generation=sel_gen)
    return sel_obj, dict(
        proposal_id=key,
        status="accepted",
        accepted_panels=selected,
        remaining_proposal_id=rem_key,
        remaining_panels=sorted(rem_set),
        resolved_annotations=resolved,
        generation=generation,
    )


def accept(study, key, renderer=None, *, restore=False, interactive=False, panels=None):
    if panels is not None:
        accepted, result = _accept_subset(
            study, key, panels, renderer, restore=restore, interactive=interactive
        )
    else:
        accepted, result = decide(
            study, key, accept=True, renderer=renderer, restore=restore, interactive=interactive
        )
    # Do not hold the publication lease while redrawing unrelated candidates.
    result["renewed"] = []
    result["renewal_conflicts"] = []
    try:
        with study.locked():
            pending = listing(study, pending=True)
    except (OSError, ValueError, KeyError) as exc:
        result["renewal_error"] = str(exc)
        return result
    for other in pending:
        if (
            other["base_generation"] != accepted["base_generation"]
            or other["base_generation"] == result["generation"]
            or set(other["panels"]).intersection(accepted["panels"])
        ):
            continue
        if "edits" in other:
            if set(other["edits"]).intersection(accepted["panels"]):
                continue
            req = {k: other[k] for k in ("kind", "edits", "title", "note", "agent")}
            try:
                propose(
                    study,
                    dict(req, base_generation=result["generation"]),
                    renderer,
                    renew=other,
                )
            except (ValueError, KeyError, RuntimeError, OSError):
                result["renewal_conflicts"].append(other["proposal_id"])
            else:
                result["renewed"].append(other["proposal_id"])
        elif other["kind"] == "create":
            try:
                if _rebase_create(study, other, accepted, result["generation"]):
                    result["renewed"].append(other["proposal_id"])
                else:
                    result["renewal_conflicts"].append(other["proposal_id"])
            except (ValueError, KeyError, RuntimeError, OSError):
                result["renewal_conflicts"].append(other["proposal_id"])
    return result


def reject(study, key, reason=""):
    _, result = decide(study, key, accept=False, reason=reason)
    return result


def batch(study, doc, gen, body, grid, paths, state, *, candidate_ids=None, review=None):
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
            raise ValueError(
                f"Invalid batch step {i}. Supply a flat proposal with an allowed kind."
            )
        kind = step["kind"]
        before = deepcopy(doc)
        try:
            if (kind == "import" and i != 1) or (imported and kind not in ("grid", "compose")):
                raise ValueError("Use one initial import followed by grid or compose.")
            if kind == "adjust" and "figures" in step:
                raise ValueError("kind=adjust rejects figures.")
            if kind == "adjust" and step.keys() & {"ops", "patch", "panel"}:
                if (
                    "edits" in step
                    or "panel" not in step
                    or len(step.keys() & {"ops", "patch"}) != 1
                ):
                    raise ValueError("Use edits or one panel and ops/patch.")
                step["edits"] = {step.pop("panel"): step.pop("ops" if "ops" in step else "patch")}
            if kind == "adjust":
                proposal_fields(kind, step)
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
            )
            if review and review.issues:
                return summary, imported
            if kind == "import":
                imported = result
            cascade = scale_groups.synchronize(before, doc, groups)
            check_scale_locks(state, cascade)
            changed = compare(before, doc, restoring=True)
            if candidate_ids is not None:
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
            raise
    validate_grid(grid, doc)
    return summary, imported
