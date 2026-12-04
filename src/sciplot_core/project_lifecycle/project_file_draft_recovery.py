"""Compare an unsaved editor draft against exact saved revisions, without writing."""

from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_document.ftir_stack import ftir_stack_layers
from sciplot_core.plot_engine.categorical_intent import CATEGORICAL_EDIT
from sciplot_core.plot_engine.legend_intent import LEGEND_PROPERTIES, ordinary_line_review
from sciplot_core.plot_engine.measured_curve_style import specialized_style_review
from sciplot_core.plot_engine.scalar_color import SCALAR_COLOR_RANGE
from sciplot_core.plot_engine.typed_intent import LINE_STYLE_PROPERTIES, compile_intent, intent_edits, validate_intent
from sciplot_core.plot_ir.figure_document import figure_spec

from .archive_native_review import hold_native_review, read_review_preview, verify_review_assets
from .attached_repository import AttachedProjectRepository
from .context import repository_scope
from .contracts import RevisionToken
from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_metadata import _path
from .project_file_intent_receipt import _edit_guards, _published_intent, _receipt, _require_project
from .project_file_intent_delivery import inspect_intent_delivery
from .project_file_catalog import (
    observe_project_file_revision, project_file_read_session, saved_project_file_figure,
)
from .project_file_summary import PROJECT_FILE_EDIT_PROPERTIES


if TYPE_CHECKING:
    from .application import ProjectApplication


def _request(token: RevisionToken, key: str, edits: list[dict[str, Any]]) -> dict[str, Any]:
    body = edits[0] if len(edits) == 1 else {"edits": edits}
    return validate_intent({"mode": "plan", "plot_id": token.plot_id, "base_revision": token.revision,
                            "idempotency_key": key, **body}, standalone=True)


def compile_recovery_intent(owner: AttachedProjectRepository, document: dict[str, Any],
             request: dict[str, Any], properties: set[str]):
    options: dict[str, Any] = {
        "reviewed_ordinary_appearance": ordinary_line_review(document, properties),
        "reviewed_specialized_style": specialized_style_review(document, properties),
        "reviewed_ftir_stack": bool(properties.intersection(LINE_STYLE_PROPERTIES)
                                    and ftir_stack_layers(document, figure_spec(document))),
        "reviewed_scalar_color": SCALAR_COLOR_RANGE in properties,
    }
    categorical = CATEGORICAL_EDIT in properties
    if categorical:
        options.update(reviewed_categorical=True, categorical_root=owner.attachment.root)
    with (repository_scope(owner) if categorical else nullcontext()):
        return compile_intent(document, request, **options)


def _compile(owner, document, request, properties):
    _, plan = compile_recovery_intent(owner, document, request, properties)
    return plan["edits"] if "edits" in plan else [plan]


def _context(plan: dict[str, Any]) -> Any:
    context = plan["target_context"]
    if plan["property"] in LEGEND_PROPERTIES:
        # Column and location changes are independent, but a different member
        # set is a different legend. An order edit is compared as its own value.
        return frozenset(layer["id"] for layer in context["legend"]["layers"])
    if plan["property"] == "series.visible":
        return context["view_id"]
    if plan["property"] == "scale.domain":
        return {key: context[key] for key in ("dimension", "quantity", "unit", "direction")}
    return context


def _selected(tree: dict[str, Any], selection: dict[str, Any]) -> dict[str, Any]:
    """Categorical intent is a sparse nested edit; compare only requested fields."""
    return {key: _selected(tree[key], value) if isinstance(value, dict) else tree[key]
            for key, value in selection.items()}


def _remaining(before: Any, current: Any, proposed: Any) -> tuple[str, Any]:
    if isinstance(proposed, dict) and isinstance(before, dict):
        statuses, rest = set(), {}
        for key, item in proposed.items():
            status, remaining = _remaining(before[key], current[key], item)
            statuses.add(status)
            if status == "ready":
                rest[key] = remaining
        if "conflict" in statuses:
            return "conflict", None
        if "ready" in statuses:
            return "ready", rest
        if "already_present" in statuses:
            return "already_present", None
        return "unchanged", None
    if before == proposed:
        return "unchanged", None
    if current == proposed:
        return "already_present", None
    if current != before:
        return "conflict", None
    return "ready", proposed


