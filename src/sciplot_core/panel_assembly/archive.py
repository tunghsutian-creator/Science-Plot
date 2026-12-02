"""One saved layout for native figures and immutable assets inside the same project file."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.project_commands import PreparedMutation, ProjectCommand, ProjectCommands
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
from .archive_pages import decode_page, encode_page, page_member, page_members
from .operations import apply_batch, update_grid


def _selections(session: ProjectFileSession, panels: list[dict[str, Any]], *,
                entries: list[dict[str, Any]] | None = None,
                selected: dict[str, tuple[AttachedProjectRepository, dict[str, Any]]] | None = None) -> tuple[
    dict[str, tuple[AttachedProjectRepository, dict[str, Any]]], list[dict[str, Any]],
]:
    if entries is None:
        entries = saved_project_file_entries(session)
    if selected is None:
        selected = {}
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
                               "plot_id": plot_id, "bound_revision": bound["revision"], "current_source": current,
                               "change": ("missing" if current is None else "scientific"
                                          if current["scientific_hash"] != bound["scientific_hash"] else "presentation"
                                          if current["presentation_hash"] != bound["presentation_hash"] else "revision")})
    return selected, mismatches


def _require_current(mismatches: list[dict[str, Any]]) -> None:
    if mismatches:
        raise AssemblyError("assembly_archive_source_stale",
                            "A panel no longer matches its saved source. Inspect the layout and bind the intended source.",
                            issues=mismatches)


def stage_page(session: ProjectFileSession, document: dict[str, Any], files: dict[str, Any],
               assets: dict[str, bytes], removed: set[str], *, page_id: str, name: str, generation: str) -> str:
    """Stage a validated layout in the private session, without publishing the archive."""
    writes: dict[str, bytes | None] = {page_member(page_id): encode_page(page_id, name, document), **assets}
    writes.update({name: None for name in removed if name in files})
    mutation = PreparedMutation.from_values(writes, {"layout_revision": document["revision"]})
    command = ProjectCommand.create(
        "semantic_record", f"archive-assembly:{page_id}:{document['revision']}:{mutation.prepared_digest}",
        project_id=session.project_id, expected_generation=generation,
        read_set={name: files.get(name, {}).get("sha256") for name in writes}, write_set=sorted(writes),
        request={"prepared_digest": mutation.prepared_digest, "layout_revision": document["revision"]},
    )
    result = ProjectCommands(session.store).publish_prepared(command, mutation)
    return str(result["generation"])


def _write_layout(session: ProjectFileSession, document: dict[str, Any], files: dict[str, Any],
                  assets: dict[str, bytes], removed: set[str], *, page_id: str, name: str) -> None:
    try:
        generation = stage_page(session, document, files, assets, removed, page_id=page_id, name=name,
                                generation=session.opened_generation)
        session.save(expected_generation=generation)
    except ProjectFileSaveUnconfirmed as exc:
        raise AssemblyError("assembly_archive_save_unconfirmed",
                            "The layout save could not be confirmed. Inspect the saved layout before trying again.") from exc
    except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
        raise AssemblyError("assembly_revision_conflict",
                            "The project file changed while saving. Inspect its saved layout before retrying.") from exc
    except (OSError, ValueError, KeyError) as exc:
        raise AssemblyError("assembly_archive_save_failed", "The layout could not be saved to this project file.") from exc


def _summary(session: ProjectFileSession, document: dict[str, Any], solved: dict[str, Any], *,
             status: str, mismatches: list[dict[str, Any]], page_id: str, name: str) -> dict[str, Any]:
    return {"kind": "sciplot_project_file_assembly", "version": 1, "status": status,
            "project_file": str(session.path), "project_id": session.project_id, "page_id": page_id, "name": name,
            "layout": document["layout"], "revision": document["revision"], "panels": document["panels"],
            "resolved_layout": solved, "source_validation": "stale" if mismatches else "current",
            "source_issues": mismatches}


def _export(session: ProjectFileSession, document: dict[str, Any], solved: dict[str, Any],
            selected: dict[str, tuple[AttachedProjectRepository, dict[str, Any]]], out: str, *,
            assets: dict[str, bytes], display_curves: dict[str, Any] | None = None) -> dict[str, Any]:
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
                display = None if display_curves is None else display_curves.setdefault(panel["id"], {})
                evidence = _reflow_managed_head(root, head, folder, width, height, pdf_only=True, display_curves=display)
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


_PANEL_DEFAULTS = {"row_span": 1, "column_span": 1, "label": None, "crop": None}


def _new_layout(grid: dict[str, Any], *, current: dict[str, Any] | None = None) -> dict[str, Any]:
    document = new_document(**{key: grid[key] for key in ("rows", "columns", "width_mm", "height_mm")})
    document["layout"].update({key: grid[key] for key in ("gap_x_mm", "gap_y_mm") if key in grid})
    update_grid(document["layout"], grid, previous=current)
    return document


def _apply_layout(session: ProjectFileSession, before: dict[str, Any] | None, name: str,
                  operations: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    create = operations[0] if operations[0]["op"] == "create_page" else None
    if before is None:
        if create is None:
            raise AssemblyError("assembly_archive_layout_not_found", "Use create_page first for a new page.")
        name = create["name"].strip()
        if not name:
            raise AssemblyError("assembly_request_invalid", "A page needs a visible name.")
        document = _new_layout({key: value for key, value in create.items() if key not in {"op", "name"}})
        operations = operations[1:]
    else:
        document = deepcopy(before)
        document["revision"] += 1

    entries = None
    bindings: dict[str, dict[str, Any]] = {}
    for operation in operations:
        op = operation["op"]
        if op == "create_page":
            raise AssemblyError("assembly_request_invalid", "Create a page only once, in the first operation.")
        if op not in {"add_figure", "rebind_figure", "add_asset"}:
            apply_batch(document, [operation])
            continue
        fields = {key: value for key, value in operation.items()
                  if key in {"id", "row", "column", "row_span", "column_span", "label"}}
        if op == "add_asset":
            source = operation["source"]
            if source["kind"] not in {"archive_asset_import", "archive_asset"}:
                raise AssemblyError("assembly_request_invalid", "Use add_figure for a native plot.")
        else:
            if op == "rebind_figure":
                original = next((panel["source"] for panel in document["panels"]
                                 if panel["id"] == operation["id"]), None)
                if original is None or original["kind"] != "archive_figure":
                    raise AssemblyError("assembly_panel_missing", "Rebind requires an existing scientific panel.")
                plot_id = original["binding"]["plot_id"]
            else:
                plot_id = operation["plot_id"]
            if plot_id not in bindings:
                if entries is None:
                    entries = saved_project_file_entries(session)
                _, current = saved_project_file_figure(session, plot_id, exact_plot_id=True, entries=entries)
                bindings[plot_id] = archive_figure_binding(session.project_id, current)
            binding = bindings[plot_id]
            if (operation.get("expected_plot_revision", binding["revision"]) != binding["revision"]
                    or operation.get("expected_figure_binding", binding) != binding):
                raise AssemblyError("assembly_archive_source_stale", "The selected plot changed. Inspect it before binding.")
            source = {"kind": "archive_figure", "binding": binding}
        if op == "rebind_figure":
            apply_batch(document, [{"op": "replace_panel", "id": operation["id"], "source": source}])
        else:
            apply_batch(document, [{"op": "add_panel", "panel": {**_PANEL_DEFAULTS, **fields, "source": source}}])
    return name, document


def _load_pages(session: ProjectFileSession, members: dict[str, str]) -> dict[
    str, tuple[str, dict[str, Any], dict[str, Any]],
]:
    if not members:
        return {}
    observed = session.store.observe_members(tuple(members.values()), generation=session.opened_generation,
                                             projection=False).members
    pages = {}
    for key, member in members.items():
        raw = observed[member].data
        if raw is None:
            raise AssemblyError("assembly_archive_layout_invalid", "A saved page is not a file.")
        pages[key] = decode_page(raw, key)
    return pages


def _page_listing(
    session: ProjectFileSession, pages: dict[str, tuple[str, dict[str, Any], dict[str, Any]]],
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    entries = saved_project_file_entries(session) if pages else None
    selected: dict[str, tuple[AttachedProjectRepository, dict[str, Any]]] = {}
    checked = {key: _selections(session, document["panels"], entries=entries, selected=selected)[1]
               for key, (_, document, _) in pages.items()}
    return ({"kind": "sciplot_project_file_assembly_pages", "version": 1, "status": "ready",
             "project_file": str(session.path), "project_id": session.project_id,
             "pages": [{"page_id": key, "name": name, "revision": document["revision"],
                        "panel_count": len(document["panels"])} for key, (name, document, _) in pages.items()],
             "source_issues": [{"page_id": key, **issue} for key, issues in checked.items() for issue in issues]},
            checked)


def _archive_page_inventory(session: ProjectFileSession, expected_project_id: str | None) -> tuple[
    dict[str, Any], dict[str, str],
]:
    if expected_project_id is not None and session.project_id != expected_project_id:
        raise AssemblyError("project_file_identity_conflict", "This path no longer contains the original project file.")
    files = session.store.observe_members(generation=session.opened_generation, projection=False).selected["files"]
    return files, page_members(files)


def read_archive_page_workspace(path: Path, *, expected_project_id: str, page_id: str | None,
                                known_generation: str | None = None) -> dict[str, Any]:
    """One verified snapshot for a page chooser and its exact selected layout."""
    with project_file_read_session(path) as session:
        files, members = _archive_page_inventory(session, expected_project_id)
        generation = session.opened_generation
        listing, checked = None, {}
        if known_generation == generation and page_id in members:
            pages = _load_pages(session, {page_id: members[page_id]})
        else:
            pages = _load_pages(session, members)
            listing, checked = _page_listing(session, pages)
            page_id = page_id if page_id in pages else next(iter(pages), None)
        summary = None
        if page_id is not None:
            name, document, solved = pages[page_id]
            mismatches = checked[page_id] if page_id in checked else _selections(session, document["panels"])[1]
            assets = asset_issues(session.store, document["panels"], files, {}, generation=generation)
            summary = _summary(session, document, solved, status="ready", mismatches=[*mismatches, *assets],
                               page_id=page_id, name=name)
        return {"generation": generation, "listing": listing, "selected": summary}


def compose_archive(request: dict[str, Any]) -> dict[str, Any]:
    action = request["action"]
    page_id = request.get("page_id", "default")
    with project_file_read_session(Path(request["project_file"])) as session:
        files, members = _archive_page_inventory(session, request.get("expected_project_id"))
        generation = session.opened_generation
        all_pages = action == "archive-list"
        pages = _load_pages(session, members if all_pages else
                            {page_id: members[page_id]} if page_id in members else {})
        if all_pages:
            return _page_listing(session, pages)[0]
        name, before, solved = pages.get(page_id, ("Default", None, None))
        revision = before["revision"] if before is not None else None
        if action in {"archive-save", "archive-apply"}:
            if revision != request["expected_revision"]:
                raise AssemblyError("assembly_revision_conflict", "The layout revision differs. Inspect the project file before saving.")
            if action == "archive-save":
                document = _new_layout(request["grid"], current=before["layout"] if before is not None else None)
                document["revision"] = 0 if revision is None else revision + 1
                document["panels"] = [{**_PANEL_DEFAULTS, **panel} for panel in request["panels"]]
            else:
                if page_id == "default" and before is None:
                    raise AssemblyError("assembly_request_invalid", "Use a distinct page ID or archive-save for the default page.")
                name, document = _apply_layout(session, before, name, request["operations"])
            assets, document["panels"] = prepare_assets(document["panels"], files=files)
            document, solved = validate_and_resolve(document, archive=True)
            _, mismatches = _selections(session, document["panels"])
            bad_assets = asset_issues(session.store, document["panels"], files, assets, generation=generation)
            _require_current(mismatches + bad_assets if action == "archive-save" else bad_assets)
            planned = request.get("plan_only", False)
            if not planned:
                removed = stored_asset_names(before["panels"]) - stored_asset_names(document["panels"]) if before else set()
                if removed:
                    # Collect an asset only when no other current page still references it.
                    others = _load_pages(session, {key: member for key, member in members.items() if key != page_id})
                    for _, other, _ in others.values():
                        removed.difference_update(stored_asset_names(other["panels"]))
                _write_layout(session, document, files, assets, removed, page_id=page_id, name=name)
            return _summary(session, document, solved, status="planned" if planned else "saved",
                            mismatches=mismatches, page_id=page_id, name=name)
        if before is None or solved is None:
            raise AssemblyError("assembly_archive_layout_not_found", "This project file has no such saved layout.")
        exporting = action in {"archive-export-pdf", "archive-export-source-data"}
        if exporting:
            if revision != request["expected_revision"]:
                raise AssemblyError("assembly_revision_conflict", "The layout revision differs. Inspect the project file before exporting.")
            if not before["panels"]:
                raise AssemblyError("assembly_empty", "Add at least one panel before exporting.")
        selected, mismatches = _selections(session, before["panels"])
        verified: dict[str, bytes] = {}
        mismatches.extend(asset_issues(session.store, before["panels"], files, {}, generation=generation,
                                      verified=verified if exporting else None))
        if action == "archive-inspect":
            return _summary(session, before, solved, status="ready", mismatches=mismatches, page_id=page_id, name=name)
        _require_current(mismatches)

        def render(out: str, display_curves: dict[str, Any] | None = None) -> dict[str, Any]:
            return _export(session, before, solved, selected, out, assets=verified, display_curves=display_curves)

        if action == "archive-export-source-data":
            from .archive_source_data import publish_page

            result = publish_page(session, before, page_id, selected, request["out"], render, formats=request.get("formats"))
        else:
            result = render(request["out"])
        return {**result, "page_id": page_id, "name": name}
