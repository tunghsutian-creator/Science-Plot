"""Compile exact sealed original selections through the existing scientific owner."""
from pathlib import Path
from typing import Any

from sciplot_core.dma_temperature_contract import DMA_TEMPERATURE_RULE_ID
from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed
from sciplot_core.task_semantic_contract import validate_intent
from sciplot_core.source_tables.read_session import table_read_session

from .context import digest
from .errors import EngineError

_SOURCE = {"source_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"}, "sha256": DIGEST}
_BLOCK = {"table_id": {"type": "string", "pattern": "^table:[0-9]+$"},
          "block_id": {"type": "string", "pattern": "^block:[0-9]+$"}}
_COLUMN = {"type": "integer", "minimum": 0}
_KEY = {"type": "string", "minLength": 1, "maxLength": 128}
_UNIT = {"type": "string", "minLength": 1, "maxLength": 64}


def legacy_archived_append_schema() -> dict[str, Any]:
    coordinate = closed({"column_index": _COLUMN,
                         "quantity": {"type": "string", "minLength": 1, "maxLength": 128},
                         "unit": {"type": "string", "maxLength": 64},
                         "source_unit": _UNIT}, ["column_index", "quantity"])
    return closed({"idempotency_key": _KEY, "archived_source": closed({**_SOURCE, **_BLOCK}),
                   "x": coordinate, "y": coordinate})


def named_archived_append_schema() -> dict[str, Any]:
    fields = {"idempotency_key": _KEY, "archived_source": closed(_SOURCE), "expected_project_id": IDENTIFIER,
              "mode": {"enum": ["plan", "apply", "lookup"]}, "approval_id": DIGEST,
              "rule_id": {"enum": ["dsc_curve", "ftir_spectrum", DMA_TEMPERATURE_RULE_ID]},
              "curve_display": {"const": "stacked_offset"},
              "blocks": {"type": "array", "minItems": 1, "maxItems": 32, "uniqueItems": True,
                         "items": closed({**_BLOCK, "x_column_index": _COLUMN, "y_column_index": _COLUMN})},
              "x": closed({"quantity": {"enum": ["temperature", "wavenumber"]}, "unit": _UNIT,
                           "direction": {"enum": ["ascending", "descending"]}}, ["quantity"]),
              "y": closed({"quantity": {"enum": ["heat_flow", "absorbance", "transmittance", "storage_modulus"]},
                           "unit": _UNIT}, ["quantity"])}
    return {**closed(fields, [key for key in fields if key not in {"approval_id", "curve_display"}]), "allOf": [
        {"if": {"required": ["curve_display"]}, "then": {"properties": {
            "rule_id": {"const": "ftir_spectrum"}, "blocks": {"minItems": 2}}}},
        {"if": {"properties": {"mode": {"const": "plan"}}},
         "then": {"not": {"required": ["approval_id"]}}, "else": {"required": ["approval_id"]}},
        {"if": {"properties": {"rule_id": {"const": "ftir_spectrum"}}}, "then": {"properties": {
            "x": {"properties": {"quantity": {"const": "wavenumber"}, "direction": {"const": "descending"}},
                  "required": ["direction"]},
            "y": {"properties": {"quantity": {"enum": ["absorbance", "transmittance"]}}}}},
         "else": {"properties": {"x": {"properties": {"quantity": {"const": "temperature"}}},
                                 "y": {"properties": {"quantity": {"enum": ["heat_flow", "storage_modulus"]}}}}}},
        {"if": {"properties": {"rule_id": {"const": "dsc_curve"}}},
         "then": {"properties": {"y": {"properties": {"quantity": {"const": "heat_flow"}}}}}},
        {"if": {"properties": {"rule_id": {"const": DMA_TEMPERATURE_RULE_ID}}},
         "then": {"properties": {"x": {"properties": {"unit": {"enum": ["C", "°C"]}}},
                                 "y": {"properties": {"quantity": {"const": "storage_modulus"}, "unit": {"const": "MPa"}}}}}},
    ]}


def archived_append_schema() -> dict[str, Any]:
    return {"oneOf": [legacy_archived_append_schema(), named_archived_append_schema()]}


def _managed(request: dict[str, Any], intent: dict[str, Any], plan: dict[str, Any], read_path: Path) -> dict[str, Any]:
    from sciplot_core.task_semantic_figure import build_request

    # A stable project-local receipt label, not a scratch or host path.
    state = {"request": {"intent": intent}, "semantic_plan": plan, "intent_revision": 1,
             "creation_admission": {"route": "managed_plot"},
             "task_dir": "project-file-archived-append:" + request["idempotency_key"]}
    if request.get("curve_display") == "stacked_offset":
        from sciplot_core.task_archive_source_review import ftir_stack_rendering

        state["plan_confirmation"] = ftir_stack_rendering(plan)
    managed = build_request(state, read_path=read_path)
    provenance = managed["data_binding"]["provenance"]["semantic_task"]
    provenance["archived_source"] = dict(request["archived_source"])
    provenance["archived_append_request_sha256"] = digest(request)
    return managed


