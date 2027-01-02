"""Project independent frozen additions or presentation edits onto the accepted paper.

The proposal seal covers the packed document (including plot IDs and revisions)
and all review receipts. No projection recompiles, repaints or refreshes evidence.
"""

from copy import deepcopy
from uuid import uuid4

from sciplot_core.current import linked, project, samples, scale_groups
from . import composer, lineage, plates, previews, proposals, sections, source_data


def token(study, state, record):
    key = record["proposal_id"]
    seal = state.get("renewals", {}).get(key, key)
    return project.digest(
        [str(study.root), key, seal, record["generation"], project.digest(state["grid"])]
    )


def additions(record):
    return (
        bool(record["panels"])
        and all(p["change_kinds"] == ["added"] for p in record["panels"].values())
        and not (
            record["review_panels"]
            or record.keys() & {"rebuild", "import_files", "preference", "renames"}
        )
    )


def independent(record):
    if record.get("plates") or record.get("conflicts"):
        return False
    if record["kind"] == "create":
        return additions(record)
    # A presentation review can acquire new drawings without losing the original
    # per-panel dependency seals. Structural batches remain indivisible.
    mixed = record["kind"] == "batch" and "dependencies" in record
    return (
        (mixed or record["kind"] == "adjust" and "edits" in record)
        and not record["review_panels"]
        and all(
            (mixed and p["change_kinds"] == ["added"])
            or (
                p["change_kinds"] in (["presentation"], ["linked_scale_sync"])
                and (not mixed or n in record["dependencies"])
            )
            for n, p in record["panels"].items()
        )
    )


def linked_set(record, names):
    names = set(names)
    while True:
        before = len(names)
        for group in record.get("coupled", ()):
            if names.intersection(group):
                names.update(group)
        if len(names) == before:
            return names & record["panels"].keys()


def changed_inputs(study, state, record, scanned):
    changed = proposals.registration_changes(state, record)
    for path, digest in record["inputs"].items():
        if path not in scanned:
            scanned[path] = lineage.disk_hash(study, path)
        if scanned[path] not in (digest, record.get("equivalent_inputs", {}).get(path, digest)):
            changed.add(path)
    return changed


def blocked_inputs(state, record, changed):
    blocked = dict(record.get("conflicts", {}))
    for name in record["panels"]:
        if name in state["locked_panels"]:
            blocked[name] = "Locked"
        paths = record.get("panel_inputs", {}).get(name, record["inputs"])
        if bad := changed.intersection(paths):
            blocked[name] = ", ".join(sorted(bad))
    return blocked


def status(study, state, gen, record, scanned, *, drift=None):
    """Report exactly which read sets need another review, without unpacking candidates."""
    split = (
        independent(record)
        and len(record["panels"]) > 1
        and len(linked_set(record, [next(iter(record["panels"]))])) < len(record["panels"])
    )
    current = not proposals.stale(state, gen, record, registry=False)
    if current and "rebuild" in record:
        from .rebuild import signature

        if drift is None:
            doc, _ = study.view_document()
            drift = lineage.detect_drift(
                study, state, doc, lineage.graph(state, doc), scanned=scanned
            )
        current = bool(drift) and record["rebuild"] == signature(state, gen, drift)
    changed = changed_inputs(study, state, record, scanned)
    if current and split and changed and "registry" not in changed and "panel_inputs" not in record:
        # Inspect a legacy candidate only on drift. Never infer scope after registry changes.
        try:
            source, _ = proposals.candidate_document(study, record)
            record = scoped(state, study.view_document()[0], source, record)
        except (OSError, ValueError, KeyError):
            current = False
    blocked = blocked_inputs(state, record, changed)
    if current and state["locked_panels"]:
        try:
            proposals.check_locks(
                state,
                set(record["review_panels"]).union(record.get("upstream_panels", [])),
                state["grid"] if proposals.follows_plate(record) else record["grid"],
            )
        except ValueError:
            current = False
    if changed and ("registry" in changed or not record.get("panel_inputs")):
        current = False
    for name in linked_set(record, blocked):
        blocked.setdefault(name, "Linked panel needs review")
    stale = not current or bool(blocked) and (not split or len(blocked) == len(record["panels"]))
    return dict(
        stale=stale,
        selectable=split,
        coupled=record.get("coupled", []) if split else [],
        blocked_panels=blocked,
        review_token=token(study, state, record),
    )


