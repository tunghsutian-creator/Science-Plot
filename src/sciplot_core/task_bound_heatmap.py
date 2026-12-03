"""Lower an explicit scalar table request into the existing standalone figure save."""

from copy import deepcopy
from math import isfinite
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.materials_rules.unit_formatting import format_unit_label
from sciplot_core.plot_document.bound_heatmap import (
    BOUND_HEATMAP_RULE, XYZ, heatmap_column_ids, heatmap_column_indices_schema, heatmap_table_selection_schema,
)
from sciplot_core.plot_document.schema import closed
from sciplot_core.task_errors import TaskControlError


def heatmap_request_schema() -> dict[str, Any]:
    from sciplot_core.plot_grammar.schema import PAIR, scalar_centres_schema

    target = {"type": "string", "minLength": 1}
    heatmap = closed({"table_selection": heatmap_table_selection_schema(),
                      "column_indices": heatmap_column_indices_schema(), "grid": {
                          **scalar_centres_schema(), "description": "Exact regular X and Y cell centers in source units."},
                      "color_range": {**PAIR, "description": "Finite increasing linear display range, in the original Z unit. When omitted, use the observed finite Z minimum and maximum."}},
                     ["table_selection", "column_indices", "grid"])
    schema = closed({"version": {"type": "integer", "const": 1}, "action": {"const": "create"},
                     "source": {**target, "description": "One original long-form CSV, TSV, or XLSX with a literal worksheet name."}, "heatmap": heatmap,
                     "project_file": target, "append_to": target, "expected_generation": target,
                     "task_dir": {**target, "deprecated": True}}, ["version", "action", "source", "heatmap"])
    schema["oneOf"] = [{"required": ["project_file"], "not": {"anyOf": [{"required": [field]}
                            for field in ("append_to", "expected_generation")]}},
                       {"required": ["append_to", "expected_generation"], "not": {"required": ["project_file"]}}]
    return schema


def validate_heatmap_request(request: dict[str, Any]) -> dict[str, Any]:
    error = next(Draft202012Validator(heatmap_request_schema()).iter_errors(request), None)
    if error is not None:
        raise TaskControlError("invalid_heatmap_request", error.message)
    for field in ("source", "project_file", "append_to", "expected_generation"):
        if field in request and not request[field].strip():
            raise TaskControlError("invalid_heatmap_request", f"{field} must be nonempty.")
    binding = request["heatmap"]
    try:
        finite = all(isfinite(value) for axis in binding["grid"].values() for value in axis)
        finite = finite and all(isfinite(value) for value in binding.get("color_range", []))
    except OverflowError:
        finite = False
    if not finite:
        raise TaskControlError("invalid_heatmap_request", "Grid centers and color limits must be finite.")
    return deepcopy(request)


def build_archive_request(state: dict[str, Any]) -> dict[str, Any]:
    request, _ = prepare_bound_heatmap(state)
    return request


