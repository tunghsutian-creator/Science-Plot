"""One deterministic compact intent port shared by CLI and MCP."""

from copy import deepcopy
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .schema import archive_requests


def _intent_operations_schema() -> dict[str, Any]:
    from .model import operation_capabilities

    schema: dict[str, Any] = deepcopy(operation_capabilities()["operations"])
    schema["maxItems"] = 128
    for branch in schema["items"]["oneOf"]:
        action = branch["properties"]["op"]["const"]
        if action == "add_panel":
            panel = branch["properties"]["panel"]
            panel["required"] = [key for key in panel["required"] if key not in {"row_span", "column_span", "label", "crop"}]
            source = panel["properties"]["source"]
        elif action == "replace_panel":
            source = branch["properties"]["source"]
        else:
            continue
        for reference in source["oneOf"]:
            reference["required"] = [key for key in reference["required"] if key != "binding"]
    return schema


def composition_request_schema() -> dict[str, Any]:
    path = {"type": "string", "minLength": 1, "maxLength": 4096}
    positive = {"type": "number", "exclusiveMinimum": 0}
    definitions: dict[str, tuple[dict[str, Any], list[str]]] = {
        "new": ({"rows": {"type": "integer", "minimum": 1}, "columns": {"type": "integer", "minimum": 1},
                 "width_mm": positive, "height_mm": positive}, []),
        "inspect": ({"check_sources": {"type": "boolean"}}, []),
        "apply": ({"expected_revision": {"type": "integer", "minimum": 0},
                   "operations": _intent_operations_schema()}, ["expected_revision", "operations"]),
        "export-pdf": ({"out": path}, ["out"]),
        "export": ({"out": path, "dpi": {"type": "integer", "minimum": 72, "maximum": 1200}}, ["out"]),
    }
    directory = [{"type": "object", "additionalProperties": False,
                       "properties": {"action": {"const": action}, "layout": path, **properties},
                       "required": ["action", "layout", *required]}
                      for action, (properties, required) in definitions.items()]
    return {"oneOf": directory + archive_requests(path)}


def composition_capabilities() -> dict[str, Any]:
    return {"kind": "sciplot_composition_capabilities", "version": 1, "status": "ready",
            "request_schema": composition_request_schema(),
            "execution": "local deterministic layout operations; no model invocation",
            "authority": {"legacy": "exact saved VSZ", "managed": "semantic document, sources and transforms",
                          "assembly": "panel placement, image crop and frozen source references only"},
            "source_references": [
                {"kind": "project", "project": "/project", "figure_id": "selected"},
                {"kind": "managed", "project": "/project/.sciplot_documents/selected", "plot_id": "selected"},
                {"kind": "image", "path": "/original/image.tiff"}],
            "source_binding": "add/replace captures current authority locally; export rejects drift",
            "project_file_assembly": {
                "list": "archive-list lists in-file pages and native bindings affected by edits.",
                "inspect": "archive-inspect reads one page (default unless page_id is selected) and reports stale panels.",
                "preview": "archive-preview renders one exact saved page for read-only viewing. Exact saved bindings are opt-in. There is no save, approval or publication destination.",
                "apply": "archive-apply creates or edits a named page by operations at expected_revision. Rebinding a specific panel requires the current plot revision.",
                "save": "archive-save plans or saves a full layout. Bind native panels to the exact plot summary. Import a whole PDF or image with its exact SHA256; re-use its saved asset binding when moving panels. "
                        "Pass expected_revision=null to create, or the inspected layout revision to replace.",
                "review": "archive-review uses an exact saved project generation and a closed archive-apply or archive-save draft. It renders a native preview without changing the archive. archive-confirm mode=apply explicitly saves the reviewed page; optional out publishes the same bytes. Lookup is read-only. Cancel discards temporary proof; publish retries a separately requested output after saving.",
                "export": "archive-export-pdf renders the selected saved page to PDF. archive-export-source-data publishes selected page files to a new folder: PDF and Source Data.csv by default, or explicit formats pdf,tiff_300,source_data. source_data requires pdf. TIFF is rasterized from the same complete audited PDF. To publish the figures as bound in the saved page, explicitly use source_policy=exact_saved_bindings with page_id, expected_revision, expected_project_id and expected_generation. Current mode still refuses stale panels.",
            },
            "scientific_resizing": "supported native reflow at target millimetres; never scaled PDF text"}


