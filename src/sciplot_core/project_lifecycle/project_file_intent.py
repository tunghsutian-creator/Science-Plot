"""Publish one supported typed edit back to its explicit standalone project file."""

from contextlib import AbstractContextManager, ExitStack, closing, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_document.ftir_stack import ftir_stack_layers
from sciplot_core.plot_engine.contracts import archive_intent_lookup_request, validate_resume
from sciplot_core.plot_engine.legend_intent import LEGEND_PROPERTIES, ordinary_line_view
from sciplot_core.plot_engine.peak_intent import PEAK_EDIT
from sciplot_core.plot_engine.scalar_color import SCALAR_COLOR_RANGE
from sciplot_core.plot_engine.typed_intent import LINE_STYLE_PROPERTIES, SCALE_DOMAIN, compile_intent, intent_edits, validate_intent
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_store.errors import ProjectConflict
from sciplot_core.project_store.runtime import project_runtime

from .archive_native_review import (
    archive_review_scope, discard_native_review, hold_native_review, review_native_candidate,
    reviewed_comparison, stage_native_review, store_native_review, without_review_locations,
)
from .attached_repository import AttachedProjectRepository
from .context import load_head, project_query, repository_scope, transaction_path
from .contracts import RevisionToken
from .errors import EngineError
from .head_observation import observe_plot_head
from .journal_identity import saved_command
from .project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from .project_file_peak_intent import peak_patch, peak_preview, peak_selection
from .project_file_summary import (
    PROJECT_FILE_EDIT_PROPERTIES,
    project_file_read_session,
    saved_project_file_figure,
)
from .repository_router import ComposedProjectRepository

if TYPE_CHECKING:
    from .application import ProjectApplication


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
        return document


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
            raise EngineError(
                "project_file_intent_unconfirmed",
                "This project file does not record the key as saved. This lookup did not repeat the edit.",
                action="retry_same_request", automatic_retry=False, **locator,
            )
        return _receipt("already_saved", locator, published, current_revision=before["revision"], saved=True)


def _typed_review_scope(session: ProjectFileSession, request: dict[str, Any]) -> dict[str, Any]:
    return archive_review_scope(session, "typed-intent", {
        key: value for key, value in request.items() if key not in {"review", "plan_id"}})


_LEGIBILITY_PROPERTIES = frozenset({"series.display_label", "series.visible", *LEGEND_PROPERTIES})


def _legibility_review(document: dict[str, Any], request: dict[str, Any]) -> bool:
    return (_LEGIBILITY_PROPERTIES.intersection(edit["property"] for edit in intent_edits(request))
            and ordinary_line_view(document, figure_spec(document)) is not None) or False


def _appearance(document: dict[str, Any]) -> dict[str, Any]:
    spec = figure_spec(document)
    view, = spec["views"]
    scales = {scale["id"]: scale for scale in spec["scales"]}
    return {"layers": [{"layer_id": layer["id"], "label": layer["label"], "visible": layer.get("visible", True)}
                       for layer in view["layers"]],
            "axes": {scales[axis["scale_id"]]["dimension"]: {"domain": scales[axis["scale_id"]]["domain"], "ticks": axis["ticks"]}
                     for axis in view["axes"]}}


