"""Publish one supported typed edit back to its explicit standalone project file."""

from contextlib import AbstractContextManager, ExitStack, closing, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.native_process import runtime_proof_scope
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_document.ftir_stack import ftir_stack_layers
from sciplot_core.plot_engine.categorical_intent import CATEGORICAL_EDIT, categorical_edit_targets
from sciplot_core.plot_engine.legend_intent import line_appearance, ordinary_line_review
from sciplot_core.plot_engine.measured_curve_style import LINE_STYLE_PROPERTIES, specialized_style_review
from sciplot_core.plot_engine.peak_intent import PEAK_EDIT
from sciplot_core.plot_engine.scalar_color import SCALAR_COLOR_RANGE
from sciplot_core.plot_engine.typed_intent import SCALE_DOMAIN, compile_intent, intent_edits, validate_intent
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_store.runtime import project_runtime

from .archive_native_review import (
    discard_native_review, hold_native_review, review_native_candidate,
    reviewed_comparison, stage_native_review, store_native_review, without_review_locations,
)
from .attached_repository import AttachedProjectRepository
from .context import project_query, repository_scope, transaction_path
from .contracts import RevisionToken
from .errors import EngineError
from .head_observation import observe_plot_head
from .project_file import ProjectFileSession
from .project_file_draft_recovery import compare_held_draft
from .project_file_intent_delivery import (
    inspect_intent_delivery, publish_intent_delivery, require_intent_delivery, stage_intent_delivery,
)
from .project_file_intent_receipt import (
    _edit_guards, _matches_typed_review, _published_intent, _receipt, _require_project, _typed_review_scope,
    held_apply_command, held_intent_receipt, publish_archive_edit, seal_apply_request,
    resume_project_file_intent as resume_project_file_intent,
)
from .project_file_peak_intent import peak_patch, peak_preview, peak_selection
from .project_file_catalog import project_file_read_session, saved_project_file_figure
from .project_file_summary import PROJECT_FILE_EDIT_PROPERTIES
from .repository_router import ComposedProjectRepository

if TYPE_CHECKING:
    from .application import ProjectApplication


def _typed_native_preview(service: "ProjectApplication", owner: AttachedProjectRepository,
                          session: ProjectFileSession, head: dict[str, Any], patch: Any, *,
                          viewport: bool, legibility: bool, compare_before: bool, apply: dict[str, Any]) -> dict[str, Any]:
    from sciplot_core.plot_document import seal_document
    from sciplot_core.plot_engine.current import require_current
    from sciplot_core.plot_engine.current_unit_admission import prepare_current_update
    from sciplot_core.plot_engine.content_store import resolve_document_content
    from sciplot_core.plot_ir import compile_document

    before = head["document"]
    root = owner.attachment.root
    with project_runtime(session.store), repository_scope(service.repository, capabilities=service.capabilities), project_query(root):
        with session.store._validation_window():
            candidate, changes, _, reexecute = prepare_current_update(root, before, patch)
            if not changes:
                return {"status": "no_change"}
            if reexecute or candidate["scientific_hash"] != before["scientific_hash"]:
                raise EngineError("plot_intent_scientific_change", "A reviewed display edit cannot change measured data or transform science.")
            # The sealed presentation-only pair uses the same exact observed
            # datasets. Keep both native device renderings independent.
            datasets = resolve_document_content(root, before)["scientific"]["provenance"]["datasets"]
        require_current(service.backend, head["binding"])
        candidate = seal_document({**candidate, "revision": before["revision"] + 1})
        ir = compile_document(candidate, datasets, capabilities=service.capabilities)
        before_ir = compile_document(before, datasets, capabilities=service.capabilities) if compare_before else None
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler

    with (stage_native_review() as stage, closing(ManagedVeuszCompiler()) as renderer,
          renderer.native_scope(), runtime_proof_scope()):
        prior = review_native_candidate(before_ir, compiler=renderer) if before_ir is not None else None
        native = review_native_candidate(ir, compiler=renderer, directory=stage)
        if prior is not None and prior["review"]["compiler_identity"] != native["review"]["compiler_identity"]:
            raise EngineError("project_file_native_review_changed", "The native renderer changed during review.")
        if not session.matches_path(session.path, exact=True):
            raise EngineError("project_file_save_conflict", "The project changed during native review. Reopen the current figure.")
        proof = {**native["review"], "presentation_hash": candidate["presentation_hash"]}
        ticket = store_native_review(stage, {"scope": _typed_review_scope(session, apply),
                                             "review": proof, "patch_digest": patch.digest, "request": apply,
                                             "assets": native["assets"], "archive_object": session.opened_review_object()})
    details: dict[str, Any] = ({"clipped_geometry": [warning for warning in ir["layout_qa"]["soft"]
                                    if warning["code"] == "geometry_outside_current_domain"]} if (viewport or legibility) else {})
    if prior is not None:
        def appearance(doc: dict[str, Any]) -> dict[str, Any]:
            if any(edit["property"] == CATEGORICAL_EDIT for edit in intent_edits(apply)):
                return categorical_edit_targets(doc, figure_spec(doc))
            return line_appearance(doc)
        details.update(before_preview=prior["preview"], appearance={"before": appearance(before),
                                                                   "after": appearance(candidate)})
    if apply.get("property") == SCALAR_COLOR_RANGE:
        grid = ir["scalar_grids"][apply["target_id"]]
        details["colorbar"] = {"label": grid["z_label"], "unit": grid["z_unit"], "range": grid["color_range"]}
    return {"status": "needs_review", "changes": changes, **details,
            "preview": native["preview"], "review": {**proof, "review_id": ticket}}


