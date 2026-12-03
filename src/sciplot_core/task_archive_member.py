"""Prepare one existing scientific task for reviewed archive assembly, without saves."""

from typing import Any

from sciplot_core.dma_temperature_contract import DMA_TEMPERATURE_RULE_ID
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
from sciplot_core.plot_document.replicates import RULE as REPLICATE_RULE
from sciplot_core.project_lifecycle.project_file_append import _admit_project_figure
from sciplot_core.task_archive_source_review import review_evidence, review_kind, review_save_options
from sciplot_core.task_errors import TaskControlError
from sciplot_core.task_scientific_presentation import presentation_blocker, scientific_presentation
from sciplot_core.task_semantic_contract import archive_task_target
from sciplot_core.task_semantic_creation import accept_plan_response, build_managed_request, plan_source_state

REVIEWED_ARCHIVE_MEMBER_RULES = (
    "ordinary_xy", "dsc_curve", "ftir_spectrum", DMA_TEMPERATURE_RULE_ID, REPLICATE_RULE, BOUND_HEATMAP_RULE,
)


def _rule(request: dict[str, Any]) -> str | None:
    if "categorical" in request:
        return REPLICATE_RULE if request["categorical"].get("mode") != "given_values" else None
    if "heatmap" in request:
        return BOUND_HEATMAP_RULE
    return request["intent"].get("rule_id", "ordinary_xy") if "intent" in request else None


def _admit_ready(state: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
    rule = _rule(state["request"])
    if request["rule_id"] != rule:
        raise TaskControlError("group_archive_member_unsupported",
                               "Use an original grouped-replicate measurement, not a different categorical mode.")
    typed = _admit_project_figure(request, **review_save_options(state))
    sources = [{key: source[key] for key in ("source_id", "path", "sha256", "table_selection") if key in source}
               for source in typed["data_binding"]["data_sources"]]
    evidence: dict[str, Any] = {"rule_id": rule, "sources": sources,
                                "presentation": state.get("scientific_presentation")}
    if kind := review_kind(state["request"]):
        evidence["source_review"], _ = review_evidence(state, kind)
    return {"status": "ready", "request": typed, "evidence": evidence}


def prepare_group_item(state: dict[str, Any], response: dict[str, Any] | None = None) -> dict[str, Any]:
    """Reuse singular source preparation/questions; the group alone owns visual review and commit."""
    request = state["request"]
    rule = _rule(request)
    if not archive_task_target(request) or rule not in REVIEWED_ARCHIVE_MEMBER_RULES:
        raise TaskControlError("group_archive_member_unsupported",
                               "Choose an original XY, DSC, FTIR, DMA, grouped-replicate or bound heatmap figure.")
    if response is not None and "question" not in state:
        raise TaskControlError("stale_task_question", "This group item has no pending scientific choice.")
    if rule == REPLICATE_RULE:
        from sciplot_core.task_categorical_creation import accept_categorical_response, plan_categorical_task

        if response is not None:
            accept_categorical_response(state, response)
        prepared = plan_categorical_task(state)
    elif rule == BOUND_HEATMAP_RULE:
        from sciplot_core.task_bound_heatmap import build_archive_request

        prepared = build_archive_request(state)
    else:
        state.setdefault("intent_revision", 1)
        effective = scientific_presentation(request)
        if blocker := presentation_blocker(request, effective):
            err = TaskControlError(blocker["reason_code"], blocker["message"])
            err.issues = blocker["issues"]
            raise err
        state["scientific_presentation"] = effective
        if "semantic_plan" not in state:
            plan_source_state(state)
        if response is not None:
            accept_plan_response(state, response)
        prepared = build_managed_request(state) if state.get("semantic_plan_confirmed") else None
    if prepared is None:
        return {"status": "needs_input", "question": state["question"]}
    state.pop("question", None)
    ready = _admit_ready(state, prepared)
    state.update(status="running", phase="awaiting_archive_group", managed_request=ready["request"])
    return ready
