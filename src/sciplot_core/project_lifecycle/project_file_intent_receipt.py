"""Confirm one exact saved standalone edit and its optional installed output."""

from pathlib import Path
from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.plot_engine.contracts import archive_intent_lookup_request, validate_resume
from sciplot_core.project_store.errors import ProjectConflict

from .archive_native_review import archive_review_scope, read_review_preview, verify_review_assets
from .attached_repository import AttachedProjectRepository
from .context import repository_scope, transaction_path
from .contracts import RevisionToken
from .errors import EngineError
from .journal_identity import saved_command
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from .project_file_intent_delivery import inspect_intent_delivery
from .project_file_catalog import project_file_read_session, saved_project_file_figure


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


def _typed_review_scope(session: ProjectFileSession, request: dict[str, Any]) -> dict[str, Any]:
    return archive_review_scope(session, "typed-intent", {
        key: value for key, value in request.items() if key not in {"review", "plan_id"}})


def _matches_typed_review(session: ProjectFileSession, path: Path, request: dict[str, Any],
                          record: dict[str, Any]) -> bool:
    scope = record["scope"]
    current = _typed_review_scope(session, request)
    return (current == {**scope, "path": current["path"]}
            and session.bind_held_path(path, scope["path"], record.get("archive_object"),
                                       archive_sha256=scope["archive_sha256"], generation=scope["generation"]))


def seal_apply_request(payload: dict[str, Any]) -> dict[str, Any]:
    """Bind the same exact native apply shape for original review and receipt lookup."""
    return {**payload, "plan_id": canonical_json_sha256(payload, allow_nan=False)}


def held_apply_command(record: dict[str, Any]) -> dict[str, Any]:
    command, scope = record.get("request"), record["scope"]
    if (not isinstance(command, dict) or scope["operation"] != "typed-intent"
            or canonical_json_sha256(command, allow_nan=False) != scope["command_sha256"]
            or command.get("mode") != "apply" or "delivery" in command
            or command.get("expected_project_id") != scope["project"]
            or command.get("expected_generation") != scope["generation"]):
        raise EngineError("project_file_draft_unrecoverable",
                          "This held review has no recoverable standalone display request. Reopen and plan again.",
                          action="inspect_project_file")
    return command


def held_intent_receipt(fresh: ProjectFileSession, path: Path, stage: Path, record: dict[str, Any],
                        review_id: str, command: dict[str, Any], baseline: RevisionToken) -> dict[str, Any] | None:
    """Return a saved or unchanged held review before considering a new comparison."""
    scope = record["scope"]
    project = command["expected_project_id"]
    _require_project(fresh, project)
    owner, current = saved_project_file_figure(fresh, baseline.plot_id, exact_plot_id=True)
    full_request = seal_apply_request({**command, "review": {**record["review"], "review_id": review_id}})
    journal_request = full_request.copy()
    _edit_guards(journal_request)
    saved = _published_intent(owner, journal_request, expected_revision=baseline)
    if saved is not None:
        locator = {"plot_id": baseline.plot_id, "base_revision": baseline.revision,
                   "idempotency_key": command["idempotency_key"], "project_file": str(fresh.path), "project_id": project}
        return _receipt("already_saved", locator, saved["document"],
                        current_revision=current["revision"], saved=True,
                        **inspect_intent_delivery(fresh, saved))
    verify_review_assets(stage, record["assets"], review=record["review"], check_hashes=True)
    if _matches_typed_review(fresh, path, command, record):
        moved = str(fresh.path) != scope["path"]
        preview = ({"preview": read_review_preview(stage, record["assets"]["preview"])} if moved else {})
        if (not fresh.matches_path(path, exact=True)
                or (moved and not _matches_typed_review(fresh, path, command, record))):
            raise EngineError("project_file_save_conflict", "The project moved or changed while reading the review.")
        return {"status": "needs_review", "held_review_unchanged": True, "saved": False,
                "project_file": str(fresh.path), "review": full_request["review"], "apply_request": full_request,
                **preview,
                "next_step": {"action": "plot.intent", "mode": "apply", "plot": str(fresh.path),
                              "message": "Use this same held review only after its approval. No new preview was drawn."}}
    # Never grant the old approval to an exact copy at another path. A
    # genuinely changed archive still uses R27's independent conflict
    # analysis and, if needed, a freshly sealed review, not this ticket.
    if str(fresh.path) != scope["path"] and fresh.opened_sha256 == scope["archive_sha256"]:
        raise EngineError("project_file_native_review_changed",
                          "The requested path is not the unchanged moved file from this review.", action="review_again")
    return None