def _typed_native_preview(service: "ProjectApplication", owner: AttachedProjectRepository,
                          session: ProjectFileSession, before: dict[str, Any], patch: Any, *,
                          viewport: bool, legibility: bool, apply: dict[str, Any]) -> dict[str, Any]:
    from sciplot_core.plot_document import seal_document
    from sciplot_core.plot_engine.current import require_current
    from sciplot_core.plot_engine.current_unit_admission import prepare_current_update
    from sciplot_core.plot_engine.managed_state import resolved_ir

    root = owner.attachment.root
    with project_runtime(session.store), repository_scope(service.repository, capabilities=service.capabilities), project_query(root):
        candidate, changes, _, reexecute = prepare_current_update(root, before, patch)
        if not changes:
            return {"status": "no_change"}
        if reexecute or candidate["scientific_hash"] != before["scientific_hash"]:
            raise EngineError("plot_intent_scientific_change", "A reviewed display edit cannot change measured data or transform science.")
        require_current(service.backend, load_head(root)["binding"])
        candidate = seal_document({**candidate, "revision": before["revision"] + 1})
        ir = resolved_ir(root, candidate)
        before_ir = resolved_ir(root, before) if legibility else None
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler

    with stage_native_review() as stage, closing(ManagedVeuszCompiler()) as renderer:
        prior = review_native_candidate(before_ir, compiler=renderer) if before_ir is not None else None
        native = review_native_candidate(ir, compiler=renderer, directory=stage)
        if prior is not None and prior["review"]["compiler_identity"] != native["review"]["compiler_identity"]:
            raise EngineError("project_file_native_review_changed", "The native renderer changed during review.")
        if not session.matches_path(session.path, exact=True):
            raise EngineError("project_file_save_conflict", "The project changed during native review. Reopen the current figure.")
        proof = {**native["review"], "presentation_hash": candidate["presentation_hash"]}
        ticket = store_native_review(stage, {"scope": _typed_review_scope(session, apply),
                                             "review": proof, "patch_digest": patch.digest,
                                             "assets": native["assets"]})
    details: dict[str, Any] = ({"clipped_geometry": [warning for warning in ir["layout_qa"]["soft"]
                                    if warning["code"] == "geometry_outside_current_domain"]} if (viewport or legibility) else {})
    if prior is not None:
        details.update(before_preview=prior["preview"], appearance={"before": _appearance(before),
                                                                   "after": _appearance(candidate)})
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
    supplied_review = review_fields & request.keys()
    if supplied_review and not (reviewed and request["mode"] == "apply" or
                                peak and supplied_review == {"expected_generation"}):
        raise EngineError("plot_intent_invalid", "Use native review evidence only as returned in the approved request.")
    if request["mode"] == "apply" and ("edits" in request or reviewed):
        required = {"expected_project_id", "expected_revision", "plan_id"} | (review_fields if reviewed else set())
        if not required <= request.keys():
            raise EngineError("plot_intent_plan_required", "Use the plan's complete reviewed apply_request.",
                              action="plot.intent", mode="plan")
        payload = {key: value for key, value in request.items() if key != "plan_id"}
        if request["plan_id"] != canonical_json_sha256(payload, allow_nan=False):
            raise EngineError("plot_intent_plan_changed", "The edit no longer matches that plan.",
                              action="plot.intent", mode="plan")
    elif "plan_id" in request:
        raise EngineError("plot_intent_invalid", "Only a reviewed native edit or edit batch uses a plan ID.")