def _require_review_request(request: dict[str, Any], *, peak: bool, reviewed: bool) -> None:
    review_fields = {"expected_generation", "review"}
    if peak:
        if "review_id" in request.get("review", {}):
            raise EngineError("plot_intent_invalid", "Use the separate exact observed-peak review.")
        review_fields.add("peak_review_id")
    elif "peak_review_id" in request:
        raise EngineError("plot_intent_invalid", "This token belongs to an observed peak review.")
    delivery = "delivery" in request
    supplied_review = review_fields & request.keys()
    if supplied_review and not (reviewed and request["mode"] == "apply" or
                                (peak or delivery and request["mode"] == "apply")
                                and supplied_review == {"expected_generation"}):
        raise EngineError("plot_intent_invalid", "Use native review evidence only as returned in the approved request.")
    if request["mode"] == "apply" and ("edits" in request or reviewed or delivery):
        required = {"expected_project_id", "expected_revision", "plan_id"} | (review_fields if reviewed else set())
        if delivery:
            required.add("expected_generation")
        if not required <= request.keys():
            raise EngineError("plot_intent_plan_required", "Use the plan's complete reviewed apply_request.",
                              action="plot.intent", mode="plan")
        payload = {key: value for key, value in request.items() if key != "plan_id"}
        if request["plan_id"] != canonical_json_sha256(payload, allow_nan=False):
            raise EngineError("plot_intent_plan_changed", "The edit no longer matches that plan.",
                              action="plot.intent", mode="plan")
    elif "plan_id" in request:
        raise EngineError("plot_intent_invalid", "Use the plan ID only for its returned apply_request.")


def _accepted_private_document(owner: AttachedProjectRepository, before: dict[str, Any], *,
                               changed: bool, scientific_hash: str, locator: dict[str, Any]) -> dict[str, Any]:
    edited = observe_plot_head(owner.attachment.root, owner=owner)
    if (edited is None or edited["document"]["scientific_hash"] != scientific_hash
            or edited["document"]["revision"] != before["revision"] + changed):
        raise EngineError("project_file_edit_not_saved", "The private edit did not produce the expected revision.",
                          action="inspect_project_file", **locator)
    return edited["document"]


