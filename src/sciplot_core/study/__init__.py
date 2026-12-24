"""Shared operations for the CLI, stdio tools and loopback sidecar."""

from sciplot_core.plot_grammar.views import layers as all_layers
from pathlib import Path
from tempfile import TemporaryDirectory

from sciplot_core.current import feedback, figure, manuscript, project, samples
from sciplot_core.current.panel import panel_size
from sciplot_core.current.scene import Panel
from sciplot_core.rendering_contract.profiles import available
from . import composer, history, lineage, plate_labels, preflight, previews, proposals
from .state import Study, install, read


def palette(doc, links):
    profiles = {sid: dict(v) for sid, v in doc.get("paper", {}).get("samples", {}).items()}
    for f in doc["figures"]:
        ids = links["panels"][f["name"]]["samples"]
        for sid in ids:
            if sid in f.get("sample_contract", {}):
                profile = f["sample_contract"][sid]
                profiles.setdefault(
                    sid, dict(color=profile["color"], label=profile["legend_label"])
                )
        if set(ids) <= profiles.keys():
            continue
        layers = {v["dataset_id"]: v for v in all_layers(figure.compile_plot(f))}
        for item in samples.panel_entries(f):
            style = {}
            for mark in layers[item["dataset_id"]]["marks"]:
                style.update(mark["style"])
            color = style.get("marker_color") or style.get("line_color") or style.get("fill_color")
            profiles.setdefault(item["sample_id"], dict(color=color, marker=style.get("marker")))
    for sid, style in profiles.items():
        names = [n for n, p in links["panels"].items() if sid in p["samples"]]
        colors = {
            key: value
            for name in names
            for key, value in links["panels"][name]["colors"].get(sid, {}).items()
        }
        style.update(count=len(names), panels=names, used_colors=colors)
    return profiles


def brief(study, *, sidebar=False, focus=False, cache=None):
    with study.locked():
        state, ctx = read(study.state), read(study.context)
        doc, gen = study.view_document()
        study.selection(ctx, gen)
        pending = proposals.listing(study, pending=True)
        if sidebar:
            recent = history.summary(study)
            label_style = plate_labels.style(doc)
    ctx.setdefault("panel_pins", {})
    if cache:
        links, drift, untracked, errors = cache.inputs(study, state, doc, gen)
    else:
        links = lineage.graph(state, doc)
        drift = lineage.detect_drift(study, state, doc, links)
        untracked = None if focus else lineage.untracked(study, state, links)
        errors = preflight.contract_errors(doc, gen, drift) if sidebar or focus else None
    locked = state["locked_panels"]
    figures = previews.panels(doc)
    result = dict(
        title=state["title"],
        project_file=str(study.file),
        generation=gen,
        figure_count=len(figures),
        soft_warnings={
            name: warnings
            for name in figures
            if (warnings := state.get("renders", {}).get(name, {}).get("soft_warnings"))
        },
        context=ctx,
        locked_panels=locked,
        drift=drift,
        pending_proposals=[
            {k: p[k] for k in ("proposal_id", "agent", "title", "kind", "created_at")}
            | dict(panels=list(p["panels"]))
            for p in pending
        ],
    )
    if focus:
        result["context"] = {
            k: ctx[k] for k in ("selected_panel", "selected_proposal", "panel_notes", "panel_pins")
        }
        if ctx.get("last_feedback"):
            result["context"]["last_feedback"] = ctx["last_feedback"]
        result["preflight_errors"] = errors
        return result
    health = {}
    for row in drift:
        for n in row["direct_panels"] + row["review_panels"]:
            health[n] = "statistics_pending" if row["code"] == "statistics_pending" else "stale"

    def slot(name):
        f = figures[name]
        size = panel_size(f)
        return dict(
            name=name,
            rule_id=f["rule_id"],
            panel_size=size,
            span=f["spec"]["layout"]["width_mm"] / 60,
            width_mm=f["spec"]["layout"]["width_mm"],
            height_mm=f["spec"]["layout"]["height_mm"],
            status=health.get(name, "locked" if name in locked else "ok"),
            samples=links["panels"][name]["samples"],
        )

    grid = [dict(g, panels=[slot(n) for n in g["panels"]]) for g in state["grid"]]
    result.update(
        pinned_decisions=[d for d in state["decisions"] if d["pinned"]],
        samples=palette(doc, links),
        grid=grid,
        untracked_files=untracked,
    )
    if sidebar:
        from .rebuild import signature

        key = signature(state, gen, drift) if drift else None
        result.update(
            rebuild_key=key,
            history=recent,
            theme=doc.get("paper", {}).get("theme", "default"),
            styles=available(doc.get("paper", {}).get("theme", "default")),
            archived_panels=[name for name, f in figures.items() if f.get("archived_render")],
            initial_plate=composer.initial(),
            plate_label=label_style,
            grid_hash=project.digest(state["grid"]),
            reviews=[
                dict(
                    p,
                    panels={
                        name: dict(
                            row,
                            layout_issues=feedback.layout_issues(row),
                            soft_warnings=row.get("receipt", {}).get("soft_warnings", []),
                        )
                        for name, row in p["panels"].items()
                    },
                    historical_candidate=proposals.historical_candidate(study, p),
                    stale=proposals.stale(state, gen, p)
                    or ("rebuild" in p and p["rebuild"] != key),
                )
                for p in pending
            ],
            lineage=dict(**links, raw=state["raw_files"], scripts=state["scripts"]),
            figures_path=str(study.root / "figures"),
            delivery=preflight.delivery(study, state, gen),
        )
        result["preflight"] = preflight.inspect(doc, result, errors)
    return result