def _summary(document: dict[str, Any], path: Path, *, sources_checked: bool = False) -> dict[str, Any]:
    from .model import resolve_document

    return {"kind": "sciplot_panel_assembly", "version": 1, "status": "ready",
            "layout_path": str(path), "revision": document["revision"], "layout": document["layout"],
            "panels": [{key: panel[key] for key in ("id", "row", "column", "row_span", "column_span", "label", "crop")}
                       | {"source_kind": panel["source"]["kind"]} for panel in document["panels"]],
            "resolved_layout": resolve_document(document),
            "source_validation": "current" if sources_checked else "deferred_until_export",
            "next_step": "Read compose capabilities --json, then use compose apply LAYOUT with the returned expected_revision; inspect or export the saved layout."}


def _bind_operations(operations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    bound = deepcopy(operations)
    for operation in bound:
        if operation.get("op") not in {"add_panel", "replace_panel"}:
            continue
        holder = operation.get("panel") if operation["op"] == "add_panel" else operation
        if not isinstance(holder, dict) or not isinstance(holder.get("source"), dict):
            continue  # The model's complete batch validation owns the error.
        from .sources import assert_source_current, capture_source

        source = holder["source"]
        if "binding" in source:
            assert_source_current(source)
        else:
            holder["source"] = capture_source(source)
        if operation["op"] == "add_panel":
            for key, value in {"row_span": 1, "column_span": 1, "label": None, "crop": None}.items():
                holder.setdefault(key, value)
    return bound


def compose(request: dict[str, Any]) -> dict[str, Any]:
    from .errors import AssemblyError
    from .model import apply_operations, load_document, new_document, save_document

    try:
        json.dumps(request, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise AssemblyError("assembly_request_invalid", "Layout requests must contain finite JSON values.") from exc
    if not Draft202012Validator(composition_request_schema()).is_valid(request):
        raise AssemblyError("assembly_request_invalid", "Use one closed compose action and its advertised fields.")
    action = request["action"]
    if action in {"archive-review", "archive-confirm"}:
        from .archive_review import review_archive_page, confirm_archive_page

        return review_archive_page(request) if action == "archive-review" else confirm_archive_page(request)
    if action == "archive-preview":
        from .archive_preview import preview_archive_page

        return preview_archive_page(request)
    if action.startswith("archive-"):
        from .archive import compose_archive

        return compose_archive(request)
    path = Path(request["layout"]).expanduser().absolute()
    if action == "new":
        document = new_document(**{key: request[key] for key in ("rows", "columns", "width_mm", "height_mm") if key in request})
        save_document(document, path)
        return _summary(document, path)
    document = load_document(path)
    if action == "apply":
        if request["expected_revision"] != document["revision"]:
            raise AssemblyError("assembly_revision_conflict", "The layout changed. Inspect its current revision before applying.")
        updated = apply_operations(document, _bind_operations(request["operations"]))
        save_document(updated, path, expected_revision=document["revision"])
        return _summary(updated, path)
    if action == "export":
        from .export import export_document

        return export_document(document, Path(request["out"]).expanduser().absolute(), dpi=request.get("dpi", 300))
    if action == "export-pdf":
        from .export import export_pdf

        return export_pdf(document, request["out"])
    checked = request.get("check_sources", False)
    if checked:
        from .sources import assert_source_current

        for panel in document["panels"]:
            assert_source_current(panel["source"])
    result = _summary(document, path, sources_checked=checked)
    if checked:
        from sciplot_core.task_semantic_owner import inspect_managed_publication

        # Reflow has its own QA; prior source exports are only information.
        for panel, row in zip(document["panels"], result["panels"], strict=True):
            source = panel["source"]
            if source["kind"] != "managed":
                continue
            revision = source["binding"]["revision"]
            try:
                evidence = inspect_managed_publication(Path(source["project"]), plot_id=source["plot_id"],
                                                       revision=revision)["export_current"]
            except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                if getattr(exc, "reason_code", None) == "managed_publication_selection_changed":
                    raise AssemblyError("assembly_source_stale", str(exc)) from exc
                evidence = {"current": False, "validation": "unknown"}
            row["source_publication"] = {"plot_id": source["plot_id"], "revision": revision, **evidence}
    return result
