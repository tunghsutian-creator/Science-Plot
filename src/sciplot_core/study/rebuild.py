"""Refresh a frozen set of prepared measurements through normal proposal review."""

from sciplot_core.plot_grammar.views import layers as all_layers
from copy import deepcopy
from sciplot_core.current import changes, external_stats, figure, project, revision
from sciplot_core.current.tables import dataset, snapshot, ScopedSource
from sciplot_core.rendering_contract.quantities import canonical_unit
from . import lineage, proposals
from .state import read, install


class StatisticsPending(ValueError):
    """An external summary cannot be reconstructed by a renderer."""


def rebind(edit, study, f, src, change):
    """Use the exact stored column names, units and row policies; never infer new channels."""
    ds = f["datasets"][src["dataset_id"]]
    ref = ds["provenance"]["sources"][0]
    rows = ref["table_selection"]
    path = change["path"]
    table = snapshot(study.path(path, "prepared"), rows["sheet"], edit.cache)
    if table.sha256 != change["actual"]:
        raise project.Conflict(f"{path}: table changed during rebuild.")
    old = ds["columns"]
    indices = {}
    for key, column in old.items():
        matches = [i for i, name in enumerate(table.headers) if name == column["label"]]
        if len(matches) != 1:
            raise ValueError(
                f"{path}: missing or ambiguous column {column['label']}. Rebind it explicitly."
            )
        indices[key] = matches[0]
    if (unit_row := rows.get("unit_row")) is not None:
        for key, col in indices.items():
            value = str(table.rows[unit_row][col] or "").strip()
            if canonical_unit(value) != old[key]["unit"]:
                raise ValueError(f"{path} changed unit_row. Rebind the input explicitly.")
    values, region, categories = dataset(
        table,
        indices,
        {k: c["unit"] for k, c in old.items()},
        start=rows["data_start_row"],
        sample_row=rows.get("sample_row"),
        unit_row=rows.get("unit_row"),
        categorical="categories" in src,
        grouped="boxes" in src,
        single_point=len(old["x"]["values"]) == 1,
    )
    if rows.get("sample_row") is not None:
        identity = rows.get("sample_value", src.get("sample_id", src["sample"]))
        if region["sample_value"] != identity:
            raise ValueError(f"{path} changed sample_row. Rebind the input explicitly.")
    if categories != src.get("categories", []):
        raise ValueError(f"{path} changed sample order. Rebind the input explicitly.")
    raw = {}
    if "raw_y" in src:
        from sciplot_core.current.prepare import raw_heat_flow

        raw = raw_heat_flow(
            table, src["raw_y_header"], rows["data_start_row"], values, indices, src["y_quantity"]
        )
    if values == old and raw.get("raw_y") == src.get("raw_y"):
        return False
    if "y_low" in values and any(
        not lo <= y <= hi
        for lo, y, hi in zip(*(values[k]["values"] for k in ("y_low", "y", "y_high")), strict=True)
    ):
        raise ValueError("Intervals must enclose each observation.")
    dependency = f.get("composition", {}).get("dependencies", {}).get(src["dataset_id"])
    if (
        src.keys() & {"statistics", "boxes", "box_review", "mean_evidence", "radar_values"}
        or src.get("series_role") in ("fit", "fit_component")
        or dependency
        and not dependency["observed"]
    ):
        raise StatisticsPending(f["name"], path)
    src.update(raw)
    ds["columns"] = values
    ref.update(
        sha256=table.sha256,
        table_selection=region,
        column_indices=indices,
        rows=list(range(region["data_start_row"], region["data_end_row"])),
    )
    if "z" in values and "composition" not in f:
        from sciplot_core.current.figure import grid_values

        mark = next(
            layer for layer in all_layers(f["spec"]) if layer["dataset_id"] == src["dataset_id"]
        )["marks"][0]
        if grid_values(values) != mark["grid"]:
            raise ValueError("Changing the scalar mesh requires an explicit revision.")
        if mark.get("automatic_color_range"):
            z = values["z"]["values"]
            mark["color_range"] = [min(z), max(z)]
    return True


