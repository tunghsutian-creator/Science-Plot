"""Project the actual physical DMA rows into the existing source-plan review."""

from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.task_errors import TaskControlError

APPROVAL = "explicit_dma_archive_source_review"


def dma_block_records(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Expose bounded physical pair facts only; no raw arrays or new resolver."""
    blocks = {(source["path"], table["candidate_id"], block["block_id"]): (source["source_id"], block)
              for source in plan["sources"] for table in source["candidates"] for block in table["blocks"]}
    result = []
    for binding in plan.get("resolved_bindings", ()):
        key = (binding["source_path"], binding["table_id"], binding["block_id"])
        source_id, block = blocks[key]
        region = block["table_selection"]
        measured = block["dma_temperature_measurement"]
        result.append({"source_id": source_id, "table_id": key[1], "block_id": key[2],
                       "sample": block.get("sample"), "data_start_row": region["data_start_row"],
                       "data_end_row": region["data_end_row"], **measured,
                       "coordinates": {role: {field: coordinate[field] for field in
                           ("column_index", "header", "quantity", "source_unit", "unit")}
                           for role, coordinate in binding["coordinates"].items()}})
    return result


def dma_review_evidence(state: dict[str, Any]) -> dict[str, Any]:
    plan = state["semantic_plan"]
    if any(state["source_hashes"].get(source["path"]) != source["sha256"] for source in plan["sources"]):
        raise TaskControlError("source_changed", "The DMA review must match the exact original source bytes.")
    return {"kind": "sciplot_dma_archive_source_review", "request_sha256": canonical_json_sha256(state["request"]),
            "sources": [{key: source[key] for key in ("source_id", "name", "sha256")} for source in plan["sources"]],
            "blocks": dma_block_records(plan)}


def cancel_dma_review(state: dict[str, Any], response: dict[str, Any]) -> None:
    if (state["status"] != "needs_input" or set(response) != {"expected_question_id", "confirm_plan"}
            or response["expected_question_id"] != (state.get("question") or {}).get("question_id")):
        raise TaskControlError("stale_task_question", "Only the exact pending DMA source review can be cancelled.")
    state.update(status="cancelled", phase="finished")
    state.pop("question", None)
