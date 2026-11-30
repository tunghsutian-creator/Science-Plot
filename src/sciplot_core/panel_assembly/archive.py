"""One saved layout for native figures and immutable assets inside the same project file."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.project_commands import PreparedMutation, ProjectCommand, ProjectCommands
from sciplot_core.project_lifecycle.attachment_index import encode
from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from sciplot_core.project_lifecycle.project_file_summary import (
    project_file_read_session,
    saved_project_file_entries,
    saved_project_file_figure,
)
from sciplot_core.project_store.errors import ProjectConflict

from .archive_assets import asset_issues, prepare_assets, stored_asset_names
from .document import archive_figure_binding, new_document, validate_and_resolve
from .errors import AssemblyError
from .schema import ARCHIVE_LAYOUT_MEMBER as _LAYOUT


def _selections(session: ProjectFileSession, panels: list[dict[str, Any]]) -> tuple[
    dict[str, tuple[AttachedProjectRepository, dict[str, Any]]], list[dict[str, Any]],
]:
    entries = saved_project_file_entries(session)
    selected: dict[str, tuple[AttachedProjectRepository, dict[str, Any]]] = {}
    mismatches = []
    for panel in panels:
        if panel["source"]["kind"] != "archive_figure":
            continue
        bound = panel["source"]["binding"]
        plot_id = bound["plot_id"]
        current = None
        if bound["project_id"] == session.project_id:
            try:
                if plot_id not in selected:
                    selected[plot_id] = saved_project_file_figure(session, plot_id, exact_plot_id=True, entries=entries)
                _, document = selected[plot_id]
            except EngineError as exc:
                if exc.reason_code != "project_file_figure_not_found":
                    raise
            else:
                current = archive_figure_binding(session.project_id, document)
        if current != bound:
            mismatches.append({"code": "assembly_archive_source_stale", "panel_id": panel["id"],
                               "plot_id": plot_id, "bound_revision": bound["revision"], "current_source": current})
    return selected, mismatches


def _require_current(mismatches: list[dict[str, Any]]) -> None:
    if mismatches:
        raise AssemblyError("assembly_archive_source_stale",
                            "A panel no longer matches its saved source. Inspect the layout and bind the intended source.",
                            issues=mismatches)


def _write_layout(session: ProjectFileSession, document: dict[str, Any], files: dict[str, Any],
                  assets: dict[str, bytes], removed: set[str]) -> None:
    try:
        writes: dict[str, bytes | None] = {_LAYOUT: encode(document), **assets}
        writes.update({name: None for name in removed if name in files})
        mutation = PreparedMutation.from_values(writes, {"layout_revision": document["revision"]})
        command = ProjectCommand.create(
            "semantic_record", f"archive-assembly:{document['revision']}:{mutation.prepared_digest}",
            project_id=session.project_id, expected_generation=session.opened_generation,
            read_set={name: files.get(name, {}).get("sha256") for name in writes}, write_set=sorted(writes),
            request={"prepared_digest": mutation.prepared_digest, "layout_revision": document["revision"]},
        )
        result = ProjectCommands(session.store).publish_prepared(command, mutation)
        session.save(expected_generation=result["generation"])
    except ProjectFileSaveUnconfirmed as exc:
        raise AssemblyError("assembly_archive_save_unconfirmed",
                            "The layout save could not be confirmed. Inspect the saved layout before trying again.") from exc
    except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
        raise AssemblyError("assembly_revision_conflict",
                            "The project file changed while saving. Inspect its saved layout before retrying.") from exc
    except (OSError, ValueError, KeyError) as exc:
        raise AssemblyError("assembly_archive_save_failed", "The layout could not be saved to this project file.") from exc


def _summary(session: ProjectFileSession, document: dict[str, Any], solved: dict[str, Any], *,
             status: str, mismatches: list[dict[str, Any]]) -> dict[str, Any]:
    return {"kind": "sciplot_project_file_assembly", "version": 1, "status": status,
            "project_file": str(session.path), "project_id": session.project_id,
            "layout": document["layout"], "revision": document["revision"], "panels": document["panels"],
            "resolved_layout": solved, "source_validation": "stale" if mismatches else "current",
            "source_issues": mismatches}


def _export(session: ProjectFileSession, document: dict[str, Any], solved: dict[str, Any],
            selected: dict[str, tuple[AttachedProjectRepository, dict[str, Any]]], out: str, *,
            assets: dict[str, bytes]) -> dict[str, Any]:
    from sciplot_core.native_process import PersistentWorker
    from sciplot_core.plot_engine.managed_state import require_inputs
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.context import repository_scope
    from sciplot_core.project_store.runtime import project_runtime

    from .archive_assets import asset_member_name
    from .export import _export_pdf, _native_mm, _place_image_bytes, _place_scientific
    from .native import _reflow_managed_head

    def place(page: Any, panel: dict[str, Any], stage: Path) -> dict[str, Any]:
        token = panel["source"]["binding"]
        if panel["source"]["kind"] == "archive_asset":
            data = assets[asset_member_name(token["sha256"])]
            evidence = _place_image_bytes(page, panel, data, media_type=token["media_type"],
                                          source_sha256=token["sha256"])
            return {**evidence, "authority": "same_project_saved_asset", "source": token}
        owner, sealed = selected[token["plot_id"]]
        root = owner.attachment.root
        # Panels only create disposable renderer files; the source authority is
        # the selected semantic revision in the verified project session.
        # The existing grid model gives every occupied position a unique cell.
        folder = stage / f"native-{panel['row']}-{panel['column']}"
        folder.mkdir()
        width, height = _native_mm(*panel["content_mm"][2:])
        try:
            with project_runtime(session.store), repository_scope(owner, capabilities=COMPATIBILITY_CAPABILITIES), owner.query_scope(root):
                head = owner.load_head(root)
                require_inputs(head["document"])
                evidence = _reflow_managed_head(root, head, folder, width, height, pdf_only=True)
            if evidence["publication_qa"]["status"] != "passed" or evidence["scientific_hash"] != sealed["scientific_hash"]:
                raise AssemblyError("assembly_native_qa_failed", "Native panel reflow did not preserve the required scientific evidence.")
            physical = _place_scientific(page, folder / "panel.pdf", panel["content_mm"], panel["cell_mm"])
        except Exception as exc:
            # Native diagnostics refer to disposable renderer and Store paths;
            # return the stable reason and readable panel identity instead.
            code = exc.code if isinstance(exc, AssemblyError) else "assembly_native_export_failed"
            raise AssemblyError(code, f"Panel {panel['label'] or panel['id']} failed native export. "
                                "Check the saved figure and its allotted physical size.",
                                issues=[{"code": code, "panel_id": panel["id"], "plot_id": token["plot_id"]}]) from exc
        return {"status": "passed", "authority": "same_project_saved_figure", "source": token,
                "physical_size": physical, "publication_qa": "passed", "scientific_data_preserved": True}

    def verify() -> None:
        if not session.matches_path(session.path):
            raise AssemblyError("assembly_archive_changed", "The project file changed during export. Inspect the saved layout and export again.")

    worker = PersistentWorker()
    try:
        with worker.activate():
            result = _export_pdf(document, solved, out, place=place, verify=verify)
    finally:
        worker.close()
    return {**result, "revision": document["revision"], "project_file": str(session.path), "project_id": session.project_id}


def compose_archive(request: dict[str, Any]) -> dict[str, Any]:
    action = request["action"]
    with project_file_read_session(Path(request["project_file"])) as session:
        observed = session.store.observe_members((_LAYOUT,), projection=False)
        member = observed.members[_LAYOUT]
        files = observed.selected["files"]
        if member.kind == "missing":
            before = None
            before_solved = None
        else:
            try:
                if member.data is None:
                    raise ValueError("The layout member is not a file.")
                before, before_solved = validate_and_resolve(json.loads(member.data), archive=True)
            except (ValueError, TypeError) as exc:
                raise AssemblyError("assembly_archive_layout_invalid", "This project’s saved layout is not valid.") from exc
        revision = before["revision"] if before is not None else None
        if action == "archive-save":
            if revision != request["expected_revision"]:
                raise AssemblyError("assembly_revision_conflict", "The layout revision differs. Inspect the project file before saving.")
            grid = request["grid"]
            document = new_document(**{key: grid[key] for key in ("rows", "columns", "width_mm", "height_mm")})
            document["layout"].update(grid)
            document["revision"] = 0 if revision is None else revision + 1
            document["panels"] = [{"row_span": 1, "column_span": 1, "label": None, "crop": None, **panel}
                                  for panel in request["panels"]]
            assets, document["panels"] = prepare_assets(document["panels"], files=files)
            document, solved = validate_and_resolve(document, archive=True)
            _, mismatches = _selections(session, document["panels"])
            _require_current(mismatches + asset_issues(session.store, document["panels"], files, assets))
            planned = request.get("plan_only", False)
            if not planned:
                prior_assets = stored_asset_names(before["panels"]) if before else set()
                _write_layout(session, document, files, assets, prior_assets - stored_asset_names(document["panels"]))
            return _summary(session, document, solved, status="planned" if planned else "saved", mismatches=[])
        if before is None or before_solved is None:
            raise AssemblyError("assembly_archive_layout_not_found", "This project file has no saved layout. Use archive-save to create it.")
        if action == "archive-export-pdf":
            if revision != request["expected_revision"]:
                raise AssemblyError("assembly_revision_conflict", "The layout revision differs. Inspect the project file before exporting.")
            if not before["panels"]:
                raise AssemblyError("assembly_empty", "Add at least one panel before exporting.")
        selected, mismatches = _selections(session, before["panels"])
        verified: dict[str, bytes] = {}
        mismatches.extend(asset_issues(session.store, before["panels"], files, {},
                                      verified=verified if action == "archive-export-pdf" else None))
        if action == "archive-inspect":
            return _summary(session, before, before_solved, status="ready", mismatches=mismatches)
        _require_current(mismatches)
        return _export(session, before, before_solved, selected, request["out"], assets=verified)
