"""One saved layout for native figures and immutable assets inside the same project file."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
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
from sciplot_core.project_store.errors import ProjectConflict, ProjectStoreError

from .archive_assets import asset_issues, prepare_assets, stored_asset_names
from .archive_render import render_archive_page as _export
from .archive_selection import CURRENT, EXACT_SAVED, PageFigureReader, SelectedPage, SelectedPanel, stale_figure_issue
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
            mismatches.append(stale_figure_issue(panel["id"], bound, current))
    return selected, mismatches


def _require_current(mismatches: list[dict[str, Any]]) -> None:
    if mismatches:
        from sciplot_core.project_lifecycle.project_file_comparison_dependencies import MESSAGE, PENDING

        if any(issue["code"] == PENDING for issue in mismatches):
            raise AssemblyError(PENDING, MESSAGE, issues=mismatches)
        raise AssemblyError("assembly_archive_source_stale",
                            "A panel no longer matches its saved source. Review its exact current binding or select the retained historical page explicitly.",
                            issues=mismatches)


def stage_page(session: ProjectFileSession, document: dict[str, Any], files: dict[str, Any],
               assets: dict[str, bytes], removed: set[str], *, page_id: str, name: str, generation: str,
               approval: dict[str, Any] | None = None) -> str:
    """Stage a validated layout in the private session, without publishing the archive."""
    writes: dict[str, bytes | None] = {page_member(page_id): encode_page(page_id, name, document), **assets}
    writes.update({name: None for name in removed if name in files})
    result = {"layout_revision": document["revision"], **({"review": approval} if approval is not None else {})}
    mutation = PreparedMutation.from_values(writes, result)
    read_set = {name: files.get(name, {}).get("sha256") for name in writes}
    if approval and (fork := approval.get("forked_from")) is not None:
        read_set[page_member(fork["page_id"])] = fork["page_sha256"]
        read_set.update({member: files[member]["sha256"] for member in stored_asset_names(document["panels"])})
    key = (review_key(approval["review_id"]) if approval is not None else
           f"archive-assembly:{page_id}:{document['revision']}:{mutation.prepared_digest}")
    command = ProjectCommand.create(
        "semantic_record", key,
        project_id=session.project_id, expected_generation=generation,
        read_set=read_set, write_set=sorted(writes),
        request={"prepared_digest": mutation.prepared_digest, "layout_revision": document["revision"]},
    )
    result = ProjectCommands(session.store).publish_prepared(command, mutation)
    return str(result["generation"])


def review_key(review_id: str) -> str:
    return f"archive-assembly-review:{review_id}"


def _write_layout(session: ProjectFileSession, document: dict[str, Any], files: dict[str, Any],
                  assets: dict[str, bytes], removed: set[str], *, page_id: str, name: str,
                  approval: dict[str, Any] | None = None) -> str:
    try:
        generation = stage_page(session, document, files, assets, removed, page_id=page_id, name=name,
                                generation=session.opened_generation, approval=approval)
        session.save(expected_generation=generation)
        return generation
    except ProjectFileSaveUnconfirmed as exc:
        raise AssemblyError("assembly_archive_save_unconfirmed",
                            "The layout save could not be confirmed. Inspect the saved layout before trying again.") from exc
    except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
        raise AssemblyError("assembly_revision_conflict",
                            "The project file changed while saving. Inspect its saved layout before retrying.") from exc
    except (OSError, ValueError, KeyError) as exc:
        raise AssemblyError("assembly_archive_save_failed", "The layout could not be saved to this project file.") from exc


def _page_source_issues(issues: list[dict[str, Any]], name: str,
                        page_token: dict[str, Any]) -> list[dict[str, Any]]:
    """Describe one exact existing page without choosing a new binding for it."""
    return [{**issue,"page_id":page_token["page_id"],"page_name":name,
             "expected_page":page_token} for issue in issues]


def _summary(session: ProjectFileSession, document: dict[str, Any], solved: dict[str, Any], *,
             status: str, mismatches: list[dict[str, Any]], page_id: str, name: str) -> dict[str, Any]:
    return {"kind": "sciplot_project_file_assembly", "version": 1, "status": status,
            "project_file": str(session.path), "project_id": session.project_id, "page_id": page_id, "name": name,
            "layout": document["layout"], "revision": document["revision"], "panels": document["panels"],
            "resolved_layout": solved, "source_validation": "stale" if mismatches else "current",
            "source_issues": mismatches}


_PANEL_DEFAULTS = {"row_span": 1, "column_span": 1, "label": None, "crop": None}


def _new_layout(grid: dict[str, Any], *, current: dict[str, Any] | None = None) -> dict[str, Any]:
    document = new_document(**{key: grid[key] for key in ("rows", "columns", "width_mm", "height_mm")})
    document["layout"].update({key: grid[key] for key in ("gap_x_mm", "gap_y_mm") if key in grid})
    update_grid(document["layout"], grid, previous=current)
    return document


def _apply_layout(session: ProjectFileSession, before: dict[str, Any] | None, name: str,
                  operations: list[dict[str, Any]], entries: list[dict[str, Any]],
                  selected: dict[str, tuple[AttachedProjectRepository, dict[str, Any]]]) -> tuple[str, dict[str, Any]]:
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
            if plot_id not in selected:
                selected[plot_id] = saved_project_file_figure(session, plot_id, exact_plot_id=True, entries=entries)
            binding = archive_figure_binding(session.project_id, selected[plot_id][1])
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
    session: ProjectFileSession, pages: dict[str, tuple[str, dict[str, Any], dict[str, Any]]], files: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]]]:
    reader = PageFigureReader(session)
    checked = {key: reader.figures(document["panels"])[1]
               for key, (_, document, _) in pages.items()}
    rows = []
    for key,(name,document,_) in pages.items():
        token = _page_token(session,key,document,files[page_member(key)]["sha256"])
        checked[key] = _page_source_issues(checked[key],name,token)
        rows.append({"page_id":key,"name":name,"revision":document["revision"],
                     "panel_count":len(document["panels"]),"page_token":token,
                     "figure_pins":"stale" if checked[key] else "current"})
    return ({"kind": "sciplot_project_file_assembly_pages", "version": 1, "status": "ready",
             "project_file": str(session.path), "project_id": session.project_id, "generation": session.opened_generation,
             "pages":rows,"source_issues":[issue for issues in checked.values() for issue in issues]},checked)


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
    with project_file_read_session(path, logical=True) as session, session.store._validation_window():
        files, members = _archive_page_inventory(session, expected_project_id)
        generation = session.opened_generation
        listing, checked = None, {}
        if known_generation == generation and page_id in members:
            pages = _load_pages(session, {page_id: members[page_id]})
        else:
            pages = _load_pages(session, members)
            listing, checked = _page_listing(session, pages, files)
            page_id = page_id if page_id in pages else next(iter(pages), None)
        summary = None
        if page_id is not None:
            name, document, solved = pages[page_id]
            mismatches = checked[page_id] if page_id in checked else PageFigureReader(session).figures(document["panels"])[1]
            assets = asset_issues(session.store, document["panels"], files, {}, generation=generation)
            token = _page_token(session,page_id,document,files[page_member(page_id)]["sha256"])
            summary = _summary(session, document, solved, status="ready",
                               mismatches=_page_source_issues([*mismatches,*assets],name,token),
                               page_id=page_id, name=name)
            summary["page_token"] = token
        return {"generation": generation, "listing": listing, "selected": summary}


def _page_token(session: ProjectFileSession, page_id: str, document: dict[str, Any], member_sha256: str) -> dict[str, Any]:
    return {"project_id": session.project_id, "generation": session.opened_generation,
            "page_id": page_id, "revision": document["revision"], "member_sha256": member_sha256}


def _select_saved_layout(session: ProjectFileSession, page_id: str, *, generation: str, revision: int,
                         member_sha256: str | None, source_policy: str, reader: PageFigureReader,
                         panel_id: str | None = None) -> SelectedPage:
    member = page_member(page_id)
    try:
        observation = session.store.observe_members((member,), generation=generation, projection=False)
    except ProjectStoreError as exc:
        raise AssemblyError("assembly_revision_conflict", "The saved page generation is not available.") from exc
    files = observation.selected["files"]
    if member not in files:
        raise AssemblyError("assembly_archive_layout_not_found", "This generation has no such saved layout.")
    raw = observation.members[member].data
    if raw is None:
        raise AssemblyError("assembly_revision_conflict", "The saved page bytes differ from the selected layout.")
    name, document, solved = decode_page(raw,page_id)
    token = {**_page_token(session,page_id,document,files[member]["sha256"]),"generation":generation}
    if (member_sha256 is not None and token["member_sha256"]!=member_sha256) or document["revision"]!=revision:
        issues = ([] if source_policy==EXACT_SAVED else _page_source_issues(
            [{"code":"assembly_revision_conflict","bound_revision":revision}],name,token))
        raise AssemblyError("assembly_revision_conflict", "The selected layout changed. Review the intended saved page again.",issues=issues)
    if not document["panels"]:
        raise AssemblyError("assembly_empty", "Add at least one panel before using this saved page.")
    panels = document["panels"]
    if panel_id is not None:
        panels = [panel for panel in panels if panel["id"] == panel_id]
        if not panels:
            raise AssemblyError("assembly_panel_not_found", "Choose an exact panel ID in this saved page.",
                                issues=_page_source_issues([{"code":"assembly_panel_not_found","panel_id":panel_id}],name,token))
    # Keep the actual whole page solution (including original auto labels),
    # while admitting exactly the requested occurrence's source when scoped.
    selected, mismatches = reader.figures(panels, source_policy)
    assets: dict[str, bytes] = {}
    mismatches.extend(asset_issues(session.store, panels, files, {}, generation=generation, verified=assets))
    _require_current(_page_source_issues(mismatches,name,token))
    return SelectedPage(page_id, name, document, solved, selected, assets, source_policy)


def _hold_saved_layout(session: ProjectFileSession, expected_page: dict[str, Any], *, policy: str,
                       reader: PageFigureReader | None, panel_id: str | None = None) -> SelectedPage:
    if session.project_id != expected_page["project_id"]:
        raise AssemblyError("project_file_identity_conflict", "This path no longer contains the original project file.")
    if policy not in {CURRENT, "exact"}:
        raise AssemblyError("assembly_request_invalid", "Choose current or exact saved layout.")
    if reader is None:
        reader = PageFigureReader(session)
    with session.store._validation_window():
        return _select_saved_layout(session, expected_page["page_id"],
            generation=session.opened_generation if policy == CURRENT else expected_page["generation"],
            revision=expected_page["revision"], member_sha256=expected_page["member_sha256"],
            source_policy=CURRENT if policy == CURRENT else EXACT_SAVED, reader=reader, panel_id=panel_id)


def hold_selected_page(session: ProjectFileSession, expected_page: dict[str, Any], *, policy: str,
                       reader: PageFigureReader | None = None) -> SelectedPage:
    """Select a named immutable layout without making a past revision writable."""
    return _hold_saved_layout(session, expected_page, policy=policy, reader=reader)


def hold_selected_panel(session: ProjectFileSession, expected_page: dict[str, Any], *, panel_id: str,
                        policy: str, reader: PageFigureReader | None = None) -> SelectedPanel:
    """Select an exact named page occurrence, without admitting any neighboring source."""
    if not isinstance(panel_id, str) or not panel_id:
        raise AssemblyError("assembly_request_invalid", "Choose one exact panel ID in the selected saved page.")
    page = _hold_saved_layout(session, expected_page, panel_id=panel_id, policy=policy, reader=reader)
    generation = session.opened_generation if policy == CURRENT else expected_page["generation"]
    token = {**_page_token(session, page.page_id, page.document, expected_page["member_sha256"]), "generation": generation}
    panel, = (item for item in page.document["panels"] if item["id"] == panel_id)
    solved_panel, = (item for item in page.solved["panels"] if item["id"] == panel_id)
    return SelectedPanel(page, panel, solved_panel, token)


@contextmanager
def read_selected_page(request: dict[str, Any]) -> Iterator[tuple[ProjectFileSession, SelectedPage]]:
    """Hold only the exact saved page, its selected assets and figure revisions."""
    policy = request.get("source_policy", CURRENT)
    page_id = request.get("page_id", "default")
    if policy not in {CURRENT, EXACT_SAVED} or (policy == EXACT_SAVED and not
            {"page_id", "expected_project_id", "expected_generation", "expected_revision"} <= request.keys()):
        raise AssemblyError("assembly_request_invalid", "Exact saved bindings need a named page and exact observed project, generation and page revision.")
    with project_file_read_session(Path(request["project_file"]), logical=True) as session:
        with session.store._validation_window():
            generation = session.opened_generation
            if request.get("expected_project_id", session.project_id) != session.project_id:
                raise AssemblyError("project_file_identity_conflict", "This path no longer contains the original project file.")
            if request.get("expected_generation", generation) != generation:
                raise AssemblyError("assembly_revision_conflict", "The project generation differs. Inspect the selected page again.")
            page = _select_saved_layout(session, page_id, generation=generation, revision=request["expected_revision"],
                                        member_sha256=None, source_policy=policy, reader=PageFigureReader(session))
        if not session.matches_path(session.path, exact=True):
            raise AssemblyError("assembly_archive_changed", "The project file changed. Inspect the selected page again.")
        yield session, page


@dataclass
class PreparedPage:
    name: str
    document: dict[str, Any]
    solved: dict[str, Any]
    selected: dict[str, tuple[AttachedProjectRepository, dict[str, Any]]]
    new_assets: dict[str, bytes]
    verified_assets: dict[str, bytes]
    removed: set[str]
    mismatches: list[dict[str, Any]]
    forked_from: dict[str, Any] | None = None


def _fork_saved_page(session: ProjectFileSession, page_id: str, operation: dict[str, Any],
                     files: dict[str, Any], members: dict[str, str]) -> tuple[str, dict[str, Any], dict[str, Any]]:
    source = operation["source_page_id"]
    if source not in members:
        raise AssemblyError("assembly_archive_layout_not_found", "Choose an existing saved page to duplicate.")
    if page_id == "default" or source == page_id or page_id in members:
        raise AssemblyError("assembly_revision_conflict", "Choose a distinct, unused named page ID for the duplicate.")
    name = operation["name"].strip()
    if not name:
        raise AssemblyError("assembly_request_invalid", "A duplicate page needs a visible name.")
    _, saved, _ = _load_pages(session, {source: members[source]})[source]
    revision = saved["revision"]
    if revision != operation["source_revision"]:
        raise AssemblyError("assembly_revision_conflict", "The original page changed. Reselect its exact saved revision.")
    if not saved["panels"]:
        raise AssemblyError("assembly_empty", "Only a nonempty saved page can be duplicated.")
    return name, {**saved, "revision": 0}, {"page_id": source, "revision": revision,
                                            "page_sha256": files[members[source]]["sha256"]}


def prepare_archive_page(session: ProjectFileSession, request: dict[str, Any], files: dict[str, Any],
                         members: dict[str, str], name: str, before: dict[str, Any] | None, *,
                         review: bool = False, plan_only: bool = False) -> PreparedPage:
    revision = before["revision"] if before is not None else None
    if revision != request["expected_revision"]:
        raise AssemblyError("assembly_revision_conflict", "The layout revision differs. Inspect the project file before saving.")
    full = request["action"] == "archive-save"
    page_id = request.get("page_id", "default")
    entries = saved_project_file_entries(session)
    selected: dict[str, tuple[AttachedProjectRepository, dict[str, Any]]] = {}
    forked_from = None
    if not full and request["operations"][0]["op"] == "duplicate_page":
        if not review:
            raise AssemblyError("assembly_fork_review_required", "Review the exact duplicate page, then approve it to save.")
        name, document, forked_from = _fork_saved_page(session, page_id, request["operations"][0], files, members)
    elif full:
        document = _new_layout(request["grid"], current=before["layout"] if before is not None else None)
        document["revision"] = 0 if revision is None else revision + 1
        document["panels"] = [{**_PANEL_DEFAULTS, **panel} for panel in request["panels"]]
    else:
        if page_id == "default" and before is None:
            raise AssemblyError("assembly_request_invalid", "Use a distinct page ID or archive-save for the default page.")
        name, document = _apply_layout(session, before, name, request["operations"], entries, selected)
    assets, document["panels"] = prepare_assets(document["panels"], files=files)
    document, solved = validate_and_resolve(document, archive=True)
    _, mismatches = _selections(session, document["panels"], entries=entries, selected=selected)
    if review and not document["panels"]:
        raise AssemblyError("assembly_empty", "Add at least one panel before reviewing.")
    verified: dict[str, bytes] = {}
    bad_assets = asset_issues(session.store, document["panels"], files, assets, generation=session.opened_generation,
                              verified=verified if review else None)
    _require_current(mismatches + bad_assets if full or review else bad_assets)
    removed = stored_asset_names(before["panels"]) - stored_asset_names(document["panels"]) if before and not plan_only else set()
    if removed:
        others = _load_pages(session, {key: value for key, value in members.items() if key != page_id})
        for _, other, _ in others.values():
            removed.difference_update(stored_asset_names(other["panels"]))
    return PreparedPage(name, document, solved, selected, assets, verified, removed, mismatches, forked_from)


def compose_archive(request: dict[str, Any]) -> dict[str, Any]:
    action = request["action"]
    if action in {"archive-export-pdf", "archive-export-source-data"}:
        from .archive_source_data import publish_saved_page

        with read_selected_page(request) as (session, page):
            return publish_saved_page(session, page, request, render_native=_export)
    page_id = request.get("page_id", "default")
    logical = action in {"archive-list", "archive-inspect"}
    with project_file_read_session(Path(request["project_file"]), logical=logical) as session, session.archive_read_scope():
        files, members = _archive_page_inventory(session, request.get("expected_project_id"))
        generation = session.opened_generation
        all_pages = action == "archive-list"
        pages = _load_pages(session, members if all_pages else
                            {page_id: members[page_id]} if page_id in members else {})
        if all_pages:
            return _page_listing(session, pages, files)[0]
        name, before, solved = pages.get(page_id, ("Default", None, None))
        if action in {"archive-save", "archive-apply"}:
            planned = request.get("plan_only", False)
            candidate = prepare_archive_page(session, request, files, members, name, before, plan_only=planned)
            if not planned:
                _write_layout(session, candidate.document, files, candidate.new_assets, candidate.removed,
                              page_id=page_id, name=candidate.name)
            return _summary(session, candidate.document, candidate.solved, status="planned" if planned else "saved",
                            mismatches=candidate.mismatches, page_id=page_id, name=candidate.name)
        if before is None or solved is None:
            raise AssemblyError("assembly_archive_layout_not_found", "This project file has no such saved layout.")
        _, mismatches = PageFigureReader(session).figures(before["panels"])
        mismatches.extend(asset_issues(session.store, before["panels"], files, {}, generation=generation))
        return {**_summary(session, before, solved, status="ready", mismatches=mismatches, page_id=page_id, name=name),
                "generation": generation, "page_token": _page_token(session, page_id, before, files[page_member(page_id)]["sha256"])}
