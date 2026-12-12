"""Prepare one existing scientific task for reviewed archive assembly, without saves."""

from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.dma_temperature_contract import DMA_TEMPERATURE_RULE_ID
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
from sciplot_core.plot_document.replicates import RULE as REPLICATE_RULE
from sciplot_core.project_lifecycle.project_file_append import _admit_project_figure
from sciplot_core.task_archive_source_review import (
    prepare_archive_stack, review_confirmation, review_evidence, review_kind, review_save_options,
)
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


def _shared_physical_curves(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Expose only the confirmed source selections used by the prepared child."""
    def fact(physical: dict[str, Any], columns: dict[str, Any]) -> dict[str, Any]:
        number = columns[physical["column_id"]]["numeric"]
        return {key: physical[key] for key in ("column_index", "header", "source_unit")} | {
            "finite_observation_count": number["point_count"]}

    candidates = {(source["path"], source["sha256"], table["candidate_id"]): table
                  for source in plan.get("sources", []) for table in source["candidates"]
                  if "shared_response_stripe" in table}
    result = []
    for binding in plan.get("resolved_bindings", []):
        table = candidates.get((binding["source_path"], binding["source_sha256"], binding["table_id"]))
        if table is None:
            continue
        stripe = table["shared_response_stripe"]
        columns = {column["column_id"]: column for column in table["columns"]}
        x, y = (binding["coordinates"][role] for role in ("x", "y"))
        if x["column_id"] != stripe["x_column_id"] or y["column_id"] not in stripe["labels"]:
            continue

        result.append({"sample": stripe["labels"][y["column_id"]], "source_sha256": binding["source_sha256"],
                       "table_selection": binding["table_selection"], "x": fact(x, columns),
                       "y": fact(y, columns)})
    return result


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
    if curves := _shared_physical_curves(state.get("semantic_plan") or {}):
        evidence["selected_physical_curves"] = curves
    if kind := review_kind(state["request"]):
        evidence["source_review"], _ = review_evidence(state, kind)
    return {"status": "ready", "request": typed, "evidence": evidence}


def _stack_choice(state: dict[str, Any]) -> None:
    from sciplot_core.task_semantic_selection import block_reference

    plan = state["semantic_plan"]
    options = [block_reference(row) for row in plan["selection"]["available"]]
    decision = {"field": "blocks", "options": options,
                "message": "Select at least two exact observed spectra; other blocks do not enter the stack."}
    question = state["question"]
    question.update(field="stacked_ftir_blocks", plan={**plan, "decisions": [decision]})
    question.pop("question_id")
    question["question_id"] = canonical_json_sha256(question)


def _accept_stack_blocks(state: dict[str, Any], response: dict[str, Any]) -> None:
    from pathlib import Path

    question = state["question"]
    if response.get("expected_question_id") != question["question_id"]:
        raise TaskControlError("stale_task_question", "Answer the exact current FTIR block question.")
    choices = response.get("choices")
    blocks = choices.get("blocks") if isinstance(choices, dict) else None
    options = question["plan"]["decisions"][0]["options"]
    if (set(response) != {"expected_question_id", "confirm_plan", "choices"} or response["confirm_plan"] is not True
            or not isinstance(blocks, list) or len(blocks) < 2 or set(choices) != {"blocks"}
            or [option for option in options if option in blocks] != blocks):
        raise TaskControlError("invalid_task_response", "Select at least two distinct advertised FTIR blocks in acquisition order.")
    request = state["request"]
    request["intent"] = {**request["intent"], "selection": {"blocks": blocks}}
    plan = prepare_archive_stack(Path(request["sources"][0]), request)
    state.update(semantic_plan=plan, semantic_choices={}, semantic_plan_confirmed=True)
    # Check the reduced stack is still on the approved physical original SHA.
    review_evidence(state, "ftir_stack")
    state["plan_confirmation"] = review_confirmation(state, response, "ftir_stack")
    state.pop("question")


def _plan_source(state: dict[str, Any]) -> None:
    try:
        plan_source_state(state)
        if (state["request"].get("choose_columns") and review_kind(state["request"]) == "ftir_stack"
                and "selection" not in state["request"]["intent"]):
            _stack_choice(state)
    except TaskControlError as exc:
        if exc.reason_code != "semantic_coordinate_mapping_required":
            raise
        decisions = []
        for issue in exc.issues:
            blocks = issue["source_blocks"]
            candidates = [{column["column_id"] for column in block["columns"]} for block in blocks]
            choices = sorted(set.intersection(*candidates)) if candidates else []
            if not choices:
                raise
            decisions.append({"field": issue["path"].rsplit("/", 1)[1] + "_column", "options": choices})
        if not decisions:
            raise
        question = {"field": "exact_coordinate_columns", "intent_revision": state["intent_revision"],
                    "plan": {"decisions": decisions}, "intent": state["request"]["intent"],
                    "source_hashes": state["source_hashes"], "evidence": exc.issues, "message": str(exc)}
        question["question_id"] = canonical_json_sha256(question)
        state.update(status="needs_input", phase="scientific_choice", question=question)


def _accept_columns(state: dict[str, Any], response: dict[str, Any]) -> None:
    question = state["question"]
    if response.get("expected_question_id") != question["question_id"]:
        raise TaskControlError("stale_task_question", "Answer the exact current original-column question.")
    choices = response.get("choices")
    advertised = {row["field"]: row["options"] for row in question["plan"]["decisions"]}
    if (set(response) != {"expected_question_id", "confirm_plan", "choices"}
            or response["confirm_plan"] is not True or not isinstance(choices, dict)
            or set(choices) != set(advertised)
            or any(choice not in advertised[key] for key, choice in choices.items())):
        raise TaskControlError("invalid_task_response", "Choose one advertised physical column ID for each unresolved coordinate.")
    intent = state["request"]["intent"]
    for key, choice in choices.items():
        role = key.removesuffix("_column")
        intent[role] = {**intent[role], "column_id": choice}
    state["intent_revision"] += 1
    state.pop("question")
    _plan_source(state)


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
        if response is not None:
            field = state["question"]["field"]
            if field == "exact_coordinate_columns":
                _accept_columns(state, response)
            elif field == "stacked_ftir_blocks":
                _accept_stack_blocks(state, response)
            else:
                accept_plan_response(state, response)
        elif "semantic_plan" not in state and "question" not in state:
            _plan_source(state)
        prepared = build_managed_request(state) if state.get("semantic_plan_confirmed") else None
    if prepared is None:
        return {"status": "needs_input", "question": state["question"]}
    state.pop("question", None)
    ready = _admit_ready(state, prepared)
    state.update(status="running", phase="awaiting_archive_group", managed_request=ready["request"])
    return ready
