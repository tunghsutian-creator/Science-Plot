"""Lower an exact original relaxation selection into the existing archive save."""

from copy import deepcopy
from pathlib import Path
from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_document.errors import DocumentError
from sciplot_core.plot_document.schema import closed
from sciplot_core.plot_document.stress_relaxation import (
    RULE, TEXT, check_selection, dataset_id, layer_id, relaxation_spec_schema, slot,
)
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.task_errors import TaskControlError


def relaxation_request_schema() -> dict[str, Any]:
    schema = closed({"version": {"type": "integer", "const": 1}, "action": {"const": "create"},
        "source": {**TEXT, "description": "Original stress-relaxation CSV or TSV; preserve the complete file once."},
        "relaxation": relaxation_spec_schema(), "project_file": TEXT, "append_to": TEXT,
        "expected_project_id": TEXT, "expected_generation": TEXT, "task_dir": {**TEXT, "deprecated": True}},
        ["version", "action", "source", "relaxation"])
    append = ["append_to", "expected_project_id", "expected_generation"]
    schema["oneOf"] = [{"required": ["project_file"], "not": {"anyOf": [{"required": [key]} for key in append]}},
                      {"required": append, "not": {"required": ["project_file"]}}]
    return schema


def validate_relaxation_request(request: dict[str, Any]) -> dict[str, Any]:
    try:
        validate_wire(request, relaxation_request_schema(), code="invalid_relaxation_request")
        check_selection(request["relaxation"])
    except DocumentError as exc:
        raise TaskControlError(exc.reason_code, str(exc)) from exc
    if Path(request["source"]).suffix.casefold() not in {".csv", ".tsv"}:
        raise TaskControlError("invalid_relaxation_source", "Select a supported original CSV or TSV; append does not reshape a workbook.")
    return deepcopy(request)


def _figure(selection: dict[str, Any]) -> dict[str, Any]:
    from sciplot_core.plot_grammar.domain_values import CURRENT_VIEW_V2
    from sciplot_core.rendering_contract.registry import writer_binding
    from sciplot_core.task_semantic_axes import axis_spec

    scales, axes = zip(
        axis_spec("x", {"quantity": "time", "label": "Time (s)", "scale": selection["xscale"]},
                  "bottom", "s", [1.0, 10.0], {}),
        axis_spec("y", {"quantity": "normalized_stress", "label": "Normalized stress"}, "left", "", [0.0, 1.0], {}),
        strict=True,
    )
    layers = []
    names = [item["sample"] for item in selection["series"]]
    for position, item in enumerate(selection["series"]):
        index, sample = item["index"], item["sample"]
        label = f"{sample} [series {index + 1}]" if names.count(sample) > 1 else sample
        layers.append({"id": layer_id(index), "dataset_id": dataset_id(index), "mappings": {"x": "x", "y": "y"},
            "mapping_semantics": {"x": "time", "y": "normalized_stress"}, "x_scale": "scale:x", "y_scale": "scale:y",
            "z_order": position, "style": {}, "role": "measurement", "label": label,
            "legend": {"visible": True, "label": label},
            "marks": [{"id": f"mark:relaxation:{index}:line", "type": "line", "style": {}}]})
    return {"kind": "sciplot_figure_spec", "schema_version": 2, "id": "figure:main",
        "rendering_contract": writer_binding(), "domain_semantics": CURRENT_VIEW_V2, "scales": list(scales),
        "views": [{"id": "view:main", "panel_label": None, "style": {}, "axes": list(axes), "layers": layers}],
        "composition": {"kind": "single", "rows": 1, "columns": 1,
            "cells": [{"view_id": "view:main", "row": 0, "column": 0, "row_span": 1, "column_span": 1}],
            "column_weights": [1], "row_weights": [1], "resolve": []},
        "layout": {}, "theme": {"project": {}, "figure": {}}, "annotations": [],
        "guides": [{"id": "guide:legend", "type": "legend", "scope": "view", "view_id": "view:main",
                    "layer_ids": [], "order": [], "labels": {}, "visible": True, "location": "inside-best",
                    "columns": 1, "style": {}}]}


def build_archive_request(state: dict[str, Any]) -> dict[str, Any]:
    request = state["request"]
    selection = request["relaxation"]
    sha = selection["expected_source_sha256"]
    return {"idempotency_key": "task:" + canonical_json_sha256([state["task_dir"], request]),
            "rule_id": RULE, "storage": "project_store_v2",
            "template_definition": {"kind": "sciplot_figure_template", "schema_version": 2,
                                    "template_id": RULE, "figure_spec": _figure(selection)},
            "data_binding": {"kind": "sciplot_binding", "schema_version": 1, "template_id": RULE,
                "data_sources": [{"source_id": "raw:relaxation:" + sha[:24], "path": request["source"], "sha256": sha}],
                "slots": {layer_id(item["index"]): slot(item) for item in selection["series"]},
                "transforms": [], "guards": {}, "provenance": {RULE: selection}}}