def validate(study, state, record, options, interactive):
    names = options.get("panels", list(record["panels"]))
    if "panels" in options and not (
        isinstance(names, list)
        and names
        and all(isinstance(n, str) and n in record["panels"] for n in names)
        and len(set(names)) == len(names)
    ):
        raise ValueError("Select distinct panel names from this proposal.")
    if (
        "review_token" in options
        or "panels" in options
        or record.get("group_review")
        or record.get("partitioned")
        or (interactive and "renewed_from" in record)
    ):
        if options.get("review_token") != token(study, state, record):
            raise project.Conflict("Reopen this exact proposal version before accepting.")
    if len(names) < len(record["panels"]) and not independent(record):
        raise ValueError("These changes must be reviewed together.")
    return names


def scoped(state, base, source, record):
    """Legacy reviews can be partitioned only while their original registry seal holds."""
    if "panel_inputs" in record:
        return record
    if proposals.registration_changes(state, record):
        raise project.Conflict("The original source registry changed.")
    if (
        record["kind"] == "adjust"
        and record["dependencies"]
        != proposals.dependencies(state, base, record["panels"], legacy=True)[0]
    ):
        raise project.Conflict("Panel dependencies changed.")
    copy = dict(record)
    proposals.seal_sources(state, base, source, copy, record["panels"])
    return copy


def narrow(record, names):
    if linked_set(record, names) != set(names):
        raise project.Conflict("Coupled scale/color or evidence groups must be reviewed together.")
    part = dict(record)
    for field in (
        "panels",
        "panel_inputs",
        "dependencies",
        "edits",
        "annotations",
        "invariance_report",
    ):
        if field in part:
            part[field] = {n: part[field][n] for n in names if n in part[field]}
    paths = {path for group in part["panel_inputs"].values() for path in group}
    for field in ("inputs", "registration_scope", "equivalent_inputs"):
        if field in part:
            part[field] = {k: v for k, v in part[field].items() if k in paths}
    part["coupled"] = [g for g in part["coupled"] if set(g).intersection(names)]
    part["warnings"] = [w for w in record["warnings"] if "panel" not in w or w["panel"] in names]
    if "steps" in part and len(names) < len(record["panels"]):
        part["steps"] = [
            dict(step, panels=keep)
            for step in part["steps"]
            if (keep := [n for n in step["panels"] if n in names])
        ]
    if part.get("focus_panel") not in names:
        part.pop("focus_panel", None)
    return part


def keep(target, key, value, label):
    if target.setdefault(key, value) != value:
        raise project.Conflict(f"{label} {key} conflicts with the accepted paper.")


def sample_refs(figs, rows):
    refs = {}
    for row in rows:
        if row["match"] != "original_name":
            refs.setdefault(row["sample_id"], set()).add(row["name"])
    for f in figs:
        for src in f["sources"]:
            if "sample_id" in src:
                refs.setdefault(src["sample_id"], set()).add(f["name"])
    return refs


def profiles(paper, figs, rows):
    """Project exactly the identities and condition colours this selection can publish."""
    result = {}
    for sid in sample_refs(figs, rows).keys() & paper["samples"].keys():
        profile = dict(paper["samples"][sid])
        colors = profile.pop("conditions", {})
        used = {r["condition"] for r in rows if r["sample_id"] == sid}
        if common := colors.keys() & used:
            profile["conditions"] = {c: colors[c] for c in common}
        result[sid] = profile
    return result


def review_profiles(doc, names):
    figs = [f for f in doc["figures"] if f["name"] in names]
    rows = [row for f in figs for row in samples.panel_entries(f)]
    return figs, profiles(doc["paper"], figs, rows) if "paper" in doc else {}


def profile_differences(existing, incoming):
    def fields(left, right, path=""):
        keys = left.keys() & right.keys() if path == "conditions." else left.keys() | right.keys()
        for key in sorted(keys):
            a, b = left.get(key), right.get(key)
            if key == "conditions" and not path:
                yield from fields(a or {}, b or {}, "conditions.")
            elif isinstance(a, dict) and isinstance(b, dict):
                yield from fields(a, b, path + key + ".")
            elif key not in left or key not in right or a != b:
                yield path + key, dict(existing=a, candidate=b)

    return {
        sid: diff
        for sid in sorted(existing.keys() & incoming.keys())
        if (diff := dict(fields(existing[sid], incoming[sid])))
    }


def profile_notice(key, differences, existing, incoming):
    def refs(figs):
        rows = [r for f in figs for r in samples.panel_entries(f)]
        names = sample_refs(figs, rows)
        for sid, fields in differences.items():
            if all(k.startswith("conditions.") for k in fields):
                names[sid] = {
                    r["name"]
                    for r in rows
                    if r["sample_id"] == sid and f"conditions.{r['condition']}" in fields
                }
        return names

    prior, current = refs(existing), refs(incoming)
    return dict(
        code="sample_profile_conflict",
        proposal_id=key,
        differences=[
            dict(
                sample_id=sid,
                existing_panels=sorted(prior.get(sid, ())),
                candidate_panels=sorted(current[sid]),
                fields=fields,
            )
            for sid, fields in sorted(differences.items())
        ],
        message="两份档案不能直接合并。请核对身份和条件，同一样品请复用已有档案后重新提案。",
    )


