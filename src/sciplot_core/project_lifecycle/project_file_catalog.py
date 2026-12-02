"""One archive-owned display name and order per saved figure, separate from plot science."""

from pathlib import Path
from typing import Any

from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.plot_document.schema import IDENTIFIER, closed
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.project_commands import PreparedMutation, ProjectCommand, ProjectCommands
from sciplot_core.project_store.errors import ProjectConflict

from .attachment_index import INDEX, catalog_entries, encode, read_index, valid_catalog_name
from .context import digest
from .errors import EngineError
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from .project_file_summary import figure_choices, project_file_read_session, saved_project_file_entries


def request_schema() -> dict[str, Any]:
    item = closed({"plot_id": IDENTIFIER, "name": {"type": ["string", "null"], "minLength": 1, "maxLength": 200}})
    return closed({"expected_project_id": IDENTIFIER,
                   "expected_generation": {"type": "string", "pattern": "^(?:[0-9a-f]{32}|[0-9a-f]{64})$"},
                   "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 200},
                   "items": {"type": "array", "minItems": 1, "items": item}})


def _result(session: ProjectFileSession, status: str, generation: str,
            items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"kind": "sciplot_project_file_catalog", "version": 1, "status": status,
            "project_file": str(session.path), "project_id": session.project_id,
            "generation": generation, "items": items}


def _state(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"plot_id": entry["plot_id"], "name": entry.get("catalog_name")} for entry in catalog_entries(entries)]


def _write_catalog(session: ProjectFileSession, request: dict[str, Any]) -> dict[str, Any]:
    if session.project_id != request["expected_project_id"]:
        raise EngineError("project_file_identity_conflict", "This file is not the reviewed project.", action="inspect_project_file")
    key = "project-file-catalog:" + digest(request["idempotency_key"])
    identity = digest(request)
    commands = ProjectCommands(session.store)
    previous = commands.query(key)
    if previous is not None:
        if previous["metadata"]["request"].get("catalog_request") != identity:
            raise EngineError("document_idempotency_conflict", "This key belongs to a different catalogue request.")
        if previous["phase"] != "complete":
            raise EngineError("project_file_catalog_unconfirmed", "Inspect the project for this exact catalogue request.")
        return _result(session, "already_saved", previous["generation"], previous["result"]["items"])
    if session.opened_generation != request["expected_generation"]:
        raise EngineError("project_file_generation_conflict", "The catalogue changed. Open the latest project before trying again.",
                          action="inspect_project_file", current_generation=session.opened_generation)
    snapshot = session.store.snapshot()
    index = read_index(session.store, snapshot)
    entries = {item["plot_id"]: item for item in index["attachments"].values()}
    items = request["items"]
    ids = [item["plot_id"] for item in items]
    if len(ids) != len(set(ids)) or set(ids) != set(entries):
        raise EngineError("project_file_catalog_selection_invalid", "List each current plot ID once in its intended order.")
    if any(item["name"] is not None and not valid_catalog_name(item["name"]) for item in items):
        raise EngineError("project_file_catalog_name_invalid", "Use a printable name on one line, or null to restore its automatic label.")
    if items == _state(list(entries.values())):
        return _result(session, "unchanged", session.opened_generation, items)
    for rank, item in enumerate(items):
        entry = entries[item["plot_id"]]
        entry["catalog_order"] = rank
        if item["name"] is None:
            entry.pop("catalog_name", None)
        else:
            entry["catalog_name"] = item["name"]
    mutation = PreparedMutation.from_values({INDEX: encode(index)}, {"items": items})
    command = ProjectCommand.create("semantic_record", key, project_id=session.project_id,
        expected_generation=session.opened_generation, read_set={INDEX: snapshot["files"][INDEX]["sha256"]},
        write_set=[INDEX], request={"prepared_digest": mutation.prepared_digest, "catalog_request": identity})
    try:
        publication = commands.publish_prepared(command, mutation)
        session.save(expected_generation=publication["generation"])
    except ProjectFileSaveUnconfirmed as exc:
        raise EngineError("project_file_catalog_unconfirmed", "Re-send the identical catalogue request to verify the save.",
                          action="retry_same_request") from exc
    except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
        raise EngineError("project_file_generation_conflict", "The project changed after review. No catalogue was replaced.",
                          action="inspect_project_file") from exc
    return _result(session, "saved", publication["generation"], items)


def project_file_catalog(path: Path, request: dict[str, Any] | None = None) -> dict[str, Any]:
    if request is not None:
        validate_wire(request, request_schema(), code="project_file_catalog_invalid_request")
    with project_file_read_session(path, logical=request is None) as session:
        if request is not None:
            return _write_catalog(session, request)
        with session.store._validation_window():
            entries = saved_project_file_entries(session, logical=True)
            choices = figure_choices(session, entries, logical=True)
        items = [{"plot_id": choice["plot_id"], "figure_id": choice["figure_id"], "name": choice.get("catalog_name"),
                  "label": choice.get("label", choice["figure_id"])} for choice in choices]
        return _result(session, "current", session.opened_generation, items)
