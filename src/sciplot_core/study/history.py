"""Bounded pre-accept snapshots, committed under the same lease as Paper.sciplot."""

from sciplot_core.current import project
from .composer import positions
from . import revisions
from .state import now, read

LIMIT = 15


def records(study):
    path = study.path(".sciplot/history/index.json", ".sciplot", exists=False)
    return read(path) if path.exists() else []


def summary(study):
    return [
        dict(
            id=project.digest(row),
            **({"palette": True} if row.get("palette") else {}),
            **{k: row[k] for k in ("title", "created_at", "panels")},
        )
        for row in records(study)
    ]


def resolved_candidates(study, key, successor, annotations):
    """Retain addressed comments separately from accepted paper snapshots."""
    path = study.path(".sciplot/history/resolved-candidates.json", ".sciplot", exists=False)
    path.parent.mkdir(exist_ok=True)
    rows = read(path) if path.exists() else []
    entry = dict(proposal_id=key, successor=successor, created_at=now(), **annotations)
    return {path: [entry, *rows[: LIMIT - 1]]}


def snapshot(study, state, proposal, base):
    rows = records(study)
    folder = study.meta / "history"
    folder.mkdir(exist_ok=True)
    grid = state["grid"]

    before, after = positions(grid), positions(proposal["grid"])
    moved = {n for n in before if before[n] != after.get(n)}
    entry = dict(
        created_at=now(),
        title=proposal["title"],
        proposal_id=proposal["proposal_id"],
        generation=proposal["base_generation"] or project.generation(base),
        panels=sorted(moved.union(proposal["panels"], proposal["review_panels"])),
        grid=grid,
        paths={k: t["path"] for k, t in state["tables"].items()},
    )
    if proposal["kind"] == "palette":
        entry["palette"] = True
    removed = {n for n, info in proposal["panels"].items() if "removed" in info["change_kinds"]}
    archived = (
        set(proposal["panels"])
        if (proposal["kind"] in revisions.KINDS or "resolution" in proposal)
        and "rebuild" not in proposal
        else removed
    )
    archived.difference_update(proposal.get("renames", {}))
    if archived:
        ctx = read(study.context)
        annotations = {
            key: {n: ctx[key][n] for n in archived if n in ctx.get(key, {})}
            for key in revisions.FIELDS
        }
        if any(annotations.values()):
            entry["annotations"] = annotations
    rows.insert(0, entry)
    expired = [project.digest(r) for r in rows[LIMIT:]]
    return {
        folder / (project.digest(entry) + ".sciplot"): study.file.read_bytes()
        if proposal["base_generation"]
        else project.pack(base)[0],
        folder / "index.json": rows[:LIMIT],
        **{folder / (key + ".sciplot"): None for key in expired},
    }


def restore(study, key, base):
    with study.locked():
        row = next((r for r in records(study) if project.digest(r) == key), None)
        if row is None:
            raise ValueError("Unknown or expired snapshot.")
        path = study.path(f".sciplot/history/{key}.sciplot", ".sciplot")
        doc, generation = project.read(path)
        if generation != row["generation"] or doc["project_id"] != base["project_id"]:
            raise ValueError("Snapshot differs from the recorded paper.")
        for source in row["paths"].values():
            study.table_path(source, exists=False)
        return doc, row


def guard_inputs(study, record):
    """Pin the files present at review time, keeping the historical hashes in tables."""
    from .lineage import disk_hash

    for table in record["tables"].values():
        path = table["path"]
        actual = disk_hash(study, path)
        if actual is None:
            raise ValueError(f"请先恢复标准表 {path}。")
        record["inputs"][path] = actual
        if actual != table["sha256"]:
            record["warnings"].append(
                dict(
                    code="prepared_changed",
                    message=f"{path} 与历史数据不同。回退不会覆盖标准表，重新核对前无法交付。",
                )
            )


def preview(study, key, name, renderer):
    from .previews import _panel_slug
    from . import previews
    from .state import install

    doc, _ = restore(study, key, study.snapshot()[2])
    fig = previews.panels(doc)[name]
    slug = _panel_slug(fig, doc)
    path = study.path(f".sciplot/cache/hist-{key}-{slug}.png", ".sciplot", exists=False)
    if path.exists():
        return path.read_bytes()
    _, image, _ = previews.render(study, doc, fig, renderer)
    with study.locked():
        if not path.exists() and (study.meta / "history" / (key + ".sciplot")).is_file():
            install(study.meta, {path: image})
    return image


def diff(study, key, name):
    from sciplot_core.current.panel import panel_size
    from . import previews, proposals

    _, _, current, generation = study.snapshot()
    past, _ = restore(study, key, current)
    before = previews.panels(past).get(name)
    after = previews.panels(current).get(name)
    if before is None and after is None:
        raise ValueError("Unknown panel in both versions.")
    return dict(
        generation=generation,
        before_size=panel_size(before) if before else None,
        after_size=panel_size(after) if after else None,
        changes=proposals.difference(before, after) if after else [],
        change_kinds=proposals.compare(past, current, restoring=True).get(name, []),
    )