def compile_archived_append(request: dict[str, Any], *, literal: Path, read_path: Path) -> dict[str, Any]:
    from sciplot_core.task_semantic_plan import prepare_plan

    source = request["archived_source"]
    intent = validate_intent({"rule_id": "ordinary_xy",
        "selection": {"blocks": [{"source_id": "source:0", "table_id": source["table_id"], "block_id": source["block_id"]}]},
        **{axis: {**{key: value for key, value in request[axis].items() if key != "column_index"},
                  "column_id": f"column:{request[axis]['column_index']}"} for axis in ("x", "y")}})
    with table_read_session():
        plan = prepare_plan([literal], intent, read_path=read_path)
        if plan["decisions"]:
            raise EngineError("project_file_append_archived_choice_required",
                              "Resolve the remaining scientific choices before appending this archived source.",
                              decisions=plan["decisions"])
        managed = _managed(request, intent, plan, read_path)
    if managed["rule_id"] != "ordinary_xy" or len(managed["data_binding"]["data_sources"]) != 1:
        raise EngineError("project_file_append_unsupported", "Choose one physical ordinary XY source block.")
    return managed


def named_archived_selection(request: dict[str, Any], *, literal: Path, read_path: Path,
                             generation: str) -> dict[str, Any]:
    """Review exact physical coordinate pairs without writing or calling native rendering."""
    from sciplot_core.task_semantic_plan import prepare_verified_curve_plan

    selectors = request["blocks"]
    pairs = {(item["table_id"], item["block_id"]):
             {role: item[role + "_column_index"] for role in ("x", "y")} for item in selectors}
    if len(pairs) != len(selectors) or len({table for table, _ in pairs}) != 1 or any(
            pair["x"] == pair["y"] for pair in pairs.values()):
        raise EngineError("project_file_archived_named_pairs_invalid",
                          "Select one worksheet with distinct original X and Y columns for each unique block.")
    intent = validate_intent({"rule_id": request["rule_id"], "x": request["x"], "y": request["y"],
        "selection": {"blocks": [{"source_id": "source:0", "table_id": table, "block_id": block} for table, block in pairs]}})
    with table_read_session():
        stack = request.get("curve_display") == "stacked_offset"
        if stack:
            from sciplot_core.task_ftir_stack import prepare_ftir_stack_plan

            plan = prepare_ftir_stack_plan(literal, intent, read_path=read_path)
            intent = plan["intent"]
        else:
            plan = prepare_verified_curve_plan(literal, intent, pairs=pairs, read_path=read_path)
        if plan["decisions"]:
            raise EngineError("project_file_append_archived_choice_required",
                              "Resolve the listed scientific choices before saving the named original.",
                              decisions=plan["decisions"])
        sources = plan["sources"]
        original = request["archived_source"]
        if len(sources) != 1 or sources[0]["sha256"] != original["sha256"]:
            raise EngineError("project_file_source_changed", "The exact sealed original changed during preparation.")
        evidence = {(item["table_id"], item["block_id"]): item for item in plan["selection"]["available"]}
        blocks = []
        for binding in plan["resolved_bindings"]:
            table, block = binding["table_id"], binding["block_id"]
            original_block = evidence[(table, block)]
            coords = binding["coordinates"]
            if any(coords[role]["observed_quantity"] != intent[role]["quantity"] for role in ("x", "y")):
                raise EngineError("project_file_archived_named_quantity_unproved",
                                  "Select columns with recorded scientific quantities, not just compatible units.")
            blocks.append({"table_id": table, "block_id": block, "sample": original_block.get("sample"),
                           "data_start_row": original_block["data_start_row"], "data_end_row": original_block["data_end_row"],
                           "coordinates": {role: {field: values[field] for field in
                               ("column_index", "header", "quantity", "source_unit", "unit")}
                               for role, values in coords.items()}})
        if stack:
            stack_records = {(item["table_id"], item["block_id"]): item for item in plan["ftir_stack"]["selected"]}
            if stack_records.keys() != pairs.keys() or any(
                pairs[key] != {axis: record[axis + "_column_index"] for axis in ("x", "y")}
                for key, record in stack_records.items()
            ):
                raise EngineError("project_file_archived_named_pairs_invalid", "Review the exact original FTIR pair in each selected block.")
            for block in blocks:
                record = stack_records[(block["table_id"], block["block_id"])]
                block.update(physical_row_count=record["point_count"], finite_pair_count=record["finite_point_count"],
                             missing_pair_count=len(record["missing_row_indices"]),
                             missing_row_indices=record["missing_row_indices"])
        if intent["rule_id"] == DMA_TEMPERATURE_RULE_ID:
            from sciplot_core.task_dma_archive_review import dma_block_records

            blocks = dma_block_records(plan)
        base = {key: value for key, value in request.items() if key not in {"mode", "approval_id"}}
        apply = {**base, "mode": "apply", "approval_id": digest([generation, base, blocks])}
        if request["mode"] == "plan":
            return {"status": "needs_review", "rule_id": intent["rule_id"], "archived_source": original,
                    "blocks": blocks, "apply_request": apply, **({"curve_display": request["curve_display"]} if stack else {})}
        if request != apply:
            raise EngineError("project_file_archived_named_approval_changed",
                              "Review the exact selected science before applying; the approval no longer matches.")
        return _managed(apply, intent, plan, read_path)
