"""Apply selected sample styles by saved scientific identity, in one archive save."""
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_document.schema import closed
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_engine.typed_intent import line_style_targets, point_marker_targets
from sciplot_core.plot_grammar.house import StyleResolver
from sciplot_core.plot_grammar.styles import COLOR, style_schema
from sciplot_core.plot_ir.figure_document import figure_spec, is_figure
from sciplot_core.project_store.runtime import project_runtime

from sciplot_core.project_lifecycle.admission import admitted
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.head_observation import observe_plot_head
from sciplot_core.project_lifecycle.patch_execution import execute_patch
from sciplot_core.project_lifecycle.project_file_catalog import (
    project_file_read_session, saved_project_file_entries, saved_project_file_figure,
)
from sciplot_core.project_lifecycle.repository_router import ComposedProjectRepository

from .archive_pages import load_pages
from .archive_selection import require_current
from . import archive_render
from .archive import _apply_layout, _selections, stage_page
from .archive_assets import asset_issues
from .errors import AssemblyError
from .archive_pages import page_member
from .document import validate_and_resolve
from .schema import PAGE_ID, POSITIVE


PUBLICATION_STYLE_RULES = ("ordinary_xy", "rheology_frequency_sweep")


def _changes(document: dict[str, Any], request: dict[str, Any]) -> tuple[str | None, list[dict[str, Any]]]:
    matches = [entry["series_id"] for entry in document["scientific"]["mappings"].values()
               if entry.get("sample") == request["sample"]]
    if not matches:
        return None, []
    if len(matches) != 1:
        raise EngineError("publication_style_ambiguous", "The selected sample maps to multiple series.",
                          plot_id=document["plot_id"], series_ids=matches)
    layer_id = matches[0]
    spec = figure_spec(document)
    resolver = StyleResolver(spec)
    changes = []
    matched_marks = False
    for kind, targets, fields in (
        ("line", line_style_targets, {"color": "line_color", "width_pt": "line_width_pt"}),
        ("point", point_marker_targets, {"color": "marker_color", "marker": "marker",
                                        "marker_thin_factor": "marker_thin_factor"}),
    ):
        updates = {field: request["style"][key] for key, field in fields.items() if key in request["style"]}
        if not updates:
            continue
        match = targets(document, spec, rule_ids=PUBLICATION_STYLE_RULES).get(layer_id)
        if match is None:
            if set(updates) == {fields["color"]}:
                continue  # A color applies to existing lines/points, never inventing a mark.
            raise EngineError("publication_style_unsupported", "The selected sample lacks an editable native line or point mark.",
                              plot_id=document["plot_id"], series_id=layer_id, mark_type=kind)
        matched_marks = True
        view, layer, mark = match
        current = resolver.resolve(mark["id"], kind,
            [spec["theme"]["project"], spec["theme"]["figure"], view["style"], layer["style"]], mark["style"],
            index=view["layers"].index(layer))
        for field in ("line_color", "marker_color"):
            if field in updates:
                updates[field] = updates[field].lower()
        changed = {key: value for key, value in updates.items() if current[key] != value}
        if changed:
            changes.append({"op": "set", "target": [mark["id"]], "property": "style", "value": {**mark["style"], **changed}})
    if not matched_marks:
        raise EngineError("publication_style_unsupported", "The selected sample has no editable native line or point mark.",
                          plot_id=document["plot_id"], series_id=layer_id)
    if "font_size_pt" in request:
        # This is a figure-level default, not a rewrite of explicit axis/legend overrides.
        theme = deepcopy(spec["theme"])
        for kind in ("axis", "legend", "annotation", "text"):
            theme["figure"].setdefault(kind, {})["font_size_pt"] = request["font_size_pt"]
        if theme != spec["theme"]:
            changes.append({"op": "set", "target": [spec["id"]], "property": "theme", "value": theme})
    return layer_id, changes


