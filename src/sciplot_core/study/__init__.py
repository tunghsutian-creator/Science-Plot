"""Shared operations for the CLI, stdio tools and loopback sidecar."""

from sciplot_core.plot_grammar.views import layers as all_layers

from sciplot_core.current import feedback, figure, project, samples
from sciplot_core.current.panel import panel_size
from sciplot_core.current.addresses import catalog
from sciplot_core.rendering_contract.profiles import available
from sciplot_core.rendering_contract.journals import profile as journal_profile
from . import (
    composer,
    derivation,
    history,
    lineage,
    plate_labels,
    preflight,
    previews,
    proposals,
    revisions,
    selection,
)
from .inspection import inspect_panel, resolve_pins
from .state import Study, read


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


def brief(study, *, sidebar=False, focus=False, queue=False, cache=None):
    with study.locked():
        state, ctx = read(study.state), read(study.context)
        doc, gen = study.view_document()
        if queue:
            rows = revisions.queue(state, ctx, previews.panels(doc), study=study)
            return dict(
                generation=gen, revision_queue=rows, revision_queue_summary=revisions.summary(rows)
            )
        if focus:
            queue_summary = revisions.summary(revisions.queue(state, ctx, study=study))
        pending = proposals.listing(study, pending=True)
        if sidebar:
            recent = history.summary(study)
            label_style = plate_labels.style(doc)
    ctx.setdefault("panel_pins", {})
    scanned = {}
    if cache:
        links, drift, untracked, errors = cache.inputs(
            study, state, doc, gen, scanned=scanned, pending=pending
        )
    else:
        links = lineage.graph(state, doc)
        drift = lineage.detect_drift(study, state, doc, links, scanned=scanned)
        untracked = None if focus else lineage.untracked(study, state, links)
        errors = (
            preflight.contract_errors(doc, gen, drift, state["grid"]) if sidebar or focus else None
        )
    locked = state["locked_panels"]
    figures = previews.panels(doc)
    targets = {}
    for name, fig in figures.items():
        objects = catalog(fig["declaration"])
        targets[name] = list(objects)
        resolve_pins(objects, ctx["panel_pins"].get(name, []), fig["declaration"]["layout"])
    statuses = {
        p["proposal_id"]: selection.status(study, state, gen, p, scanned, drift=drift)
        for p in pending
    }
    actionable = sum(not item["stale"] for item in statuses.values())
    fields = (
        ("proposal_id", "kind")
        if focus
        else ("proposal_id", "agent", "title", "kind", "created_at")
    )
    result = dict(
        targets=targets,
        pending_proposal_count=len(pending),
        actionable_proposal_count=actionable,
        stale_proposal_count=len(pending) - actionable,
        current_export=selection.current_export(state, gen),
        journal=doc.get("paper", {}).get("journal", "house"),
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
            {k: p[k] for k in fields}
            | dict(panels=list(p["panels"]))
            | {k: v for k, v in statuses[p["proposal_id"]].items() if v}
            for p in pending
        ],
    )
    if not sidebar:
        from .preferences import personal

        try:
            defaults = personal()["defaults"]
            style = {k: defaults[k] for k in ("palette", "theme") if k in defaults}
            if style:
                result["personal_style"] = style
        except (ValueError, OSError):
            result["personal_style"] = {"error": True}
    if state.get("import_batches"):
        result["import_batches"] = state["import_batches"]
    if focus:
        result["revision_queue_summary"] = queue_summary
        context = result["context"] = {k: ctx[k] for k in ("selected_panel", "selected_proposal")}
        if (
            not revisions.focus(study, ctx, result["pending_proposals"], figures)
            and not ctx["selected_proposal"]
        ):
            context.update(
                {k: ctx[k] for k in ("panel_notes", "panel_pins", "last_feedback") if k in ctx}
            )
        result["preflight_errors"] = errors
        return result
    health = {}
    for row in drift:
        for n in row["direct_panels"] + row["review_panels"]:
            health[n] = "statistics_pending" if row["code"] == "statistics_pending" else "stale"

    def slot(name):
        f = figures[name]
        size = panel_size(f)
        note = state.get("renders", {}).get(name, {}).get("quality_notes")
        return dict(
            name=name,
            **({"quality_notes": note} if note else {}),
            **({"has_derivation": True} if derivation.has_cards(f) else {}),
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

        from . import preferences, sections, source_data
        from sciplot_core.current.themes import current_palette
        from sciplot_core.rendering_contract import palettes

        numbering = source_data.reply_numbers(state["grid"])
        for group, code in sections.numbered(grid, rebuttal=True):
            group.update(section="rebuttal", figure="Fig. " + code)
            for panel in group["panels"]:
                panel["figure"] = numbering[panel["name"]]

        try:
            result["preferences"] = preferences.summary(doc)
        except (ValueError, OSError) as exc:
            result["preferences"] = {"error": str(exc)}
        key = signature(state, gen, drift) if drift else None
        result.update(
            milestone_ids=sorted(state.get("milestones", {})),
            single_mm=journal_profile(result["journal"])["retarget"]["single_mm"]
            if doc.get("paper", {}).get("column_profile") == result["journal"]
            else journal_profile(result["journal"])["single_mm"],
            rebuild_key=key,
            history=recent,
            palettes=palettes.catalog(),
            palette=current_palette(doc),
            palette_undo=recent[0]["id"] if recent and recent[0].get("palette") else None,
            theme=doc.get("paper", {}).get("theme", "default"),
            styles=available(doc.get("paper", {}).get("theme", "default")),
            initial_plate=composer.initial(doc),
            plate_label=label_style,
            grid_hash=project.digest(state["grid"]),
            reviews=[
                dict(
                    p,
                    panels={
                        name: dict(
                            row,
                            invariance_report=p.get("invariance_report", {}).get(name),
                            layout_issues=feedback.layout_issues(row),
                            soft_warnings=row.get("receipt", {}).get("soft_warnings", []),
                            quality_notes=row.get("receipt", {}).get("quality_notes"),
                        )
                        for name, row in p["panels"].items()
                    },
                    **statuses[p["proposal_id"]],
                )
                for p in pending
            ],
            lineage=dict(**links, raw=state["raw_files"], scripts=state["scripts"]),
            figures_path=str(study.root / "figures"),
            delivery=preflight.delivery(study, state, gen),
        )
        result["preflight"] = preflight.inspect(
            sections.manuscript(doc, state["grid"]), result, errors
        )
    return result


class DeliveryBlocked(ValueError):
    def __init__(self, code, message, issues):
        super().__init__(message)
        self.reason_code = code
        self.issues = issues


def require_accepted(study, doc):
    if doc["figures"]:
        return
    count = len(proposals.listing(study, pending=True))
    action = (
        "Stop and ask the user to review and accept the pending proposal in Workbench."
        if count
        else "Submit a proposal for user review in Workbench first."
    )
    raise DeliveryBlocked(
        "no_accepted_figures",
        f"No accepted panels. {count} proposal(s) awaiting user acceptance. {action} "
        "Never package or edit files from .sciplot/proposals/.",
        [dict(code="no_accepted_figures", pending_proposal_count=count)],
    )


def require_resolved(drift):
    if any(row["code"] != "statistics_pending" for row in drift):
        raise DeliveryBlocked(
            "upstream_drift",
            "Resolve upstream drift and refresh the affected panels before delivery.",
            drift,
        )
    if drift:
        raise DeliveryBlocked(
            "statistics_pending",
            "Review and submit the pending external statistics before delivery.",
            drift,
        )


def ensure_current(study, state, doc):
    require_accepted(study, doc)
    scanned = {}
    require_resolved(
        lineage.detect_drift(study, state, doc, lineage.graph(state, doc), scanned=scanned)
    )
    return scanned


def handle(path, request, *, renderer=None):
    if not isinstance(request, dict):
        raise ValueError("Expected a study request object.")
    op = request.get("op", "brief")
    if not isinstance(op, str):
        raise ValueError("Supply a study operation name.")
    alias = op.removeprefix("sciplot_")
    if alias == "discover":
        alias = "study_discover"
    if alias in {
        "study_discover",
        "rules_catalog",
        "study_brief",
        "study_list",
        "study_impact",
        "study_milestone",
        "panel_inspect",
        "panel_recipe",
        "proposal_preview",
        "panel_crop",
        "open_workbench",
        "statistical_summary",
        "table_inspect",
        "raw_inspect",
        "manuscript_ledger",
        "study_propose",
        "study_preflight",
        "app",
    }:
        from .mcp import json_request

        fields = {k: v for k, v in request.items() if k != "op"}
        if alias == "statistical_summary":
            for old, new in (("base_generation", "expected"), ("base_grid_hash", "grid_hash")):
                if old in fields:
                    if new in fields:
                        raise ValueError(f"Use either {old} or {new}.")
                    fields[new] = fields.pop(old)
        return json_request(path, renderer, alias, fields)
    if op == "propose" and ("return_preview" in request or isinstance(request.get("paper"), str)):
        from .mcp import json_request

        fields = {k: v for k, v in request.items() if k != "op"}
        if isinstance(fields.get("paper"), dict):
            proposals._check_body(request, None)
            fields["paper_config"] = fields.pop("paper")
        return json_request(path, renderer, "study_propose", fields)
    study = Study(path or ".")
    study.explicit = path is not None
    data = operate(study, request, renderer)
    if op == "propose":
        from .daemon import wake

        wake(study, data)
    return data


def operate(study, request, renderer=None, *, interactive=False):
    op = request.get("op", "brief")
    if op == "milestone":
        from .milestones import manage

        return manage(study, request)
    if op == "statistical_summary":
        from .statistical_report import summary

        return summary(study, request.get("base_generation"), request.get("base_grid_hash"))
    if op == "manuscript_ledger":
        from .manuscript_ledger import ledger

        return ledger(
            study,
            request.get("baseline_sample"),
            request.get("since_generation"),
            request.get("since_milestone"),
        )
    if op == "derivation":
        from .derivation import cards

        return cards(
            study,
            request["panel"],
            request["target"],
            request.get("base_generation"),
            request.get("proposal_id"),
        )
    if op == "panel_recipe":
        from . import recipes

        return recipes.public(study, request["panel"], request.get("source_paper"))
    if op == "preflight":
        from .proposal_review import preflight as check_proposal

        return check_proposal(study, request, renderer)
    if op == "table_inspect":
        from .table_inspect import inspect_table

        return inspect_table(study, request)
    if op == "init":
        return study.init(request.get("title"))
    if op in ("brief", "status"):
        if request.get("scope") == "preferences":
            from .preferences import summary

            return summary(study.snapshot(readonly=True)[2])
        scope = request.get("scope")
        return brief(study, focus=scope == "focus", queue=scope == "revision_queue")
    if op == "rebuild":
        from .rebuild import rebuild

        return rebuild(study, renderer)
    if op == "gc":
        from . import gc

        return gc.collect(study)
    if op == "sync":
        from sciplot_core.current.publication import worker

        with worker(renderer) as engine:
            return dict(
                synced=len(
                    previews.sync(
                        study,
                        engine,
                        restore=request.get("restore_outputs") is True,
                        expected=request.get("base_generation"),
                    )
                )
            )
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
        fields = {"op", "proposal_id", "restore_missing", "reason", "panels", "review_token"}
        if request.keys() - fields:
            raise ValueError("Unknown acceptance field. Use the Workbench for interactive review.")
        return proposals.accept(
            study,
            request["proposal_id"],
            renderer,
            restore=request.get("restore_missing") is True,
            interactive=interactive,
            **{k: request[k] for k in ("panels", "review_token") if k in request},
        )
    if op == "reject":
        return proposals.reject(study, request["proposal_id"], request.get("reason", ""))
    if op == "source_data":
        from .source_data import export

        return export(study, request)
    if op == "export_rebuttal":
        from .rebuttal import export

        return export(study, request, renderer)
    if op == "export":
        from .exports import export

        return export(study, request, renderer)
    if op == "deliver":
        from .exports import deliver

        return deliver(study, request)
    if op == "inspect":
        name = request["panel"]
        from . import review_edit

        key = request.get("proposal_id")
        with study.locked(readonly=True):
            ctx = read(study.context)
            if "proposal_id" not in request:
                state = read(study.state)
                doc, gen = study.document()
                if name not in previews.panels(doc):
                    key = review_edit.resolve(study, state, gen, {name})
            if key or "proposal_id" in request:
                doc, record = study.review_document(key, name)
                gen = record["generation"]
                ctx = ctx.get("proposal_annotations", {}).get(key, {})
        fig = previews.panels(doc)[name]
        result = inspect_panel(fig, gen, ctx.get("panel_pins", {}).get(name, []), request)
        if key:
            result["proposal_id"] = key
        if request.get("detail") == "full" and "target" not in request:
            from .inspection import projection

            receipt = (
                record["panels"][name]["receipt"] if key else state.get("renders", {}).get(name, {})
            )
            result.update(
                projection=projection(fig, figure.compile_plot(fig)),
                soft_warnings=receipt.get("soft_warnings", []),
            )
        return result
    alias = op.removeprefix("sciplot_")
    if alias.startswith("study_") and alias != "study_switch":
        from .mcp import TOOLS

        if any(t["name"] == "sciplot_" + alias for t in TOOLS):
            short = alias.removeprefix("study_")
            raise ValueError(
                f'Unknown study operation. Use op="{short}" for Study or sciplot_{alias} for MCP.'
            )
    raise ValueError("Unknown study operation.")
