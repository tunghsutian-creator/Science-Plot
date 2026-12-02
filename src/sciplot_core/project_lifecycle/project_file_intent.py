"""Publish one supported typed edit back to its explicit standalone project file."""

from contextlib import AbstractContextManager, ExitStack, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_engine.typed_intent import compile_intent, validate_intent
from sciplot_core.project_store.errors import ProjectConflict
from sciplot_core.project_store.runtime import project_runtime

from .attached_repository import AttachedProjectRepository
from .context import repository_scope, transaction_path
from .contracts import RevisionToken
from .errors import EngineError
from .head_observation import observe_plot_head
from .journal_identity import saved_command
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from .project_file_summary import (
    PROJECT_FILE_EDIT_PROPERTIES,
    project_file_figure,
    project_file_read_session,
    saved_project_file_figure,
)
from .repository_router import ComposedProjectRepository

if TYPE_CHECKING:
    from .application import ProjectApplication


class ProjectFileEdit(NamedTuple):
    """The exact original archive intent and base revision, for receipt lookup."""

    project_id: str
    revision: RevisionToken
    request: dict[str, Any]

    def confirm(self, path: Path) -> dict[str, Any]:
        return resume_project_file_intent(
            path, {"plot_id": self.revision.plot_id, "base_revision": self.revision.revision,
                   "idempotency_key": self.request["idempotency_key"]},
            expected_project_id=self.project_id, expected_revision=self.revision,
        )


def _published_intent(
    owner: AttachedProjectRepository, request: dict[str, Any], *, lookup_only: bool = False,
    expected_revision: RevisionToken | None = None,
) -> dict[str, Any] | None:
    """Validate the original command against the archive journal without re-running it."""
    root = owner.attachment.root
    journal = transaction_path(root, request["idempotency_key"])
    with repository_scope(owner), owner.query_scope(root):
        if not owner.exists(journal):
            return None
        tx = owner.read(journal)
        command = saved_command(tx)
        original = command.original_payload if command is not None and command.kind == "intent" else {}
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
        return document


def _receipt(status: str, locator: dict[str, Any], document: dict[str, Any], *,
             current_revision: int, **details: Any) -> dict[str, Any]:
    return {"kind": "sciplot_project_file_intent", "version": 1, "status": status,
            **locator, "current_revision": current_revision,
            "revision_token": RevisionToken.of(document).to_payload(),
            **{key: document[key] for key in ("revision", "scientific_hash", "presentation_hash")}, **details}


def resume_project_file_intent(path: Path, request: dict[str, Any], *,
                               expected_project_id: str | None = None,
                               expected_revision: RevisionToken | None = None) -> dict[str, Any]:
    """Confirm an original edit using the archive as the sole publication witness."""
    from sciplot_core.plot_engine.contracts import validate_resume

    request = validate_resume(request, standalone=True)
    if "expected_revision" in request:
        expected_revision = RevisionToken.from_payload(request.pop("expected_revision"))
    with project_file_read_session(path) as session:
        if expected_project_id is not None and session.project_id != expected_project_id:
            raise EngineError("project_file_identity_conflict", "This path no longer contains the original project file.",
                              action="inspect_project_file")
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
            raise EngineError(
                "project_file_intent_unconfirmed",
                "This project file does not record the key as saved. This lookup did not repeat the edit.",
                action="retry_same_request", automatic_retry=False, **locator,
            )
        return _receipt("already_saved", locator, published, current_revision=before["revision"], saved=True)


