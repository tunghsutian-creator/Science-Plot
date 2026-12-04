"""Read exact saved figures and manage their archive-owned catalogue names and order."""

from collections import Counter
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any

from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.materials_rules.unit_formatting import format_unit_label
from sciplot_core.plot_ir.figure_document import figure_spec, is_figure
from sciplot_core.plot_document.schema import IDENTIFIER, closed
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.project_commands import PreparedMutation, ProjectCommand, ProjectCommands
from sciplot_core.project_store.errors import ProjectConflict

from .attached_repository import AttachedProjectRepository
from .attachment_index import Attachment, INDEX, catalog_entries, encode, read_index, valid_catalog_name
from .context import digest
from .contracts import RevisionToken
from .head_observation import observe_plot_head
from .errors import EngineError
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession, open_project_file, open_project_file_observation


@contextmanager
def project_file_read_session(path: Path, *, logical: bool = False) -> Iterator[ProjectFileSession]:
    """Open a verified project file using the public read diagnostics."""
    public_path = str(path.expanduser().absolute())
    with ExitStack() as stack:
        try:
            session = stack.enter_context((open_project_file_observation if logical else open_project_file)(path))
        except FileNotFoundError as exc:
            raise EngineError("path_not_found", "The .sciplot file or its saved state was not found. If it was moved, open its new location.",
                              action="check_project_file", project_file=public_path) from exc
        except PermissionError as exc:
            raise EngineError("project_file_access_denied",
                              "Check that the file can be read and SciPlot can use its temporary workspace.",
                              action="check_project_file_access", project_file=public_path) from exc
        except ProjectConflict as exc:
            raise EngineError("project_file_open_conflict", "The file changed while opening. Open the latest saved file again.",
                              action="project.open", target=public_path) from exc
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise EngineError("project_file_invalid", "Open a valid, regular .sciplot project file, not a symbolic alias.",
                              action="check_project_file", project_file=public_path) from exc
        yield session


def saved_project_file_entries(session: ProjectFileSession, *, logical: bool = False) -> list[dict[str, Any]]:
    """Read the figure index of an already verified file session."""
    try:
        return list(read_index(session.store, logical=logical)["attachments"].values())
    except FileNotFoundError as exc:
        raise EngineError("path_not_found", "The specified .sciplot file or its saved state was not found.",
                          action="check_project_file") from exc
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EngineError("project_file_invalid", "Open a valid, regular .sciplot project file, not a symbolic alias.",
                          action="check_project_file") from exc


def _choice_text(text: str, limit: int) -> str:
    line = " ".join("".join(char for char in text if char.isprintable() or char.isspace()).split())
    return line if len(line) <= limit else line[:limit - 1] + "…"


def _figure_choice_label(document: dict[str, Any]) -> str:
    spec = figure_spec(document)
    scales = {scale["id"]: scale for scale in spec["scales"]}
    axes: dict[str, list[str]] = {"x": [], "y": []}
    samples: list[str] = []
    for view in spec["views"]:
        for axis in view["axes"]:
            if not axis["visible"]:
                continue
            scale = scales[axis["scale_id"]]
            label = axis["label"]
            if not label.strip():
                unit = format_unit_label(scale["unit"])
                label = scale["quantity"].replace("_", " ").capitalize() + (f" ({unit})" if unit else "")
            label = _choice_text(label, 38)
            dimension = axes[scale["dimension"]]
            if label not in dimension and len(dimension) < 2:
                dimension.append(label)
        for layer in view["layers"]:
            label = _choice_text(layer["label"], 24)
            if layer.get("visible", True) and label and label not in samples and len(samples) < 2:
                samples.append(label)
    y, x = (_choice_text(" / ".join(axes[dimension]), 44) for dimension in ("y", "x"))
    coordinates = f"{y} vs {x}" if x and y else y or x
    return " · ".join(filter(None, (coordinates, ", ".join(samples))))