class ProfileConflict(project.Conflict):
    def __init__(self, differences):
        self.differences = differences
        super().__init__(
            f"Sample profile {', '.join(differences)} conflicts with the accepted paper."
        )


def resources(doc, source, figs):
    """A stored sample_contract is a palette snapshot, not a list of references."""
    keys = {lineage.table_key(s) for f in figs for s in f["sources"]}
    for key in project.referenced_scripts(figs):
        keep(doc["scripts"], key, source["scripts"][key], "Script")
    for key in keys & source.get("prepared_checks", {}).keys():
        keep(doc.setdefault("prepared_checks", {}), key, source["prepared_checks"][key], "Table")
    if "paper" not in source:
        return
    paper = source["paper"]
    target = doc.setdefault("paper", dict(samples={}, units={}))
    # Unpacked figures carry just their verified dependencies. Never import
    # unrelated definitions from other panels or rediscover the local packs.
    for fig in figs:
        for digest, pack in fig.get("domain_contracts", {}).items():
            keep(target.setdefault("embedded_domains", {}), digest, pack, "Domain")
    rows = [row for f in figs for row in samples.panel_entries(f)]
    conditions = {row["condition"] for row in rows if row["condition"]}
    quantities = {row["quantity"] for row in rows}
    quantities.update(s.get("x_quantity") for f in figs for s in f["sources"])
    for key in ("palette", "theme", "journal", "column_profile"):
        if key in paper:
            keep(target, key, paper[key], "Style")
    if order := [c for c in paper.get("conditions", []) if c in conditions]:
        previous = target.get("conditions", [])
        if set(previous) <= set(paper["conditions"]):
            order = [c for c in paper["conditions"] if c in conditions or c in previous]
        elif not set(order) <= set(previous):
            raise project.Conflict("Condition profiles conflict.")
        if [c for c in previous if c in order] != [c for c in order if c in previous]:
            raise project.Conflict("Condition order changed.")
        target["conditions"] = previous if len(previous) > len(order) else order
    incoming = profiles(paper, figs, rows)
    if differences := profile_differences(target["samples"], incoming):
        raise ProfileConflict(differences)
    for sid, profile in incoming.items():
        colors = profile.pop("conditions", {})
        current = target["samples"].setdefault(sid, profile)
        if colors:
            current.setdefault("conditions", {}).update(colors)
    for key, value in paper["units"].items():
        if key.split(".")[-1] in quantities:
            keep(target["units"], key, value, "Unit")
    for key in keys & paper.get("tables", {}).keys():
        keep(target.setdefault("tables", {}), key, paper["tables"][key], "Table")
    linked._record_workbooks(
        target,
        {
            i: set(group) & target.get("tables", {}).keys()
            for i, group in enumerate(paper.get("workbooks", ()))
        },
    )
    ids = {f["plot_id"] for f in figs}
    for field in ("group_defaults", "frozen_palette_inks"):
        for key in ids & paper.get(field, {}).keys():
            keep(target.setdefault(field, {}), key, paper[field][key], field)
    names = {f["name"] for f in figs}
    for family in scale_groups.FAMILIES:
        for key, definition in paper.get(family, {}).items():
            members = {t["panel"] for t in definition["targets"]}
            if names & members:
                keep(target.setdefault(family, {}), key, definition, family)


def place(state, record, *, initial=False):
    """Only two empty-baseline reviews can restore a displaced, empty group."""
    grid = deepcopy(state["grid"])
    groups = {g["id"]: g for g in grid}
    for index, group in enumerate(record["grid"]):
        names = [n for n in group["panels"] if n in record["panels"]]
        if not names:
            continue
        dest = groups.get(group["id"])
        if dest is None:
            if not initial:
                raise project.Conflict(f"Group {group['id']} is no longer available.")
            dest = deepcopy(group)
            dest["panels"] = []
            # The original empty group precedes groups created by a composition.
            at = (
                index
                if not group.get("plate")
                else next(
                    (
                        i
                        for i, g in enumerate(grid)
                        if sections.section(g) != sections.section(group)
                    ),
                    len(grid),
                )
            )
            grid.insert(at, dest)
        elif (
            dest["title"] != group["title"]
            or sections.section(dest) != sections.section(group)
            or record.get("plates")
            and dest.get("plate") != group.get("plate")
        ):
            raise project.Conflict(f"Group {group['id']} changed.")
        dest["panels"].extend(names)
    return grid