def prepare_draft_recovery(
    path: Path, *, baseline_session: ProjectFileSession | None, baseline_token: RevisionToken | dict[str, Any],
    edits: list[dict[str, Any]], current_session: ProjectFileSession | None = None,
    reviewed_baseline: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """Prepare a fresh typed plan, never an approval or a retry of a sent edit.

    Pending/uncertain writes must use existing exact receipt recovery instead.
    A caller-supplied current session must still name the file at hand.
    """
    baseline = baseline_token if isinstance(baseline_token, RevisionToken) else RevisionToken.from_payload(baseline_token)
    key = uuid4().hex
    for edit in edits:
        if not isinstance(edit, dict) or set(edit) != {"property", "target_id", "value"}:
            raise EngineError("project_file_draft_invalid", "Choose a stable target ID and a literal draft value.")
    properties = {edit["property"] for edit in edits}
    if not edits or not properties <= PROJECT_FILE_EDIT_PROPERTIES:
        raise EngineError("project_file_draft_invalid", "Choose represented draft edits from this figure.")
    old_request = _request(baseline, reviewed_baseline[0] if reviewed_baseline else key, edits)
    with (nullcontext(current_session) if current_session is not None else project_file_read_session(path)) as fresh:
        result: dict[str, Any] = {"baseline_revision": baseline.to_payload(), "current_revision": None,
                                  "expected_project_id": fresh.project_id, "expected_generation": fresh.opened_generation,
                                  "comparisons": []}

        def conflict(reason: str) -> dict[str, Any]:
            return {**result, "status": "conflict", "reason": reason}

        if baseline_session is not None and fresh.project_id != baseline_session.project_id:
            return conflict("project_identity_changed")
        if fresh.path != _path(path) or not fresh.matches_path(path):
            return conflict("current_session_stale")
        try:
            owner, current = saved_project_file_figure(fresh, baseline.plot_id, exact_plot_id=True)
            token = RevisionToken.of(current)
            result["current_revision"] = token.to_payload()
            if token.scientific_hash != baseline.scientific_hash:
                return conflict("scientific_state_changed")
            retained = observe_project_file_revision(fresh, owner, current, expected_project_id=fresh.project_id,
                                                     expected_revision=baseline)
            if baseline_session is None:
                old_owner, old = owner, retained["document"]
            else:
                old_owner, old = saved_project_file_figure(baseline_session, baseline.plot_id, exact_plot_id=True)
                if RevisionToken.of(old) != baseline:
                    return conflict("baseline_not_exact")
        except EngineError as error:
            return conflict(error.reason_code)

        old_patch, prior_plan = compile_recovery_intent(old_owner, old, old_request, properties)
        if reviewed_baseline and old_patch.digest != reviewed_baseline[1]:
            return conflict("held_request_changed")
        old_plans = prior_plan["edits"] if "edits" in prior_plan else [prior_plan]
        try:
            new_plans = _compile(owner, current, _request(token, key, edits), properties)
        except (EngineError, DocumentError) as error:
            return conflict(error.reason_code)

        work = []
        for edit, prior, now in zip(edits, old_plans, new_plans, strict=True):
            prop = edit["property"]
            before, actual, proposed = prior["before"], now["before"], prior["after"]
            if prop == CATEGORICAL_EDIT:
                before, actual, proposed = (_selected(value, edit["value"]) for value in (before, actual, proposed))
                status, rest = _remaining(before, actual, proposed)
            elif before == proposed:
                status, rest = "unchanged", None
            elif actual == proposed:
                status, rest = "already_present", None
            elif actual == before:
                status, rest = "ready", edit["value"]
            else:
                status, rest = "conflict", None
            if _context(prior) != _context(now):
                status = "conflict"
            result["comparisons"].append({"property": prop, "target_id": prior["target"]["id"],
                                          "label": now["target"]["label"], "before": before, "current": actual,
                                          "proposed": proposed, "status": status})
            if status == "ready":
                work.append({**edit, "value": rest})
        if any(row["status"] == "conflict" for row in result["comparisons"]):
            return conflict("overlapping_or_changed_target")
        if not fresh.matches_path(path, exact=True):
            return conflict("current_session_stale")
        if not work:
            return {**result, "status": "no_change"}
        plan = _request(token, key, work)
        return {**result, "status": "ready", "plan_request": {
            **plan, "expected_project_id": fresh.project_id, "expected_revision": token.to_payload(),
        }}



def recover_native_intent(service: "ProjectApplication", path: Path, review_id: str) -> dict[str, Any]:
    """Compare a held native edit without reconstructing it from user/model values."""
    from .project_file_intent import _matches_typed_review, project_file_intent, seal_apply_request

    with hold_native_review(review_id) as (stage, record):
        command, scope = record.get("request"), record["scope"]
        if (not isinstance(command, dict) or scope["operation"] != "typed-intent"
                or canonical_json_sha256(command, allow_nan=False) != scope["command_sha256"]
                or command.get("mode") != "apply" or "delivery" in command
                or command.get("expected_project_id") != scope["project"]
                or command.get("expected_generation") != scope["generation"]):
            raise EngineError("project_file_draft_unrecoverable",
                              "This held review has no recoverable standalone display request. Reopen and plan again.",
                              action="inspect_project_file")
        project = command["expected_project_id"]
        baseline = RevisionToken.from_payload(command["expected_revision"])
        original = {"plot_id": baseline.plot_id, "base_revision": baseline.revision,
                    "idempotency_key": command["idempotency_key"]}
        with project_file_read_session(path) as fresh:
            _require_project(fresh, project)
            owner, current = saved_project_file_figure(fresh, baseline.plot_id, exact_plot_id=True)
            full_request = seal_apply_request({**command, "review": {**record["review"], "review_id": review_id}})
            journal_request = full_request.copy()
            _edit_guards(journal_request)
            saved = _published_intent(owner, journal_request, expected_revision=baseline)
            if saved is not None:
                locator = {**original, "project_file": str(fresh.path), "project_id": project}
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
            edits = []
            for edit in intent_edits(command):
                if "target_id" not in edit:
                    raise EngineError("project_file_draft_invalid",
                                      "This draft has no stable target identity. Reopen and plan again.")
                edits.append({key: edit[key] for key in ("property", "target_id", "value")})
            comparison = prepare_draft_recovery(path, baseline_session=None, baseline_token=baseline,
                                                edits=edits, current_session=fresh,
                                                reviewed_baseline=(original["idempotency_key"], record["patch_digest"]))
            plan = comparison.pop("plan_request", None)
            if plan is None:
                return {**comparison, "saved": False, "review_id": review_id}
            preview = project_file_intent(service, path, plan, preview_session=fresh, force_native_review=True)
            return {**preview, "recovered_review_id": review_id, "recovery": comparison}
