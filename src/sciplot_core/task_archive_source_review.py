"""Existing semantic question approval for measured standalone creation."""

from pathlib import Path
from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.task_dma_archive_review import APPROVAL as DMA_APPROVAL, cancel_dma_review, dma_review_evidence
from sciplot_core.task_errors import TaskControlError
from sciplot_core.task_scientific_presentation import is_ftir_stack_archive_request
from sciplot_core.task_semantic_contract import is_dma_archive_request


def review_kind(request: dict[str, Any]) -> str | None:
    if is_dma_archive_request(request):
        return "dma"
    return "ftir_stack" if is_ftir_stack_archive_request(request) else None


def ftir_stack_rendering(plan: dict[str, Any]) -> dict[str, Any]:
    return {name: plan["ftir_stack"][name] for name in ("display_stack", "show_y_ticks", "size_mm", "axis_labels")}


def review_evidence(state: dict[str, Any], kind: str) -> tuple[dict[str, Any], str]:
    if kind == "dma":
        return dma_review_evidence(state), "Review the measured DMA coordinate pairs, conversions and missing positions before saving."
    plan = state["semantic_plan"]
    source, = plan["sources"]
    if state["source_hashes"].get(source["path"]) != source["sha256"]:
        raise TaskControlError("source_changed", "The FTIR review must match the exact original source bytes.")
    return {"kind": "sciplot_ftir_stack_archive_source_review", "request_sha256": canonical_json_sha256(state["request"]),
            "sources": [{key: source[key] for key in ("source_id", "name", "sha256")}],
            **plan["ftir_stack"]}, "Review the measured FTIR pairs and missing positions. The display shifts separate curves without changing acquired values."


def _mode(kind: str | None) -> str:
    if kind == "dma":
        return DMA_APPROVAL
    return "explicit_ftir_stack_archive_source_review" if kind else "explicit_source_bound_answers"


def review_confirmation(state: dict[str, Any], response: dict[str, Any], kind: str | None) -> dict[str, Any]:
    return {"mode": _mode(kind), "question_id": response["expected_question_id"],
            **(ftir_stack_rendering(state["semantic_plan"]) if kind == "ftir_stack" else {})}


def review_save_options(state: dict[str, Any]) -> dict[str, bool]:
    kind = review_kind(state["request"])
    if not kind:
        return {}
    if state.get("plan_confirmation", {}).get("mode") != _mode(kind):
        name = "DMA" if kind == "dma" else "stacked FTIR"
        raise TaskControlError(kind + "_archive_review_required", f"Confirm the exact original {name} source review before writing.")
    return {"reviewed_" + kind: True}


def cancel_source_review(state: dict[str, Any], response: dict[str, Any], kind: str) -> None:
    if kind == "dma":
        cancel_dma_review(state, response)
        return
    if (state["status"] != "needs_input" or set(response) != {"expected_question_id", "confirm_plan"}
            or response["expected_question_id"] != (state.get("question") or {}).get("question_id")):
        raise TaskControlError("stale_task_question", "Only the exact pending FTIR source review can be cancelled.")
    state.update(status="cancelled", phase="finished")
    state.pop("question", None)


def prepare_archive_stack(path: Path, request: dict[str, Any]) -> dict[str, Any]:
    from sciplot_core.task_ftir_stack import prepare_ftir_stack_plan

    intent = request["intent"]
    if intent["y"]["quantity"] != "spectral_response":
        return prepare_ftir_stack_plan(path, intent)
    # The named shorthand requests no quantity override. The exact header and
    # unit of every original pair choose the supported response, not its values.
    if intent != {"rule_id": "ftir_spectrum", "x": {"quantity": "wavenumber"}, "y": {"quantity": "spectral_response"}}:
        raise TaskControlError("invalid_semantic_intent", "Specify the exact FTIR response before adding coordinate or block selectors.")
    plan = prepare_ftir_stack_plan(path, None)
    request["intent"] = plan["intent"]
    return plan