def project_file_intent(service: "ProjectApplication", path: Path, request: dict[str, Any], *,
                        preview_session: ProjectFileSession | None = None) -> dict[str, Any]:
    """Only the archive owner may acknowledge a saved edit, not its disposable Store."""
    request = validate_intent(request, standalone=True)
    viewport = any(edit["property"] == SCALE_DOMAIN for edit in intent_edits(request))
    peak = request.get("property") == PEAK_EDIT
    scalar_color = request.get("property") == SCALAR_COLOR_RANGE
    possible_stack_style = any(edit["property"] in LINE_STYLE_PROPERTIES for edit in intent_edits(request))
    addressed_request = request.copy()
    expected_project_id, expected_revision = _edit_guards(request)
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
        owner, before = saved_project_file_figure(session, request["plot_id"], exact_plot_id=True, logical=logical)
        stack_style = possible_stack_style and bool(ftir_stack_layers(before, figure_spec(before)))
        legibility = _legibility_review(before, request)
        reviewed = viewport or peak or stack_style or scalar_color or legibility
        intent_options = {"reviewed_ftir_stack": True} if stack_style else {"reviewed_scalar_color": True} if scalar_color else {}
        if legibility:
            intent_options["reviewed_ordinary_appearance"] = True
        if not legibility:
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
                return _receipt("already_saved", locator, published, current_revision=before["revision"], saved=True)

        if legibility:
            _require_review_request(addressed_request, peak=peak, reviewed=reviewed)

        current_revision = RevisionToken.of(before)
        if expected_revision is not None and current_revision != expected_revision:
            raise EngineError("document_revision_conflict", "Read the current revision before changing this plot.",
                              action="inspect_project_file", current_revision=before["revision"])

        if (peak or reviewed and request["mode"] == "apply") and request.get("expected_generation", session.opened_generation) != session.opened_generation:
            raise EngineError("project_file_save_conflict", "The project changed since the requested selection. Reopen it.")
        if request["mode"] == "plan":
            if peak:
                patch = peak_patch(session, owner, before, request)
                plan = {"kind": "sciplot_plot_intent_plan", "version": 1, "property": PEAK_EDIT, "target_id": request["target_id"]}
            else:
                patch, plan = compile_intent(before, request, **intent_options)
            apply = {**request, "mode": "apply", "expected_project_id": session.project_id,
                     "expected_revision": current_revision.to_payload()}
            if reviewed:
                apply["expected_generation"] = session.opened_generation
                review = (peak_preview(service, session, owner, before, request, patch)
                          if peak else _typed_native_preview(service, owner, session, before, patch,
                                                             viewport=viewport, legibility=legibility, apply=apply))
                if peak and not session.matches_path(path):
                    raise EngineError("project_file_save_conflict", "The project changed during native review. Reopen the current figure.")
                plan.update(review)
                if review["status"] == "no_change":
                    return {**plan, **locator, "saved": False}
                apply["review"] = review["review"]
                if peak:
                    apply["peak_review_id"] = review["peak_review_id"]
            if "edits" in request or reviewed:
                apply["plan_id"] = canonical_json_sha256(apply, allow_nan=False)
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
            if (record["scope"] != _typed_review_scope(session, addressed_request)
                    or record["review"] != proof or record["patch_digest"] != prepared.digest):
                raise EngineError("project_file_native_review_changed",
                                  "The exact reviewed project or edit no longer matches. Review it again.", action="review_again")
            comparison = reviewed_comparison(stage, record["assets"], baseline=current_revision.to_payload(),
                                             review=proof, operation_id=ticket)
        cache = owner.runtime_path(owner.attachment.root / "export-cache.json")
        had_cache = cache.exists()
        try:
            root = owner.attachment.root
            with ExitStack() as work:
                if peak:
                    assert prepared is not None
                    comparison = work.enter_context(peak_selection(session, request, current_revision, prepared))
                work.enter_context(project_runtime(session.store))
                repository = service.repository
                private = None
                if isinstance(repository, ComposedProjectRepository):
                    work.enter_context(repository_scope(repository, capabilities=service.capabilities))
                    private = repository.select(owner.attachment)
                    # Existing stage records belong to this disposable edit.
                    # Only the complete result needs one Store publication;
                    # archive save still verifies and atomically replaces the file.
                    work.enter_context(private.storage_batch(root))
                result = service._apply_intent(root, request, defer_export=True,
                                               comparison=comparison, prepared=prepared)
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
                if ticket is not None:
                    journal_owner = private if private is not None else owner
                    journal = transaction_path(root, request["idempotency_key"])
                    completed = journal_owner.read(journal)
                    journal_owner.write(journal, without_review_locations(completed))
            edited = observe_plot_head(owner.attachment.root, owner=owner)
            expected_science = comparison["candidate_scientific_hash"] if peak and comparison is not None else before["scientific_hash"]
            if (edited is None or edited["document"]["scientific_hash"] != expected_science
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
                    "project_file_native_review_changed",
                }
            ):
                raise
            raise EngineError("project_file_edit_not_saved", "The edit could not complete; no file was replaced.",
                              action="inspect_project_file", **locator) from exc

        receipt = publish_archive_edit(session, generation, edited["document"], locator, request, current_revision)
        if ticket is not None:
            approved.close()
            discard_native_review(ticket)
        return receipt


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