def project_file_intent(service: "ProjectApplication", path: Path, request: dict[str, Any], *,
                        preview_session: ProjectFileSession | None = None,
                        force_native_review: bool = False) -> dict[str, Any]:
    """Only the archive owner may acknowledge a saved edit, not its disposable Store."""
    request = validate_intent(request, standalone=True)
    if request["mode"] == "recover":
        return _recover_native_intent(service, path, request["review_id"])
    viewport = any(edit["property"] == SCALE_DOMAIN for edit in intent_edits(request))
    peak = request.get("property") == PEAK_EDIT
    scalar_color = request.get("property") == SCALAR_COLOR_RANGE
    possible_stack_style = any(edit["property"] in LINE_STYLE_PROPERTIES for edit in intent_edits(request))
    addressed_request = request.copy()
    delivery = request.get("delivery")
    expected_project_id, expected_revision = _edit_guards(request)
    categorical = any(edit["property"] == CATEGORICAL_EDIT for edit in intent_edits(request))
    if categorical and (expected_project_id is None or expected_revision is None):
        raise EngineError("plot_intent_categorical_project_required", "Choose the current project and figure revision before editing its categorical display.")
    if scalar_color and (expected_project_id is None or expected_revision is None):
        raise EngineError("plot_intent_scalar_color_project_required", "Choose the exact current project and full figure revision token.")
    if peak and (expected_project_id is None or expected_revision is None):
        raise EngineError("plot_intent_peak_project_required", "Choose the exact current project and full figure revision token.")
    if not peak and any(edit["property"] not in PROJECT_FILE_EDIT_PROPERTIES for edit in intent_edits(request)):
        raise EngineError("project_file_intent_unsupported",
                          "Choose an advertised axis/annotation label, scale, tick list, display name or curve style.",
                          action="inspect_project_file")
    # The editor may already hold a verified read for this exact file. A
    # preview is read-only; apply always opens an independent write baseline.
    selected: AbstractContextManager[ProjectFileSession]
    logical = False
    if (request["mode"] == "plan" and preview_session is not None
            and preview_session.path == path.expanduser().absolute() and preview_session.matches_path(path)):
        selected = nullcontext(preview_session)
    else:
        logical = (request["mode"] == "plan" and request.get("property") == "axis.label" and "target_id" in request
                   and expected_project_id is not None and expected_revision is not None)
        selected = project_file_read_session(path, logical=logical)
    with selected as session, ExitStack() as approved:
        _require_project(session, expected_project_id)
        # Check the index and its selected sealed envelope together; apply
        # still establishes its independent archive write baseline.
        read = session.archive_read_scope if logical else session.store._validation_window
        with read():
            owner, observed = saved_project_file_figure(session, request["plot_id"], exact_plot_id=True,
                                                        logical=logical, envelope=True)
        before = observed["document"]
        if categorical:
            approved.enter_context(repository_scope(owner, capabilities=service.capabilities))
        stack_style = possible_stack_style and bool(ftir_stack_layers(before, figure_spec(before)))
        properties = [edit["property"] for edit in intent_edits(request)]
        ordinary_review = ordinary_line_review(before, properties)
        specialized_review = specialized_style_review(before, properties)
        legibility = ordinary_review or specialized_review
        recovery_review = force_native_review or request.get("native_review", False)
        reviewed = viewport or peak or stack_style or scalar_color or legibility or recovery_review
        intent_options = {"reviewed_ftir_stack": True} if stack_style else {"reviewed_scalar_color": True} if scalar_color else {}
        if categorical:
            intent_options.update(reviewed_categorical=True, categorical_root=owner.attachment.root)
            reviewed = True
        if legibility:
            intent_options.update(reviewed_ordinary_appearance=ordinary_review, reviewed_specialized_style=specialized_review)
        if not (legibility or categorical):
            _require_review_request(addressed_request, peak=peak, reviewed=reviewed)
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
                return _receipt("already_saved", locator, published["document"], current_revision=before["revision"],
                                saved=True, **inspect_intent_delivery(session, published))

        if legibility or categorical:
            _require_review_request(addressed_request, peak=peak, reviewed=reviewed)

        current_revision = RevisionToken.of(before)
        if expected_revision is not None and current_revision != expected_revision:
            raise EngineError("document_revision_conflict", "Read the current revision before changing this plot.",
                              action="inspect_project_file", current_revision=before["revision"])

        if (peak or (reviewed or delivery is not None) and request["mode"] == "apply") and (
                request.get("expected_generation", session.opened_generation) != session.opened_generation):
            raise EngineError("project_file_save_conflict", "The project changed since the requested selection. Reopen it.")
        if delivery is not None:
            selected_output = require_intent_delivery(session, before, delivery)
            if request["mode"] == "apply" and selected_output != delivery:
                raise EngineError("plot_intent_plan_changed", "Use the exact selected folder from the approved plan.")
            delivery = selected_output
        if request["mode"] == "plan":
            if peak:
                patch = peak_patch(session, owner, before, request)
                plan = {"kind": "sciplot_plot_intent_plan", "version": 1, "property": PEAK_EDIT, "target_id": request["target_id"]}
            else:
                patch, plan = compile_intent(before, request, **intent_options)
            apply = {**request, "mode": "apply", "expected_project_id": session.project_id,
                     "expected_revision": current_revision.to_payload()}
            if delivery is not None:
                if plan["status"] == "no_change":
                    return {**plan, **locator, "saved": False}
                apply.update(delivery=delivery, expected_generation=session.opened_generation)
            if reviewed:
                if force_native_review:
                    apply["native_review"] = True
                apply["expected_generation"] = session.opened_generation
                review = (peak_preview(service, session, owner, before, request, patch)
                          if peak else _typed_native_preview(service, owner, session, observed, patch,
                                                             viewport=viewport, legibility=legibility or categorical,
                                                             compare_before=legibility or categorical or recovery_review,
                                                             apply=apply))
                if not session.matches_path(path, exact=force_native_review):
                    if ticket := review.get("review", {}).get("review_id"):
                        discard_native_review(ticket)
                    raise EngineError("project_file_save_conflict", "The project changed during native review. Reopen the current figure.")
                plan.update(review)
                if review["status"] == "no_change":
                    return {**plan, **locator, "saved": False}
                apply["review"] = review["review"]
                if peak:
                    apply["peak_review_id"] = review["peak_review_id"]
            if "edits" in request or reviewed or delivery is not None:
                apply = seal_apply_request(apply)
            return {**plan, **locator, "saved": False, "apply_request": apply}

        comparison = None
        ticket = None
        prepared = peak_patch(session, owner, before, request) if peak else None
        if reviewed and not peak:
            submitted = request["review"]
            ticket = submitted.get("review_id")
            if ticket is None:
                raise EngineError("project_file_native_review_unavailable",
                                  "This unfinished edit has no retained native review. Review it again.", action="review_again")
            stage, record = approved.enter_context(hold_native_review(ticket))
            proof = {key: value for key, value in submitted.items() if key != "review_id"}
            prepared, _ = compile_intent(before, request, **intent_options)
            if (not _matches_typed_review(session, path, addressed_request, record)
                    or record["review"] != proof or record["patch_digest"] != prepared.digest):
                raise EngineError("project_file_native_review_changed",
                                  "The exact reviewed project or edit no longer matches. Review it again.", action="review_again")
            comparison = reviewed_comparison(stage, record["assets"], baseline=current_revision.to_payload(),
                                             review=proof, operation_id=ticket)
        staged = None
        cache = owner.runtime_path(owner.attachment.root / "export-cache.json")
        had_cache = cache.exists()
        try:
            root = owner.attachment.root
            with ExitStack() as work:
                if peak:
                    assert prepared is not None
                    comparison = work.enter_context(peak_selection(session, request, current_revision, prepared))
                with session.store._validation_window():
                    work.enter_context(project_runtime(session.store))
                    repository = service.repository
                    private = None
                    if isinstance(repository, ComposedProjectRepository):
                        work.enter_context(repository_scope(repository, capabilities=service.capabilities))
                        private = repository.select(owner.attachment)
                        # Open the private overlay alongside the exact runtime
                        # selection. Close this check before native execution and
                        # the overlay's eventual blank-or-complete publication.
                        work.enter_context(private.storage_batch(root))
                if delivery is not None:
                    work.enter_context(getattr(service.backend, "edit_inspection_scope", nullcontext)())
                if ticket is not None:
                    work.enter_context(getattr(service.backend, "native_scope", nullcontext)())
                    work.enter_context(runtime_proof_scope())
                result = service._apply_intent(root, request, defer_export=True,
                                               comparison=comparison, prepared=prepared,
                                               read_window=session.store._validation_window,
                                               metadata_batch=private is not None)
                if result.get("status") != "complete":
                    error = result.get("error") or {}
                    if ticket is not None and error.get("reason_code") in {
                        "comparison_candidate_changed", "comparison_compiler_changed",
                    }:
                        raise EngineError("project_file_native_review_changed",
                                          "The approved native rendering no longer matches. Review it again.",
                                          action="review_again", native_error=error["reason_code"], **locator)
                    # Its diagnostic belongs to the disposable Store, but the
                    # failure and whether retry can help survive in the reply.
                    action = "retry_same_request" if error.get("action") == "retry_same_request" else "inspect_project_file"
                    raise EngineError("project_file_edit_not_saved", "The edit could not complete; no file was replaced.",
                                      action=action, **locator, **({"native_error": error["reason_code"],
                                                                  "stage": error["stage"]} if error else {}))
                journal_owner = private if private is not None else owner
                if delivery is not None:
                    if not result["changed"]:
                        raise EngineError("plot_intent_delivery_unchanged", "An unchanged edit has no combined approval.")
                    document = _accepted_private_document(journal_owner, before, changed=True,
                                                          scientific_hash=before["scientific_hash"], locator=locator)
                    cache.unlink(missing_ok=True)
                    staged = stage_intent_delivery(service, session, journal_owner, document, delivery, approved)
                if ticket is not None or staged is not None:
                    journal = transaction_path(root, request["idempotency_key"])
                    completed = journal_owner.read(journal)
                    if ticket is not None:
                        completed = without_review_locations(completed)
                    if staged is not None:
                        completed["selected_intent_delivery"] = staged.expected
                    journal_owner.write(journal, completed)
            with session.store._validation_window():
                if staged is None:
                    science = comparison["candidate_scientific_hash"] if peak and comparison is not None else before["scientific_hash"]
                    document = _accepted_private_document(owner, before, changed=bool(result["changed"]),
                                                          scientific_hash=science, locator=locator)
                    if result["changed"] or not had_cache:
                        # Preserve an existing cache on no-op, not an older
                        # derivative materialized by the disposable lease.
                        cache.unlink(missing_ok=True)
                generation = session.store.observe_members(projection=False).head["generation"]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if isinstance(exc, (DocumentError, EngineError)) and (
                exc.reason_code.startswith("plot_intent_") or exc.reason_code in {
                    "document_identity_conflict", "document_revision_conflict", "project_file_edit_not_saved",
                    "project_file_native_review_changed",
                }
            ):
                raise
            raise EngineError("project_file_edit_not_saved", "The edit could not complete; no file was replaced.",
                              action="inspect_project_file", **locator) from exc

        receipt = publish_archive_edit(session, generation, document, locator, request, current_revision)
        if staged is not None and delivery is not None:
            receipt["delivery"] = publish_intent_delivery(session, staged, delivery, document)
        if ticket is not None:
            approved.close()
            discard_native_review(ticket)
        return receipt


def _recover_native_intent(service: "ProjectApplication", path: Path, review_id: str) -> dict[str, Any]:
    """Replan only unresolved held edits, with the original review and current archive held throughout."""
    with hold_native_review(review_id) as (stage, record):
        command = held_apply_command(record)
        baseline = RevisionToken.from_payload(command["expected_revision"])
        with project_file_read_session(path) as fresh:
            receipt = held_intent_receipt(fresh, path, stage, record, review_id, command, baseline)
            if receipt is not None:
                return receipt
            comparison = compare_held_draft(path, fresh, command, baseline, record["patch_digest"])
            plan = comparison.pop("plan_request", None)
            if plan is None:
                return {**comparison, "saved": False, "review_id": review_id}
            preview = project_file_intent(service, path, plan, preview_session=fresh, force_native_review=True)
            return {**preview, "recovered_review_id": review_id, "recovery": comparison}
