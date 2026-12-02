"""Use the Managed comparison owner inside one explicit archive save boundary."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.project_store.errors import ProjectConflict
from sciplot_core.project_store.runtime import project_runtime

from .attached_repository import AttachedProjectRepository
from .contracts import RevisionToken
from .context import repository_scope
from .errors import EngineError
from .head_observation import observe_plot_head
from .managed_comparison import finish_selection
from .paths import is_standalone_project
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from .project_file_summary import project_file_figure
from .repository_router import ComposedProjectRepository

if TYPE_CHECKING:
    from .application import ProjectApplication


@contextmanager
def comparison_target(request: dict[str, Any]) -> Iterator[tuple[Path, ProjectFileSession | None, AttachedProjectRepository | None]]:
    path = Path(request["plot"])
    if not is_standalone_project(path):
        if "expected_project_id" in request:
            raise EngineError("comparison_archive_identity_changed", "Reopen the original .sciplot file.")
        yield path, None, None
        return
    with project_file_figure(path, request["plot_id"], exact_plot_id=True) as (session, attached, _):
        if session.project_id != request.get("expected_project_id"):
            raise EngineError("project_file_identity_conflict", "This path no longer contains the original comparison project.")
        with project_runtime(session.store):
            yield attached.attachment.root, session, attached


def save_comparison_selection(owner: "ProjectApplication", request: dict[str, Any], baseline: dict[str, Any], *,
                              patch: dict[str, Any] | None, verify_choice: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    with comparison_target(request) as (root, session, attached):
        if session is None:
            return finish_selection(owner, root, baseline, patch=patch, export=request["export"], verify_choice=verify_choice)
        assert attached is not None
        repository = owner.repository
        if not isinstance(repository, ComposedProjectRepository):
            raise EngineError("comparison_archive_owner_required", "Use the composed archive comparison owner.")
        proof = verify_choice()
        before = observe_plot_head(root, owner=attached)
        assert before is not None
        current = RevisionToken.of(before["document"])
        # A candidate with no raw or presentation difference is a retained
        # baseline; it needs no archive write or durable empty patch.
        if patch is None or not proof["changes"]:
            result = finish_selection(owner, root, baseline, patch=None, export=False, verify_choice=lambda: proof)
            return {**result, "plot": str(session.path), "project_id": session.project_id,
                    "saved": False, "current_revision": current.revision, "revision_token": current.to_payload()}

        with repository_scope(repository, capabilities=owner.capabilities), repository.select(attached.attachment).storage_batch(root):
            result = finish_selection(owner, root, baseline, patch=patch, export=False, verify_choice=lambda: proof)
        if result["status"] != "complete":
            return result
        # The original comparison journal is the exact witness after reply
        # loss. A later sibling/plot revision is not justification to resave.
        saved = {key: result[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash")}
        token = RevisionToken.from_payload({**saved, "authority": current.authority.value})
        if (saved["plot_id"] != baseline["plot_id"] or saved["revision"] != baseline["revision"] + 1
                or saved["scientific_hash"] != baseline["scientific_hash"]
                or saved["presentation_hash"] != proof["presentation_hash"]):
            raise EngineError("comparison_archive_selection_unconfirmed", "The archive operation did not produce the selected revision.")
        if current.revision == baseline["revision"]:
            edited = observe_plot_head(root, owner=attached)
            if edited is None or RevisionToken.of(edited["document"]) != token:
                raise EngineError("comparison_archive_selection_unconfirmed", "The selected revision was not staged; no file was replaced.")
            generation = session.store.observe_members(projection=False).head["generation"]
            try:
                session.save(expected_generation=generation)
            except ProjectFileSaveUnconfirmed as exc:
                raise EngineError("project_file_save_unconfirmed", "This comparison may already be saved. Resume its original selection.") from exc
            except (ProjectConflict, WriterLeaseBusy, WriterLeaseChanged) as exc:
                raise EngineError("project_file_save_conflict", "The saved project changed before this selection. Reopen it before comparing.") from exc
        else:
            with attached.query_scope(root):
                witnessed = attached.load_revision(root, token.revision)["document"]
            if RevisionToken.of(witnessed) != token:
                raise EngineError("comparison_archive_selection_unconfirmed", "The original choice is not a saved archive revision.")
        return {"status": "complete", "outcome": "selected_alternative", **saved, "changed": True,
                "plot": str(session.path), "project_id": session.project_id, "saved": True,
                "current_revision": max(current.revision, token.revision), "revision_token": token.to_payload(),
                "export_status": "not_requested", "ready_to_use": False}
