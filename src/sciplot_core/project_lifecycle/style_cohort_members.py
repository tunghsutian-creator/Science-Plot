"""Member admission and native review for the atomic style-only archive operation."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

from sciplot_core.plot_document import seal_document
from sciplot_core.plot_document.requests import PatchRequest
from sciplot_core.plot_engine.current import require_current
from sciplot_core.plot_engine.current_unit_admission import prepare_current_update
from sciplot_core.plot_engine.managed_state import resolved_ir
from sciplot_core.plot_engine.typed_intent import compile_intent
from sciplot_core.project_store.runtime import project_runtime

from .archive_native_review import review_native_candidate, reviewed_comparison, without_review_locations
from .attached_repository import AttachedProjectRepository
from .context import digest, project_query, repository_scope, transaction_path
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession
from .repository_router import ComposedProjectRepository
from .project_file_style_recipe import resolve_style_recipe
from .project_file_catalog import saved_project_file_figure
from .style_cohort_contract import STYLES

if TYPE_CHECKING:
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_engine.service import PlotService


class Member(NamedTuple):
    owner: AttachedProjectRepository
    proposal: dict[str, Any]
    intent: dict[str, Any]
    before_ir: dict[str, Any] | None
    after_ir: dict[str, Any] | None
    patch: PatchRequest | None


@contextmanager
def _selected_member(session: ProjectFileSession, service: "PlotService",
                     owner: AttachedProjectRepository) -> Iterator[AttachedProjectRepository]:
    repository = service.repository
    if not isinstance(repository, ComposedProjectRepository):
        raise EngineError("project_file_style_cohort_invalid", "Style cohorts require the managed archive repository.")
    with project_runtime(session.store), repository_scope(repository, capabilities=service.capabilities):
        yield repository.select(owner.attachment)


def admit_member(session: ProjectFileSession, service: "PlotService", entries: list[dict[str, Any]],
                 target: dict[str, Any], recipe: dict[str, Any] | None, key: str) -> Member:
    token = RevisionToken.from_payload(target["revision_token"])
    owner, head = saved_project_file_figure(session, token.plot_id, exact_plot_id=True, entries=entries,
                                           logical=True, envelope=True)
    before = head["document"]
    if RevisionToken.of(before) != token:
        raise EngineError("document_revision_conflict", "A selected style target is no longer at the reviewed revision.",
                          plot_id=token.plot_id)
    with _selected_member(session, service, owner):
        return _prepare_member(owner, before, head["binding"], token, target, recipe, key, service)


def _prepare_member(owner: AttachedProjectRepository, before: dict[str, Any], binding: dict[str, Any],
                    token: RevisionToken, target: dict[str, Any], recipe: dict[str, Any] | None, key: str,
                    service: "PlotService") -> Member:
    root = owner.attachment.root
    with project_query(root):
        if (pending := owner.active(root)) and pending["phase"] not in {"complete", "rejected"}:
            raise EngineError("document_transaction_pending", "Finish the pending edit before applying group styles.",
                              plot_id=token.plot_id)
        if recipe is None:
            matching = {"matches": [], "skipped": [], "edits": target["edits"]}
        else:
            matching = resolve_style_recipe(before, recipe, selection=target.get("pairs"), unmatched=target["unmatched"])
            if any(edit["property"] not in STYLES for edit in matching["edits"]):
                raise EngineError("project_file_style_cohort_invalid", "Only measured line and point style fields belong to a donor recipe.")
        edits = matching["edits"]
        intent = {"mode": "apply", "plot_id": token.plot_id, "base_revision": token.revision,
                  "idempotency_key": "style-cohort:" + digest([key, token.plot_id]), "edits": edits}
        visible_changes = []
        patch = None
        if edits:
            patch, typed = compile_intent(before, intent, reviewed_categorical=recipe is None, categorical_root=root)
            if typed["status"] == "no_change":
                edits = intent["edits"] = []
                patch = None
        if patch is not None:
            visible_changes = [{**edit, "before": proof["before"]}
                               for edit, proof in zip(edits, typed["edits"], strict=True)]
            updated, changes, _, scientific = prepare_current_update(root, before, patch)
            if not changes or scientific or updated["scientific_hash"] != token.scientific_hash:
                raise EngineError("project_file_style_cohort_science", "The style candidate must change only the intended presentation.")
            require_current(service.backend, binding, input_document=before)
            after = seal_document({**updated, "revision": token.revision + 1})
            before_ir, after_ir = resolved_ir(root, before), resolved_ir(root, after)
        else:
            after, before_ir, after_ir = before, None, None
    return Member(owner, {"plot_id": token.plot_id, "old_revision": token.to_payload(),
                          "new_revision": RevisionToken.of(after).to_payload(),
                          "matched": matching["matches"], "unmatched": matching["skipped"], "changes": visible_changes},
                  intent, before_ir, after_ir, patch)


def native_images(member: Member, compiler: "ManagedVeuszCompiler", retained: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    if member.before_ir is None or member.after_ir is None:
        raise EngineError("project_file_style_cohort_no_change", "This target has no changed presentation to review.")
    return (review_native_candidate(member.before_ir, compiler=compiler),
            review_native_candidate(member.after_ir, compiler=compiler, directory=retained))


def review_identity(member: Member, images: tuple[dict[str, Any], dict[str, Any]]) -> dict[str, Any]:
    def pin(image: dict[str, Any]) -> dict[str, Any]:
        return {**image["review"], "png_sha256": image["preview"]["sha256"]}

    return {"plot_id": member.proposal["plot_id"], "proposal_sha256": digest(member.proposal),
            "before": pin(images[0]), "after": pin(images[1])}


def prepare_member_write(service: "PlotService", session: ProjectFileSession, member: Member,
                         snapshot: dict[str, Any], review: dict[str, Any], *,
                         asset_directory: Path, assets: dict[str, Any], review_id: str,
                         ) -> tuple[dict[str, bytes | None], dict[str, str | None], set[str]]:
    """Run the original canonical edit and audit into a private nonpublishing overlay."""
    before, after = member.proposal["old_revision"], member.proposal["new_revision"]
    assert member.before_ir is not None and member.after_ir is not None and member.patch is not None
    if (review["proposal_sha256"] != digest(member.proposal) or
            review["before"]["ir_hash"] != member.before_ir["ir_hash"] or review["after"]["ir_hash"] != member.after_ir["ir_hash"]
            or review["before"]["compiler_identity"] != review["after"]["compiler_identity"]):
        raise EngineError("project_file_style_cohort_approval_changed", "A target no longer produces its approved style candidate.")
    proof = {"presentation_hash": after["presentation_hash"],
             **{key: value for key, value in review["after"].items() if key != "png_sha256"}}
    comparison = reviewed_comparison(asset_directory, assets, baseline=before, review=proof, operation_id=review_id)
    with _selected_member(session, service, member.owner) as private:
        root = private.attachment.root
        with private.prepare_existing_member(snapshot) as batch:
            result = service._apply_intent(root, member.intent, defer_export=True, comparison=comparison,
                                           prepared=member.patch, read_window=session.store._validation_window)
            if result["status"] != "complete":
                native_error = (result.get("error") or {}).get("reason_code")
                if native_error in {"comparison_candidate_changed", "comparison_compiler_changed", "comparison_candidate_unavailable"}:
                    raise EngineError("project_file_style_cohort_review_unavailable",
                                      "The exact native candidate could not be adopted. Review again.",
                                      action="review_again", plot_id=before["plot_id"], native_error=native_error)
                raise EngineError("project_file_style_cohort_not_saved", "A private candidate did not complete; no figure was saved.",
                                  plot_id=before["plot_id"], native_error=native_error)
            with session.store._validation_window():
                if RevisionToken.of(private.load_head(root)["document"]).to_payload() != after:
                    raise EngineError("project_file_style_cohort_not_saved", "A private candidate did not produce its reviewed revision.",
                                      plot_id=before["plot_id"])
                path = transaction_path(root, member.intent["idempotency_key"])
                journal = private.read(path)
                if journal["review"]["preview"]["sha256"] != review["after"]["png_sha256"]:
                    raise EngineError("project_file_style_cohort_approval_changed", "The native candidate image changed before save.",
                                      plot_id=before["plot_id"])
            # The already completed journal retains its proof, without live staged paths.
            private.write(path, without_review_locations(journal))
            private.runtime_path(root / "export-cache.json").unlink(missing_ok=True)
            return dict(batch.writes), dict(batch.reads), set(batch.directories)