def figure_choices(session: ProjectFileSession, entries: list[dict[str, Any]], *,
                   selected: dict[str, Any] | None = None, include_content: bool = False,
                   include_revision_tokens: bool = False, logical: bool = False) -> list[dict[str, Any]]:
    """Build menu labels from saved heads, never from raw sources or rendered plots."""
    entries = catalog_entries(entries)
    choices: list[dict[str, Any]] = [{key: entry[key] for key in ("figure_id", "plot_id", "catalog_name") if key in entry} for entry in entries]
    needs_document = include_content or include_revision_tokens
    if len(choices) < 2 and not needs_document and not any("catalog_name" in entry for entry in entries):
        return choices
    with session.store._validation_window():
        for choice, entry in zip(choices, entries, strict=True):
            label = choice.get("catalog_name", "")
            if label and not needs_document:
                choice["label"] = label
                continue
            try:
                document = (selected if selected is not None and choice["plot_id"] == selected["plot_id"]
                            else _read_saved_project_file_figure(session, entry, logical=logical)[1])
                label = label or _figure_choice_label(document)
                if include_content:
                    choice.update({key: document[key] for key in ("revision", "scientific_hash", "presentation_hash")})
                if include_revision_tokens:
                    choice["revision_token"] = RevisionToken.of(document).to_payload()
            except (KeyError, ValueError):
                # An unreadable sibling must not prevent the other figures being listed.
                label = ""
            choice["label"] = label or choice["figure_id"]
    labels = Counter(choice["label"] for choice in choices)
    figure_ids = Counter(choice["figure_id"] for choice in choices)
    prefixes = [choice["plot_id"].removeprefix("plot:")[:8] for choice in choices]
    short_ids = Counter((choice["label"], prefix) for choice, prefix in zip(choices, prefixes, strict=True))
    for choice, prefix in zip(choices, prefixes, strict=True):
        label = choice["label"]
        if labels[label] > 1:
            explicit_name = "catalog_name" in choice
            unique_figure = explicit_name and figure_ids[choice["figure_id"]] == 1
            identity = choice["figure_id"] if unique_figure else prefix if short_ids[label, prefix] == 1 else choice["plot_id"]
            choice["label"] = f"{label} · {identity}"
    return choices


def saved_project_file_figure(
    session: ProjectFileSession, figure_id: str | None, *, exact_plot_id: bool = False,
    entries: list[dict[str, Any]] | None = None, logical: bool = False, envelope: bool = False,
) -> tuple[AttachedProjectRepository, dict[str, Any]]:
    """Select a committed figure or its exact sealed envelope in a verified session."""
    if entries is None:
        entries = saved_project_file_entries(session, logical=logical)
    matches = [entry for entry in entries if figure_id in (None, entry["plot_id"])
               or (not exact_plot_id and figure_id == entry["figure_id"])]
    if len(matches) != 1:
        if not matches:
            code = "project_file_figure_not_found"
            message = "This .sciplot file has no saved figure matching the selection."
        else:
            code = "project_file_figure_ambiguous"
            message = "Choose one exact saved plot or figure ID."
        raise EngineError(code, message, action="select_figure", project_id=session.project_id,
                          project_file=str(session.path), generation=session.opened_generation,
                          figures=figure_choices(session, matches or entries, logical=logical))

    return _read_saved_project_file_figure(session, matches[0], logical=logical, envelope=envelope)


def _read_saved_project_file_figure(
    session: ProjectFileSession, entry: dict[str, Any], *, logical: bool, envelope: bool = False,
) -> tuple[AttachedProjectRepository, dict[str, Any]]:
    attachment = Attachment(session.store, entry)
    owner = AttachedProjectRepository(attachment, logical_members=logical)
    try:
        # The standalone file has already been verified into this private
        # Store. Group this finite pointer/envelope read, but still check
        # each selected member and never carry the proof into a write.
        with session.store._validation_window():
            head = observe_plot_head(attachment.root, owner=owner)
        assert head is not None
        document = head["document"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Inner owner diagnostics can refer to an extracted or old workspace.
        raise EngineError("project_file_figure_unreadable", "The selected figure has no valid committed revision in this .sciplot file.",
                          action="check_project_file") from exc
    if document.get("plot_type") != "ManagedPlot" or not is_figure(document):
        raise EngineError("project_file_figure_unsupported", "This .sciplot operation supports saved Managed FigureSpec v2 figures only.")
    if document["plot_id"] != attachment.entry["plot_id"]:
        raise EngineError("project_file_figure_unreadable", "The registered identity does not match the saved figure.",
                          action="check_project_file")

    return owner, head if envelope else document


def observe_project_file_revision(
    session: ProjectFileSession, owner: AttachedProjectRepository, current_document: dict[str, Any], *,
    expected_project_id: str, expected_revision: RevisionToken,
) -> dict[str, Any]:
    """Read the exact selected revision envelope, never substituting today's head."""
    if expected_project_id != session.project_id:
        raise EngineError("project_file_identity_conflict", "This path no longer contains the observed project.",
                          action="project.open", target=str(session.path))
    root = owner.attachment.root
    current = RevisionToken.of(current_document)
    conflict = EngineError("project_file_revision_conflict", "Choose an exact saved revision token from this figure's history.",
                           action="project.open", target=str(session.path), figure_id=current.plot_id)
    if ((expected_revision.plot_id, expected_revision.authority) != (current.plot_id, current.authority)
            or expected_revision.revision > current.revision):
        raise conflict
    try:
        with owner.query_scope(root), session.store._validation_window():
            if expected_revision.revision == current.revision:
                envelope = owner.load_head(root)
            elif owner.has_revision(root, expected_revision.revision):
                envelope = owner.load_revision(root, expected_revision.revision)
            else:
                envelope = None
            actual = RevisionToken.of(envelope["document"]) if envelope is not None else None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EngineError("project_file_figure_unreadable", "The chosen figure revision is not readable in this project file.",
                          action="check_project_file") from exc
    if envelope is None or actual != expected_revision:
        raise conflict
    return envelope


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