def prepare_bound_heatmap(state: dict[str, Any], *, read_path: Path | None = None
                          ) -> tuple[dict[str, Any], dict[str, Any]]:
    from sciplot_core.plot_engine.bound_heatmap_source import resolve_bound_heatmap_source
    from sciplot_core.plot_grammar.domain_values import CURRENT_VIEW_V2
    from sciplot_core.plot_grammar.scalar_grids import scalar_grid_edges
    from sciplot_core.rendering_contract.registry import writer_binding
    from sciplot_core.source_tables.heatmap_tables import project_heatmap_grid
    from sciplot_core.task_semantic_axes import axis_spec

    request = state["request"]
    heatmap = request["heatmap"]
    source = {"source_id": "raw:scalar", "path": request["source"], "sha256": state["source_hashes"][request["source"]],
              "table_selection": heatmap["table_selection"]}
    indices = heatmap["column_indices"]
    physical = heatmap_column_ids(indices)
    try:
        dataset = resolve_bound_heatmap_source(source, indices, read_path=read_path)
        columns = {role: dataset["columns"][physical[role]] for role in XYZ}
        grid = project_heatmap_grid(heatmap["grid"]["x_values"], heatmap["grid"]["y_values"],
                                    {role: columns[role]["values"] for role in XYZ},
                                    original_rows=dataset["provenance"]["sources"][0]["rows"])
    except (OSError, ValueError) as exc:
        raise TaskControlError("heatmap_binding_invalid", str(exc)) from exc
    if any(not column["label"] for column in columns.values()):
        raise TaskControlError("heatmap_binding_invalid", "Bind an original header label for each of X, Y and Z.")
    color_range = heatmap.get("color_range", [grid["z_data_min"], grid["z_data_max"]])
    if not all(isfinite(value) for value in color_range) or color_range[0] >= color_range[1]:
        raise TaskControlError("heatmap_color_range_invalid", "Give two finite, increasing color limits in the source Z unit. A constant Z field needs explicit color limits.")

    scales, axes = [], []
    for role, side in (("x", "bottom"), ("y", "left")):
        values = grid[role + "_values"]
        low, high = scalar_grid_edges(values)
        label, unit = columns[role]["label"], columns[role]["unit"]
        formatted_unit = format_unit_label(unit)
        # The original column label and unit remain exact in the dataset.
        display_label = label
        if formatted_unit and not label.endswith(f"({formatted_unit})"):
            display_label += f" ({formatted_unit})"
        scale, axis = axis_spec(role, {"quantity": label, "label": display_label,
                                     "minimum": low, "maximum": high}, side, unit, values, {})
        scales.append(scale)
        axes.append(axis)
    layer_id = "layer:scalar"
    layer = {"id": layer_id, "dataset_id": source["source_id"], "mappings": physical,
             "mapping_semantics": {role: col["label"] for role, col in columns.items() if role != "z"},
             "x_scale": "scale:x", "y_scale": "scale:y", "z_order": 0, "style": {},
             "role": "measurement", "label": columns["z"]["label"], "legend": {"visible": False, "label": ""},
             "marks": [{"id": "mark:scalar", "type": "scalar_grid", "style": {},
                        "grid": {role + "_values": grid[role + "_values"] for role in ("x", "y")},
                        "color_range": color_range}]}
    figure = {"kind": "sciplot_figure_spec", "schema_version": 2, "id": "figure:main",
              "rendering_contract": writer_binding(), "domain_semantics": CURRENT_VIEW_V2, "scales": scales,
              "views": [{"id": "view:main", "panel_label": None, "style": {}, "axes": axes, "layers": [layer]}],
              "composition": {"kind": "single", "rows": 1, "columns": 1, "cells": [
                  {"view_id": "view:main", "row": 0, "column": 0, "row_span": 1, "column_span": 1}],
                  "column_weights": [1], "row_weights": [1], "resolve": []},
              "layout": {}, "theme": {"project": {}, "figure": {}}, "annotations": [], "guides": []}
    slot: dict[str, Any] = {"series_id": layer_id, "sample": Path(source["path"]).name}
    for role in ("x", "y"):
        slot[role] = {"source_id": source["source_id"], "column": columns[role]["label"], "column_index": indices[role]}
        slot[role + "_unit"] = columns[role]["unit"]
    managed = {"idempotency_key": "task:" + canonical_json_sha256([state["task_dir"], request]),
            "rule_id": BOUND_HEATMAP_RULE, "storage": "project_store_v2",
            "template_definition": {"kind": "sciplot_figure_template", "schema_version": 2,
                                    "template_id": BOUND_HEATMAP_RULE, "figure_spec": figure},
            "data_binding": {"kind": "sciplot_binding", "schema_version": 1, "template_id": BOUND_HEATMAP_RULE,
                             "data_sources": [source], "slots": {layer_id: slot}, "transforms": [], "guards": {},
                             "provenance": {BOUND_HEATMAP_RULE: {"column_indices": indices}}}}
    occupied = sum(row is not None for line in grid["source_rows"] for row in line)
    null_count = sum(value is None for value in columns["z"]["values"])
    evidence = {"source_sha256": source["sha256"], "table_selection": source["table_selection"],
                "coordinates": {role: {"column_index": indices[role], **{
                    key: columns[role][key] for key in ("label", "unit")}} for role in XYZ},
                "grid_shape": grid["grid_shape"], "finite_z": occupied - null_count,
                "observed_null_z": null_count,
                "grid_missing_rows": len(grid["x_values"]) * len(grid["y_values"]) - occupied}
    return managed, evidence