def prepare(study, base, generation, changeset):
    doc = deepcopy(base)
    edit = changes.Edit(doc, generation)
    named = doc.get("paper", {}).get("tables", {})
    refresh = [
        dict(table=k, source=ScopedSource(study.root, study.path(r["path"], "prepared")))
        for k, r in changeset.items()
        if k in named
    ]
    if refresh:
        revision.refresh(edit, dict(refresh=refresh))
        for item in refresh:
            key = item["table"]
            if named[key]["sha256"] != changeset[key]["actual"]:
                raise project.Conflict(f"{key}: table changed during rebuild.")
    for f in doc["figures"]:
        if "bindings" in f:
            from sciplot_core.current.view_graph import rebind as replace_bindings

            dirty = {
                src["binding_id"].split(":")[0]
                for src in f["sources"]
                if lineage.table_key(src) in changeset
            }
            if dirty:
                patches = {}
                for src in f["sources"]:
                    key = src["binding_id"].split(":")[0]
                    if key not in dirty:
                        continue
                    loc = src["relative_path"]
                    change = changeset.get(lineage.table_key(src))
                    raw = dict(source=ScopedSource(study.root, study.path(loc, "prepared")))
                    if change:
                        raw.update(sha256=change["actual"])
                    else:
                        raw.update(
                            sha256=f["datasets"][src["dataset_id"]]["provenance"]["sources"][0][
                                "sha256"
                            ]
                        )
                    if "statistic_role" in src:
                        patches.setdefault(key, {})[src["statistic_role"]] = raw
                    else:
                        patches[key] = raw
                replace_bindings(f, doc, dict(bindings=patches), edit.cache)
                revision.check_fits(f, dirty, set())
                edit.touch(f, figure.fit(f))
            continue
        modified = set()
        for src in f["sources"]:
            key = lineage.table_key(src)
            if "link" in src or key not in changeset:
                continue
            if rebind(edit, study, f, src, changeset[key]):
                modified.add(src["dataset_id"])
        if modified:
            revision.check_fits(f, modified, set())
            edit.touch(f, figure.fit(f))
    lineage.record_checks(doc, {k: row["actual"] for k, row in changeset.items() if k not in named})
    changes.finalize(doc)
    return doc


def signature(state, gen, drift):
    return project.digest([gen, state["grid"], state["scripts"], state["raw_files"], drift])


def rebuild(study, renderer):
    # Serialize duplicate rebuild requests without holding the study's publication lock.
    with project.directory_lock(study.proposals):
        state, _, doc, gen = study.snapshot()
        links = lineage.graph(state, doc)
        drift = lineage.detect_drift(study, state, doc, links)
        if not drift:
            return dict(status="current", panels=[])
        blocked = [d for d in drift if d["code"] != "prepared_changed" or d["actual"] is None]
        if blocked:
            return dict(status="blocked", issues=blocked)
        changeset = {r["table"]: r for r in drift}
        key = signature(state, gen, drift)
        with study.locked():
            latest = read(study.state)
            for other in proposals.listing(study, pending=True):
                if other.get("rebuild") != key:
                    continue
                if other.get("submission_hash") != proposals.submission_target(latest, other):
                    continue
                proposals.check_base(study, latest, other)
                return summary(other)
        try:
            candidate = prepare(study, doc, gen, changeset)
        except revision.FitReviewRequired as pending:
            return dict(status="statistics_pending", issues=pending.issues)
        except StatisticsPending as pending:
            name, path = pending.args
            return dict(status="statistics_pending", issues=[dict(name=name, path=path)])
        affected = proposals.compare(doc, candidate)
        if not affected:
            with study.locked():
                latest = read(study.state)
                if study.document()[1] != gen:
                    raise project.Conflict("Paper changed during comparison.")
                aliases = latest.setdefault("equivalent_inputs", {})
                for key, d in changeset.items():
                    if lineage.disk_hash(study, d["path"]) != d["actual"]:
                        raise project.Conflict("Table changed during comparison.")
                    aliases[key] = [lineage.binding(doc, key, links["tables"][key]), d["actual"]]
                with study.publish():
                    install(study.meta, {study.state: latest})
            return dict(status="current", panels=[])
        locks = sorted({n for row in drift for n in row["locked_panels"]})
        if locks:
            return dict(status="locked_conflict", locked_panels=locks)
        reviews = external_stats.pending(candidate)
        if reviews:
            return dict(status="statistics_pending", issues=reviews)
        req = dict(
            kind="revise",
            title="更新标准表",
            agent="SciPlot",
            base_generation=gen,
            base_grid_hash=project.digest(state["grid"]),
        )
        record = proposals.propose(study, req, renderer, rebuild=(candidate, key, changeset))
        return summary(record)


def summary(record):
    return dict(
        status=record["status"], proposal_id=record["proposal_id"], panels=list(record["panels"])
    )
