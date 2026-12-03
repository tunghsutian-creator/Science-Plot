"""Confirm one exact saved standalone edit and its optional installed output."""

from pathlib import Path
from typing import Any

from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.plot_engine.contracts import archive_intent_lookup_request, validate_resume
from sciplot_core.project_store.errors import ProjectConflict

from .attached_repository import AttachedProjectRepository
from .context import repository_scope, transaction_path
from .contracts import RevisionToken
from .errors import EngineError
from .journal_identity import saved_command
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from .project_file_intent_delivery import inspect_intent_delivery
from .project_file_summary import project_file_read_session, saved_project_file_figure


def _published_intent(
    owner: AttachedProjectRepository, request: dict[str, Any], *, lookup_only: bool = False,
    expected_revision: RevisionToken | None = None, kind: str = "intent",
) -> dict[str, Any] | None:
    """Validate the original command against the archive journal without re-running it."""
    root = owner.attachment.root
    journal = transaction_path(root, request["idempotency_key"])
    with repository_scope(owner), owner.query_scope(root):
        if not owner.exists(journal):
            return None
        tx = owner.read(journal)
        command = saved_command(tx)
        owned_kinds = {"intent", "rollback"} if lookup_only else {kind}
        original = command.original_payload if command is not None and command.kind in owned_kinds else {}
        if not original or (not lookup_only and original != request):
            raise EngineError("document_idempotency_conflict", "This key identifies another original command.",
                              action="use_original_request")
        revision_mismatch = expected_revision is not None and (
            command is None or command.expected_revision != expected_revision)
        if revision_mismatch or (lookup_only and any(original.get(key) != value for key, value in request.items())):
            raise EngineError("document_revision_conflict",
                              "Use the original plot ID and base revision for this saved key.",
                              action="use_original_request")
        if tx["phase"] != "complete":
            raise EngineError("project_file_intent_unconfirmed",
                              "This key has no matching completed edit in the project file.",
                              action="inspect_project_file")
        document: dict[str, Any] = tx["document"]
        accepted = owner.load_revision(root, document["revision"])["document"]
        if RevisionToken.of(document) != RevisionToken.of(accepted):
            raise EngineError("project_file_intent_unconfirmed",
                              "The recorded edit is not a saved revision of this project file.",
                              action="inspect_project_file")
        return tx


def _receipt(status: str, locator: dict[str, Any], document: dict[str, Any], *,
             current_revision: int, **details: Any) -> dict[str, Any]:
    return {"kind": "sciplot_project_file_intent", "version": 1, "status": status,
            **locator, "current_revision": current_revision,
            "revision_token": RevisionToken.of(document).to_payload(),
            **{key: document[key] for key in ("revision", "scientific_hash", "presentation_hash")}, **details}


def _edit_guards(request: dict[str, Any]) -> tuple[str | None, RevisionToken | None]:
    project = request.pop("expected_project_id", None)
    revision = request.pop("expected_revision", None)
    return project, None if revision is None else RevisionToken.from_payload(revision)


def _require_project(session: ProjectFileSession, expected_project_id: str | None) -> None:
    if expected_project_id is not None and session.project_id != expected_project_id:
        raise EngineError("project_file_identity_conflict", "This path no longer contains the original project file.",
                          action="inspect_project_file")


def resume_project_file_intent(path: Path, request: dict[str, Any]) -> dict[str, Any]:
    """Confirm an original edit using the archive as the sole publication witness."""
    request = validate_resume(request, standalone=True)
    expected_project_id, expected_revision = _edit_guards(request)
    with project_file_read_session(path) as session:
        _require_project(session, expected_project_id)
        owner, before = saved_project_file_figure(session, request["plot_id"], exact_plot_id=True)
        locator = {"project_file": str(session.path), "project_id": session.project_id,
                   "plot_id": before["plot_id"], "idempotency_key": request["idempotency_key"]}
        try:
            published = _published_intent(owner, request, lookup_only=True, expected_revision=expected_revision)
        except EngineError:
            raise
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise EngineError("project_file_intent_unconfirmed",
                              "The existing key cannot be confirmed as a saved edit.",
                              action="inspect_project_file", **locator) from exc
        if published is None:
            current = RevisionToken.of(before)
            same_base = (expected_project_id is not None and request["base_revision"] == current.revision
                         and expected_revision == current)
            generation = ({"expected_generation": request["expected_generation"],
                           "current_generation": session.opened_generation} if "expected_generation" in request else {})
            same_generation = not generation or generation["expected_generation"] == generation["current_generation"]
            may_retry = same_base and same_generation
            raise EngineError(
                "project_file_intent_unconfirmed",
                "This project file does not record the key as saved. This lookup did not repeat the edit."
                + ("" if may_retry else " Reopen the current figure before recovering the held edit."),
                action="retry_same_request" if may_retry else "inspect_project_file",
                automatic_retry=False, current_revision=current.revision, **generation, **locator,
            )
        return _receipt("already_saved", locator, published["document"], current_revision=before["revision"],
                        saved=True, **inspect_intent_delivery(session, published))


def publish_archive_edit(session: ProjectFileSession, generation: str, document: dict[str, Any],
                         locator: dict[str, Any], request: dict[str, Any], current_revision: RevisionToken) -> dict[str, Any]:
    """Publish a completed private edit once and describe safe recovery on failure."""
    try:
        session.save(expected_generation=generation)
    except ProjectFileSaveUnconfirmed as exc:
        raise EngineError("project_file_save_unconfirmed",
                          "The project file may contain this edit. Check the saved key before repeating it.",
                          action="plot.resume", revision=document["revision"], **locator,
                          next_step={"action": "plot.resume", "plot": locator["project_file"],
                                     "request": archive_intent_lookup_request({
                                         **request, "expected_project_id": session.project_id,
                                         "expected_revision": current_revision.to_payload(),
                                     })}) from exc
    except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
        raise EngineError("project_file_save_conflict", "The current project file was not replaced by this edit.",
                          action="inspect_project_file", **locator) from exc
    except (OSError, ValueError) as exc:
        raise EngineError("project_file_save_failed", "The edit was not saved; no file was replaced.",
                          action="retry_same_request", **locator) from exc
    return _receipt("saved", locator, document, current_revision=document["revision"], saved=True)
