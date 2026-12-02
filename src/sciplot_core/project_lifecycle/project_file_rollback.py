"""Unpublished native history review and exact, presentation-only archive restore."""

from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_engine.contracts import validate_rollback
from sciplot_core.plot_engine.current import require_current
from sciplot_core.plot_engine.managed_state import resolved_ir
from sciplot_core.project_store.runtime import project_runtime

from .admission import admitted
from .archive_native_review import (
    archive_review_scope, discard_native_review, hold_native_review, review_native_candidate,
    reviewed_comparison, stage_native_review, store_native_review, without_review_locations,
)
from .context import active, external_project_session, load_head, project_query, read, repository_scope, transaction_path, write
from .contracts import RevisionToken
from .errors import EngineError
from .head_observation import observe_plot_head
from .managed_rollback import presentation_restore, rollback_managed
from .project_file import ProjectFileSession
from .project_file_intent_receipt import _published_intent, _receipt, _require_project, publish_archive_edit
from .project_file_summary import project_file_figure
from .repository_router import ComposedProjectRepository

if TYPE_CHECKING:
    from .application import ProjectApplication

_PLAN = {"mode", "plot_id", "base_revision", "idempotency_key", "target_revision", "expected_project_id",
         "expected_revision", "expected_target_revision"}
_APPLY = _PLAN | {"expected_generation", "review", "plan_id"}
_HISTORY = {"mode", "plot_id", "expected_project_id", "limit", "before_revision"}


def _scope(session: ProjectFileSession, request: dict[str, Any]) -> dict[str, Any]:
    # Apply adds generation, hashes and approval; the selected historical
    # target and exact baseline must remain the same literal command.
    return archive_review_scope(session, "history_restore", {key: request[key] for key in _PLAN - {"mode"}})



def _history(owner: Any, root: Path, current: RevisionToken, request: dict[str, Any]) -> dict[str, Any]:
    end = min(current.revision, request.get("before_revision", current.revision))
    stop = max(-1, end - request.get("limit", 10))
    rows = []
    with owner.query_scope(root):
        for revision in range(end - 1, stop - 1, -1):
            if revision < 0:
                break
            token = RevisionToken.of(owner.load_revision(root, revision)["document"])
            same_science = token.scientific_hash == current.scientific_hash
            same_presentation = token.presentation_hash == current.presentation_hash
            rows.append({"revision_token": token.to_payload(), "same_science": same_science,
                         "same_presentation": same_presentation, "restorable": same_science and not same_presentation})
    return {"status": "history", "revision_token": current.to_payload(), "history": rows,
            "next_before_revision": stop if stop > 0 else None}


def _plan(service: "ProjectApplication", session: ProjectFileSession, root: Path,
          request: dict[str, Any]) -> dict[str, Any]:
    with project_query(root):
        head = load_head(root)
        pending = active(root)
        if pending and pending["phase"] not in {"complete", "rejected"}:
            raise EngineError("document_transaction_pending", "Finish the current figure operation before restoring.")
        before = head["document"]
        candidate, diff = presentation_restore(root, before, request["target_revision"],
                                               expected_target=request["expected_target_revision"])
        if not diff:
            return {"status": "no_change", "saved": False, "changes": []}
        require_current(service.backend, head["binding"])
        ir = resolved_ir(root, candidate)
    with stage_native_review() as stage:
        native = review_native_candidate(ir, directory=stage)
        if not session.matches_path(session.path, exact=True):
            raise EngineError("project_file_save_conflict", "The project changed during native review. Reopen its history.")
        review_id = store_native_review(stage, {
            "scope": _scope(session, request), "review": native["review"], "assets": native["assets"],
            "candidate": RevisionToken.of(candidate).to_payload(),
        })
    return {"status": "needs_review", "saved": False, "changes": diff, "preview": native["preview"],
            "review": {**native["review"], "review_id": review_id}}


def _restore_approval(stage: Path, record: dict[str, Any], session: ProjectFileSession,
                      request: dict[str, Any], current: RevisionToken) -> dict[str, Any]:
    review_id = request["review"]["review_id"]
    target = RevisionToken.from_payload(request["expected_target_revision"])
    candidate = RevisionToken(current.plot_id, current.authority, current.revision + 1,
                              current.scientific_hash, target.presentation_hash)
    proof = {key: value for key, value in request["review"].items() if key != "review_id"}
    if (record.get("scope") != _scope(session, request) or record.get("review") != proof
            or record.get("candidate") != candidate.to_payload()):
        raise EngineError("project_file_native_review_changed", "The approved history restore no longer matches its exact native review.",
                          action="review_again", mode="plan")
    selection = reviewed_comparison(stage, record["assets"], baseline=current.to_payload(),
                                    review=proof, operation_id=review_id)
    return {**selection, "archive_restore_candidate": True}