def ensure_current(study, state, doc):
    scanned = {}
    if not doc["figures"] or lineage.detect_drift(
        study, state, doc, lineage.graph(state, doc), scanned=scanned
    ):
        raise ValueError(
            "Add panels and resolve upstream drift and statistics reviews before delivering."
        )
    return scanned


def deliver(study, req):
    from sciplot_core.current import workbook

    state, _, doc, gen = study.snapshot()
    ensure_current(study, state, doc)
    dest = study.root / Path(req.get("output_dir", "delivery"))
    if (
        dest.parent != study.root
        or dest.name in {".", "..", "raw", "scripts", "prepared", "figures", ".sciplot"}
        or dest.is_symlink()
        or dest.exists()
        and not dest.is_dir()
    ):
        raise ValueError("Select a delivery directory under the study root.")
    workbook_schema = workbook.SCHEMA
    old = state.get("delivery", {})
    baseline = {}
    if old.get("delivery") == str(dest) and dest.is_dir():
        previous = manuscript.receipt(dest, old["manifest_sha256"])
        if (
            old["generation"] == gen
            and previous["tiff"] == req.get("tiff", False)
            and old.get("workbook_schema") == workbook_schema
        ):
            from sciplot_core.current.contracts import validate_saved_units

            for fig in doc["figures"]:
                validate_saved_units(fig)
            with study.locked():
                latest = read(study.state)
                if study.document()[1] != gen or latest.get("delivery") != old:
                    raise project.Conflict("Delivery changed during verification.")
                ensure_current(study, latest, doc)
                return dict(old, reused=True)
        if previous["panels"].keys() <= manuscript.named_panels(doc).keys():
            baseline = dict(since=dest, manifest_sha256=old["manifest_sha256"])
    with TemporaryDirectory(dir=study.meta) as tmp:
        stage = Path(tmp) / "export"
        request = Path(tmp) / "selection.json"
        request.write_bytes(
            project.encode(
                dict(
                    tiff=req.get("tiff", False),
                    projects=[
                        dict(
                            file=str(study.file),
                            project_id=doc["project_id"],
                            expected_generation=gen,
                        )
                    ],
                )
            )
        )
        report = manuscript.run(request, output_dir=stage, **baseline)
        digest = report["manifest_sha256"]
        verified = manuscript.run(request, verify=stage, manifest_sha256=digest)["verified"]
        result = dict(
            generation=gen,
            verified=verified,
            delivery=str(dest),
            manifest_sha256=digest,
            workbook_schema=workbook_schema,
        )
        with study.locked(), study.publish():
            latest = read(study.state)
            if study.document()[1] != gen or latest.get("delivery", {}) != old:
                raise project.Conflict("Recheck the latest project before delivery.")
            ensure_current(study, latest, doc)
            if dest.is_symlink():
                raise ValueError("Linked delivery directory.")
            if dest.exists() and any(dest.iterdir()):
                if old.get("delivery") != str(dest):
                    raise ValueError("Choose an empty output directory.")
                manuscript.receipt(dest, old["manifest_sha256"])
            install(study.meta, {dest: stage, study.state: dict(latest, delivery=result)})
    return result


def handle(path, request, *, renderer=None):
    if not isinstance(request, dict):
        raise ValueError("Expected a study request object.")
    return operate(Study(path), request, renderer)


def operate(study, request, renderer=None):
    op = request.get("op", "brief")
    if op == "init":
        return study.init(request.get("title"))
    if op in ("brief", "status"):
        return brief(study)
    if op == "rebuild":
        from .rebuild import rebuild

        return rebuild(study, renderer)
    if op == "gc":
        from . import gc

        return gc.collect(study)
    if op == "sync":
        from sciplot_core.current.publication import worker

        with worker(renderer) as engine:
            return dict(synced=len(previews.sync(study, engine)))
    if op == "context":
        return study.focus(request)
    if op == "register":
        return lineage.register(study, request)
    if op == "impact":
        state, _, doc, _ = study.snapshot()
        return lineage.impact(state, lineage.graph(state, doc), request)
    if op == "propose":
        return proposals.propose(study, request, renderer)
    if op == "history":
        with study.locked():
            return dict(history=history.summary(study))
    if op == "rollback":
        return proposals.propose(study, dict(request, kind="rollback"), renderer)
    if op == "proposals":
        with study.locked():
            return dict(proposals=proposals.listing(study))
    if op == "accept":
        return proposals.accept(
            study, request["proposal_id"], renderer, restore=request.get("restore_missing") is True
        )
    if op == "reject":
        return proposals.reject(study, request["proposal_id"], request.get("reason", ""))
    if op == "source_data":
        from .source_data import export

        return export(study, request)
    if op == "export":
        from .exports import export

        return export(study, request, renderer)
    if op == "deliver":
        return deliver(study, request)
    if op == "inspect":
        _, _, doc, gen = study.snapshot()
        panel = Panel(previews.panels(doc)[request["panel"]])
        _, points = panel.observe(request.get("watch", {}))
        return dict(
            **panel.overview(),
            generation=gen,
            watch=points,
            properties=proposals.properties(panel.fig),
        )
    raise ValueError("Unknown study operation.")