def project_review(state, base, gen, record, source, names, *, initial=False):
    part = narrow(record, names)
    selected = previews.panels(source)
    current = previews.panels(base)
    figs = [selected[n] for n in names]
    doc = deepcopy(base)
    if gen is None:
        doc["project_id"] = source["project_id"]
    elif record["base_generation"] and base["project_id"] != source["project_id"]:
        raise project.Conflict("The candidate belongs to another paper.")
    grid = state["grid"]
    added = {n: row for n, row in part["panels"].items() if row["change_kinds"] == ["added"]}
    edits = part["panels"].keys() - added.keys()
    if edits:
        defaults = source.get("paper", {}).get("group_defaults", {})
        for name in edits:
            key = selected[name]["plot_id"]
            if name not in current or current[name]["plot_id"] != key:
                raise project.Conflict("Panel identity changed.")
            if key in defaults:
                doc["paper"].setdefault("group_defaults", {})[key] = defaults[key]
        doc["figures"] = [selected[f["name"]] if f["name"] in edits else f for f in doc["figures"]]
    if added:
        new = dict(part, panels=added)
        if not additions(new) or not current.keys().isdisjoint(added):
            raise project.Conflict("Cannot replace a reviewed panel with a new addition.")
        grid = place(state, new, initial=initial)
        drawings = [selected[n] for n in added]
        resources(doc, source, drawings)
        doc["figures"].extend(drawings)
    paths = {k: v["path"] for k, v in state["tables"].items()}
    for f in figs:
        for src in f["sources"]:
            key = lineage.table_key(src)
            table = record["tables"][key]
            if key in state["tables"] and state["tables"][key] != table:
                raise project.Conflict(f"Table {key} conflicts with the accepted paper.")
            paths[key] = table["path"]
    tables = lineage.tables(doc, paths)
    linked.validate_links(doc)
    proposals.validate_grid(grid, doc)
    raw, version = project.pack(doc)
    project.unpack(raw)
    part.update(
        generation=version,
        base_generation=gen,
        base_grid_hash=project.digest(state["grid"]),
        grid=grid,
        tables=tables,
    )
    if record.get("plates") or initial or "group_review" in record:
        part["before_grid"] = state["grid"]
        part["group_review"] = source_data.numbers(grid, plates.planned(grid))
        part["plates"] = composer.difference(state["grid"], grid)
    return part, doc, raw


def remainder(study, folder, parent, part, raw):
    from . import review_edit

    part.pop("proposal_id")
    part.update(supersedes=parent["proposal_id"], nonce=uuid4().hex)
    key = part["proposal_id"] = project.digest(part)[:32]
    folder.mkdir()
    review_edit.stage(
        study, folder, parent, parent["panels"].keys() - part["panels"].keys(), part["panels"]
    )
    (folder / "candidate.sciplot").write_bytes(raw)
    (folder / "proposal.json").write_bytes(project.encode(part))
    return key


def conflicts(study, state, base, record, source):
    differences = {}
    current = previews.panels(base)
    ids = {f["plot_id"] for f in current.values()}
    names = {n.casefold() for n in current}
    blocked = blocked_inputs(state, record, changed_inputs(study, state, record, {}))
    if record.get("dependencies"):
        deps, _ = proposals.panel_dependencies(
            state, base, current.keys() & record["dependencies"].keys()
        )
        for name, seal in record["dependencies"].items():
            if deps.get(name) != seal:
                blocked[name] = "Panel dependencies changed"
    for f in source["figures"]:
        name = f["name"]
        if name not in record["panels"]:
            continue
        if record["panels"][name]["change_kinds"] == ["added"]:
            if f["plot_id"] in ids or name.casefold() in names:
                blocked[name] = "Panel identity already in use"
                continue
            try:
                resources(deepcopy({k: v for k, v in base.items() if k != "figures"}), source, [f])
                for src in f["sources"]:
                    key = lineage.table_key(src)
                    if key in state["tables"] and state["tables"][key] != record["tables"][key]:
                        raise project.Conflict(f"Table {key} changed.")
            except project.Conflict as exc:
                blocked[name] = str(exc)
                if isinstance(exc, ProfileConflict):
                    for sid, fields in exc.differences.items():
                        differences.setdefault(sid, {}).update(fields)
    for name in linked_set(record, blocked):
        blocked.setdefault(name, "Linked panel needs review")
    return blocked, differences


def current_export(state, gen):
    return bool(
        gen
        and state.get("last_export_generation") == gen
        and state.get("last_export_grid") == project.digest(state["grid"])
    )