def project_file_intent(service: "ProjectApplication", path: Path, request: dict[str, Any], *,
                        expected_project_id: str | None = None,
                        expected_revision: RevisionToken | None = None,
                        preview_session: ProjectFileSession | None = None) -> dict[str, Any]:
    """Only the archive owner may acknowledge a saved edit, not its disposable Store."""
    request = validate_intent(request, standalone=True)
    if "expected_revision" in request:
        supplied = RevisionToken.from_payload(request.pop("expected_revision"))
        if expected_revision is not None and supplied != expected_revision:
            raise EngineError("document_revision_conflict", "The request belongs to a different selected revision.",
                              action="inspect_project_file")
        expected_revision = supplied
    if request["property"] not in PROJECT_FILE_EDIT_PROPERTIES:
        raise EngineError("project_file_intent_unsupported",
                          "Choose an advertised axis title, major tick list, legend display name, or ordinary XY line or point style.",
                          action="inspect_project_file")
    # The editor may already hold a verified read for this exact file. A
    # preview is read-only; apply always opens an independent write baseline.
    if (request["mode"] == "plan" and preview_session is not None
            and preview_session.path == path.expanduser().absolute() and preview_session.matches_path(path)):
        owner, before = saved_project_file_figure(preview_session, request["plot_id"])
        figure: AbstractContextManager[tuple[ProjectFileSession, AttachedProjectRepository, dict[str, Any]]]
        figure = nullcontext((preview_session, owner, before))
    else:
        figure = project_file_figure(path, request["plot_id"])
    with figure as (session, owner, before):
        if expected_project_id is not None and session.project_id != expected_project_id:
            raise EngineError("project_file_identity_conflict", "This path no longer contains the original project file.",
                              action="inspect_project_file")
        locator = {"project_file": str(session.path), "project_id": session.project_id,
                   "plot_id": before["plot_id"], "idempotency_key": request["idempotency_key"]}
        if request["mode"] == "apply":
            # No export/recovery on retry: the archive is the publication witness.
            try:
                published = _published_intent(owner, request, expected_revision=expected_revision)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                if isinstance(exc, EngineError) and exc.reason_code in {
                    "document_idempotency_conflict", "document_revision_conflict",
                }:
                    raise
                raise EngineError("project_file_intent_unconfirmed",
                                  "The existing key cannot be confirmed as a saved edit.",
                                  action="inspect_project_file") from exc
            if published is not None:
                return _receipt("already_saved", locator, published, current_revision=before["revision"], saved=True)

        current_revision = RevisionToken.of(before)
        if expected_revision is not None and current_revision != expected_revision:
            raise EngineError("document_revision_conflict", "Read the current revision before changing this plot.",
                              action="inspect_project_file", current_revision=before["revision"])

        if request["mode"] == "plan":
            # A sealed semantic head suffices; no renderer or files change.
            _, plan = compile_intent(before, request)
            return {**plan, **locator, "saved": False, "apply_request": {
                **request, "mode": "apply", "expected_revision": current_revision.to_payload(),
            }}

        cache = owner.runtime_path(owner.attachment.root / "export-cache.json")
        had_cache = cache.exists()
        try:
            root = owner.attachment.root
            with ExitStack() as work:
                work.enter_context(project_runtime(session.store))
                repository = service.repository
                if isinstance(repository, ComposedProjectRepository):
                    work.enter_context(repository_scope(repository, capabilities=service.capabilities))
                    private = repository.select(owner.attachment)
                    # Existing stage records belong to this disposable edit.
                    # Only the complete result needs one Store publication;
                    # archive save still verifies and atomically replaces the file.
                    work.enter_context(private.storage_batch(root))
                result = service._apply_intent(root, request, defer_export=True)
                if result.get("status") != "complete":
                    error = result.get("error") or {}
                    # Its diagnostic belongs to the disposable Store, but the
                    # failure and whether retry can help survive in the reply.
                    action = "retry_same_request" if error.get("action") == "retry_same_request" else "inspect_project_file"
                    raise EngineError("project_file_edit_not_saved", "The edit could not complete; no file was replaced.",
                                      action=action, **locator, **({"native_error": error["reason_code"],
                                                                  "stage": error["stage"]} if error else {}))
            edited = observe_plot_head(owner.attachment.root, owner=owner)
            if (edited is None or edited["document"]["scientific_hash"] != before["scientific_hash"]
                    or edited["document"]["revision"] != before["revision"] + bool(result.get("changed"))):
                raise EngineError("project_file_edit_not_saved", "The private edit did not produce the expected revision.",
                                  action="inspect_project_file", **locator)
            if result["changed"] or not had_cache:
                # Keep a no-op's existing cache. A lease can materialize an older
                # archived cache, which must not become the current derivative.
                cache.unlink(missing_ok=True)
            generation = session.store.observe_members(projection=False).head["generation"]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if isinstance(exc, (DocumentError, EngineError)) and (
                exc.reason_code.startswith("plot_intent_") or exc.reason_code in {
                    "document_identity_conflict", "document_revision_conflict", "project_file_edit_not_saved",
                }
            ):
                raise
            raise EngineError("project_file_edit_not_saved", "The edit could not complete; no file was replaced.",
                              action="inspect_project_file", **locator) from exc

        document = edited["document"]
        try:
            session.save(expected_generation=generation)
        except ProjectFileSaveUnconfirmed as exc:
            raise EngineError("project_file_save_unconfirmed",
                              "The project file may contain this edit. Check the saved key before repeating it.",
                              action="plot.resume", revision=document["revision"], **locator,
                              next_step={"action": "plot.resume", "plot": locator["project_file"],
                                         "request": {**{key: request[key] for key in
                                             ("plot_id", "base_revision", "idempotency_key")},
                                             **({"expected_revision": expected_revision.to_payload()}
                                                if expected_revision is not None else {})}}) from exc
        except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
            raise EngineError("project_file_save_conflict", "The current project file was not replaced by this edit.",
                              action="inspect_project_file", **locator) from exc
        except (OSError, ValueError) as exc:
            raise EngineError("project_file_save_failed", "The edit was not saved; no file was replaced.",
                              action="retry_same_request", **locator) from exc
        return _receipt("saved", locator, document, current_revision=document["revision"], saved=True)
