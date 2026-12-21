"""Bounded pre-accept snapshots, committed under the same lease as Paper.sciplot."""

from sciplot_core.current import project
from .state import now, read

LIMIT = 15


def records(study):
    path = study.path(".sciplot/history/index.json", ".sciplot", exists=False)
    return read(path) if path.exists() else []


def summary(study):
    return [
        dict(
            id=project.digest(row),
            **{k: row[k] for k in ("title", "created_at", "panels")},
        )
        for row in records(study)
    ]


def snapshot(study, state, proposal):
    rows = records(study)
    folder = study.meta / "history"
    folder.mkdir(exist_ok=True)
    grid = state["grid"]

    def slots(groups):
        return {n: (g["id"], i) for g in groups for i, n in enumerate(g["panels"])}

    before, after = slots(grid), slots(proposal["grid"])
    moved = {n for n in before if before[n] != after.get(n)}
    entry = dict(
        created_at=now(),
        title=proposal["title"],
        proposal_id=proposal["proposal_id"],
        generation=proposal["base_generation"],
        panels=sorted(moved.union(proposal["panels"], proposal["review_panels"])),
        grid=grid,
        paths={k: t["path"] for k, t in state["tables"].items()},
    )
    rows.insert(0, entry)
    return {
        folder / (project.digest(entry) + ".sciplot"): study.file.read_bytes(),
        folder / "index.json": rows[:LIMIT],
        **{folder / (project.digest(r) + ".sciplot"): None for r in rows[LIMIT:]},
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
            study.path(source, "prepared", exists=False)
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
