"""Refresh a frozen set of prepared measurements through normal proposal review."""

from sciplot_core.rendering_contract import domains
from copy import deepcopy
from sciplot_core.current import changes, external_stats, figure, project, revision, scale_groups
from sciplot_core.current.tables import ScopedSource
from . import lineage, proposals
from .state import read, install


@domains.scoped("base")
def prepare(study, base, generation, changeset):
    doc = deepcopy(base)
    scale_groups.release(doc)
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
        from sciplot_core.current.view_graph import rebind as replace_bindings, binding_key

        dirty = {
            binding_key(src["binding_id"])
            for src in f["sources"]
            if "link" not in src
            and "paper_table" not in src
            and lineage.table_key(src) in changeset
        }
        if dirty:
            patches = {}
            for src in f["sources"]:
                key = binding_key(src["binding_id"])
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
                if src.get("statistic_role") == "means":
                    continue
                if "statistic_role" in src:
                    patches.setdefault(key, {})[src.get("input_role", src["statistic_role"])] = raw
                else:
                    patches[key] = raw
            old = figure.token(f)
            replace_bindings(f, doc, dict(bindings=patches), edit.cache, incremental=True)
            if old == figure.token(f):
                continue
            revision.check_fits(f, dirty, set())
            edit.touch(f, figure.fit(f))
    lineage.record_checks(doc, {k: row["actual"] for k, row in changeset.items() if k not in named})
    changes.finalize(doc)
    return doc


def signature(state, gen, drift):
    return project.digest([gen, state["grid"], state["scripts"], state["raw_files"], drift])


def rebuild(study, renderer):
    from sciplot_core.current.geometry import StatisticsPending as DerivedPending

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
            cascade = scale_groups.synchronize(doc, candidate)
        except (revision.FitReviewRequired, DerivedPending) as pending:
            return dict(status="statistics_pending", issues=pending.issues)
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
        proposals.check_scale_locks(state, cascade)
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
        record = proposals.propose(
            study, req, renderer, rebuild=(candidate, key, changeset, cascade)
        )
        return summary(record)


def summary(record):
    return dict(
        status=record["status"], proposal_id=record["proposal_id"], panels=list(record["panels"])
    )
