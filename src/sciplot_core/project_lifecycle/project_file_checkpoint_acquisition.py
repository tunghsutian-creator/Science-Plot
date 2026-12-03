"""Reuse verified scientific source authoring within the enclosing archive review."""

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from sciplot_core.dma_temperature_contract import DMA_TEMPERATURE_RULE_ID
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
from sciplot_core.plot_document.schema import IDENTIFIER, closed

from .errors import EngineError
from .project_file_correction_inputs import ReplacementSource


def acquisition_operation_schema() -> dict[str, Any]:
    from sciplot_core.task_bound_heatmap import heatmap_request_schema
    from sciplot_core.task_semantic_contract import intent_schema

    anchor = {"kind": {"const": "new_acquisition"}, "source": {"type": "string", "pattern": "^/"},
              "figure_id": IDENTIFIER}
    dma = intent_schema()
    dma["properties"]["rule_id"] = {"const": DMA_TEMPERATURE_RULE_ID}
    dma["required"] = [*dma["required"], "rule_id"]
    heatmap = heatmap_request_schema()["properties"]["heatmap"]
    return {"oneOf": [
        closed({**anchor, "intent": dma}, [*anchor, "intent"]),
        closed({**anchor, "heatmap": heatmap}, [*anchor, "heatmap"]),
    ], "description": "Acquire one new, independent measured DMA temperature sweep or exact original XLSX scalar map; the compound review owns approval."}


@dataclass(frozen=True)
class PreparedAcquisition:
    request: dict[str, Any]
    evidence: dict[str, Any]


def prepare_checkpoint_acquisition(op: dict[str, Any], captured: ReplacementSource, *,
                                   key: str) -> PreparedAcquisition:
    """Prepare and attest exact captured measurements without saving or showing a standalone task."""
    from sciplot_core.plot_engine.contracts import validate_create
    from sciplot_core.task_bound_heatmap import prepare_bound_heatmap
    from sciplot_core.task_dma_archive_review import dma_review_evidence
    from sciplot_core.task_semantic_contract import validate_intent
    from sciplot_core.task_semantic_creation import build_managed_request
    from sciplot_core.task_semantic_plan import prepare_plan

    literal = captured.literal
    if (captured.archived or not literal.is_absolute() or literal.suffix.casefold() != ".xlsx"
            or str(literal) != op["source"]):
        raise EngineError("checkpoint_acquisition_original_required",
                          "Choose one newly captured original XLSX at the exact supplied location.")
    task = {"version": 1, "action": "create"}
    state: dict[str, Any] = {"task_dir": f"{key}:{op['figure_id']}", "request": task,
                             "source_hashes": {str(literal): captured.sha256}, "intent_revision": 1,
                             "creation_admission": {"route": "managed_plot"}}
    if "intent" in op:
        intent = validate_intent(op["intent"])
        if intent.get("rule_id") != DMA_TEMPERATURE_RULE_ID:
            raise EngineError("checkpoint_acquisition_unsupported", "Choose a measured DMA temperature sweep.")
        task.update(sources=[str(literal)], intent=intent)
        plan = prepare_plan([literal], intent, read_path=captured.read_path)
        if plan["decisions"]:
            raise EngineError("checkpoint_acquisition_selection_required",
                              "Bind the exact original measured DMA blocks or coordinates before review.",
                              decisions=plan["decisions"])
        state["semantic_plan"] = plan
        managed = build_managed_request(state, read_path=captured.read_path)
        evidence = dma_review_evidence(state)
        rule = DMA_TEMPERATURE_RULE_ID
    else:
        task.update(source=str(literal), heatmap=deepcopy(op["heatmap"]))
        managed, evidence = prepare_bound_heatmap(state, read_path=captured.read_path)
        rule = BOUND_HEATMAP_RULE
    managed = validate_create(managed)
    assert managed["rule_id"] == rule
    return PreparedAcquisition(managed, {"rule_id": rule, "physical_source": evidence})