def publication_style(path: Path, request: dict[str, Any]) -> dict[str, Any]:
    text = {"type": "string", "minLength": 1}
    point = style_schema("point")["properties"]
    style = closed({"color": COLOR, "width_pt": style_schema("line")["properties"]["line_width_pt"],
                    "marker": point["marker"], "marker_thin_factor": point["marker_thin_factor"]}, [])
    style["minProperties"] = 1
    pages_schema = {"type": "object", "propertyNames": PAGE_ID, "additionalProperties":
                    closed({"width_mm": POSITIVE, "height_mm": POSITIVE}, [])}
    validate_wire(request, closed({"plot_ids": {"type": "array", "items": text, "minItems": 1, "uniqueItems": True},
                                   "sample": text, "style": style, "plan_id": text,
                                   "pages": pages_schema, "font_size_pt": {"type": "integer", "minimum": 1}}, ["plot_ids", "sample", "style"]),
                  code="publication_style_invalid")
    with project_file_read_session(path) as session:
        entries = saved_project_file_entries(session)
        proof = canonical_json_sha256([session.project_id, session.opened_generation,
                                        {k: v for k, v in request.items() if k != "plan_id"}])
        if "plan_id" in request and request["plan_id"] != proof:
            raise EngineError("publication_style_stale", "The project or selected style changed. Preview it again.")
        pending = []
        choices = []
        for pid in request["plot_ids"]:
            owner, document = saved_project_file_figure(session, pid, exact_plot_id=True, entries=entries)
            rule = document["scientific"]["provenance"].get("managed", {}).get("rule_id")
            if not is_figure(document) or rule not in PUBLICATION_STYLE_RULES:
                raise EngineError("publication_style_family_unsupported",
                                  "Choose a Managed ordinary XY or native rheology frequency-sweep figure.",
                                  plot_id=pid, rule_id=rule, supported_rules=list(PUBLICATION_STYLE_RULES))
            series, changes = _changes(document, request)
            status = "change" if changes else "missing" if series is None else "unchanged"
            choices.append({"plot_id": pid, "revision": document["revision"], "rule_id": rule,
                            "status": status, **({"series_id": series} if series is not None else
                            {"available_samples": sorted({m["sample"] for m in document["scientific"]["mappings"].values()
                                                         if "sample" in m})})})
            if changes:
                pending.append((owner, document, changes))
        files = session.store.observe_members(generation=session.opened_generation, projection=False).selected["files"]
        selected_pages = request.get("pages", {})
        for page_id in selected_pages:
            if page_member(page_id) not in files:
                raise EngineError("publication_style_page_missing", "A selected saved page does not exist.", page_id=page_id)
        pages = load_pages(session, {key: page_member(key) for key in selected_pages})
        page_changes = {}
        page_summary = []
        changed_ids = {doc["plot_id"] for _, doc, _ in pending}
        for key, (name, layout, _) in pages.items():
            # Never silently switch a page from an older scientific revision.
            _, mismatches = _selections(session, layout["panels"], entries=entries)
            require_current(mismatches)
            size = {k: v for k, v in selected_pages[key].items() if layout["layout"][k] != v}
            rebind = [p["id"] for p in layout["panels"] if p["source"]["kind"] == "archive_figure"
                      and p["source"]["binding"]["plot_id"] in changed_ids]
            ops = ([{"op": "set_page", **size}] if size else []) + [{"op": "rebind_figure", "id": pid} for pid in rebind]
            if ops:
                _, draft = _apply_layout(session, layout, name, ops)
                validate_and_resolve(draft, archive=True)
                page_changes[key] = (name, layout, ops)
            page_summary.append({"page_id": key, "revision": layout["revision"], "rebind_panels": rebind,
                                 "size_changes": size})
        receipt = {"pages": page_summary, "figures": choices, "sample": request["sample"], "project_id": session.project_id, "generation": session.opened_generation}
        if "plan_id" not in request:
            return {**receipt, "status": "planned", "apply_request": {**request, "plan_id": proof}}
        if not pending and not page_changes:
            return {**receipt, "status": "unchanged"}
        with closing(PlotService()) as service, project_runtime(session.store), repository_scope(
                service.repository, capabilities=service.capabilities):
            assert isinstance(service.repository, ComposedProjectRepository)
            for owner, document, changes in pending:
                root = owner.attachment.root
                private = service.repository.select(owner.attachment)
                patch = {"plot_id": document["plot_id"], "base_revision": document["revision"],
                         "intent_class": "presentation", "idempotency_key": "paper-style:" + proof, "changes": changes}
                with private.storage_batch(root), admitted(root, "patch", patch):
                    result = execute_patch(root, patch, service.backend, defer_export=True)
                head = observe_plot_head(root, owner=owner)
                if (result.get("status") != "complete" or not head
                        or head["document"]["revision"] != document["revision"] + 1
                        or head["document"]["scientific_hash"] != document["scientific_hash"]):
                    raise EngineError("publication_style_not_saved", "The native style edit failed; no file was replaced.",
                                      plot_id=document["plot_id"], native_reason=(result.get("error") or {}).get("reason_code"),
                                      native_message=(result.get("error") or {}).get("message"))
                private.runtime_path(root / "export-cache.json").unlink(missing_ok=True)
        generation = session.store.observe_members(projection=False).head["generation"]
        if page_changes:
            with TemporaryDirectory(prefix="sciplot-style-qa-") as scratch:
                for key, (name, layout, ops) in page_changes.items():
                    _, draft = _apply_layout(session, layout, name, ops)
                    updated, solved = validate_and_resolve(draft, archive=True)
                    if updated["panels"]:
                        selected, mismatches = _selections(session, updated["panels"], entries=entries)
                        assets: dict[str, bytes] = {}
                        require_current(mismatches + asset_issues(session.store, updated["panels"], files, {},
                                                                   verified=assets, generation=generation))
                        try:
                            archive_render.render_archive_page(session, updated, solved, selected, str(Path(scratch) / (key + ".pdf")), assets=assets)
                        except AssemblyError as exc:
                            raise EngineError("publication_style_page_qa_failed", str(exc), action="correct_layout",
                                              page_id=key, native_reason=exc.code, issues=exc.issues) from exc
                    generation = stage_page(session, updated, files, {}, set(), page_id=key, name=name, generation=generation)
        session.save(expected_generation=generation)
        return {**receipt, "status": "saved", "generation": generation,
                "figures": [{**item, "revision": item["revision"] + (item["status"] == "change")} for item in choices],
                "pages": [{**item, "revision": item["revision"] + (item["page_id"] in page_changes)}
                          for item in page_summary]}