def project_file_rollback(service: "ProjectApplication", path: Path, request: dict[str, Any]) -> dict[str, Any]:
    request = validate_rollback(request, standalone=True)
    mode = request["mode"]
    if (mode == "history" and not request.keys() <= _HISTORY
            or mode == "plan" and request.keys() != _PLAN
            or mode == "apply" and request.keys() != _APPLY):
        raise EngineError("plot_invalid_rollback", "Choose a history request, a fully pinned plan, or its complete apply_request.")
    if mode == "apply" and request["plan_id"] != canonical_json_sha256(
            {key: value for key, value in request.items() if key != "plan_id"}, allow_nan=False):
        raise EngineError("project_file_restore_plan_changed", "Use the reviewed restore request unchanged.")
    with project_file_figure(path, request["plot_id"], exact_plot_id=True, logical=mode == "history") as (session, owner, document):
        _require_project(session, request.get("expected_project_id"))
        root = owner.attachment.root
        current = RevisionToken.of(document)
        locator = {"project_file": str(session.path), "project_id": session.project_id, "plot_id": current.plot_id}
        if mode == "history":
            with session.store._validation_window():
                return {**_history(owner, root, current, request), **locator, "generation": session.opened_generation}
        locator["idempotency_key"] = request["idempotency_key"]
        baseline = RevisionToken.from_payload(request["expected_revision"])
        if mode == "apply":
            saved = _published_intent(owner, request, expected_revision=baseline, kind="rollback")
            if saved is not None:
                return _receipt("already_saved", locator, saved["document"], current_revision=current.revision, saved=True)
        if baseline != current or request["base_revision"] != current.revision:
            raise EngineError("document_revision_conflict", "The viewed figure changed; reopen history before restoring.")
        if request["target_revision"] > current.revision:
            raise EngineError("document_rollback_target", "Choose a committed revision from this figure's history.")
        if mode == "apply" and request["expected_generation"] != session.opened_generation:
            raise EngineError("project_file_save_conflict", "The project changed since the native restore review. Review its current state.")
        repository = service.repository
        if not isinstance(repository, ComposedProjectRepository):
            raise EngineError("project_file_restore_owner_required", "Use the managed archive restore owner.")
        with (project_runtime(session.store), repository_scope(repository, capabilities=service.capabilities),
              getattr(service.backend, "native_scope", nullcontext)()):
            if mode == "plan":
                plan = _plan(service, session, root, request)
                if plan["status"] == "no_change" and not session.matches_path(path):
                    raise EngineError("project_file_save_conflict", "The project changed during native review. Reopen its history.")
                if plan["status"] == "needs_review":
                    apply = {**request, "mode": "apply", "expected_generation": session.opened_generation,
                             "review": plan["review"]}
                    plan["apply_request"] = {**apply, "plan_id": canonical_json_sha256(apply, allow_nan=False)}
                return {**plan, **locator}
            review_id = request["review"].get("review_id")
            if review_id is None:
                raise EngineError("project_file_native_review_unavailable", "Review this history restore again before saving.",
                                  action="review_again", mode="plan")
            with (hold_native_review(review_id) as (stage, record),
                  repository.select(owner.attachment).storage_batch(root), external_project_session(root),
                  admitted(root, "rollback", request)):
                approval = _restore_approval(stage, record, session, request, current)
                result = rollback_managed(root, request, service.backend, approved_review=approval)
                if result["status"] == "complete":
                    journal = transaction_path(root, request["idempotency_key"])
                    write(journal, without_review_locations(read(journal)))
        if result["status"] != "complete" or not result["changed"]:
            if (result.get("error") or {}).get("reason_code") in {"comparison_candidate_changed", "comparison_compiler_changed"}:
                raise EngineError("project_file_native_review_changed", "The exact reviewed restore or its renderer changed. Review again.",
                                  action="review_again", mode="plan")
            raise EngineError("project_file_restore_not_saved", "The reviewed restore did not finish; no project file was replaced.")
        edited = observe_plot_head(root, owner=owner)
        target = RevisionToken.from_payload(request["expected_target_revision"])
        if not edited or RevisionToken.of(edited["document"]) != RevisionToken(
                current.plot_id, current.authority, current.revision + 1, current.scientific_hash, target.presentation_hash):
            raise EngineError("project_file_restore_not_saved", "The private restore did not reproduce the reviewed presentation.")
        generation = session.store.observe_members(projection=False).head["generation"]
        saved = publish_archive_edit(session, generation, edited["document"], locator, request, current)
        discard_native_review(review_id)
        return saved
