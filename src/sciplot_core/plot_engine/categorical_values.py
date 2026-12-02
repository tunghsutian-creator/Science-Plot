"""Read a source-bound given-value series without inventing observations or statistics."""

import math
from pathlib import Path
from typing import Any

from sciplot_core.plot_document.errors import fail
from sciplot_core.plot_document.replicates import VALUES_RULE
from sciplot_core.semantic_sources.registered_paired_curve_transform import _comparable_unit
from sciplot_core.studio_render.categorical_bindings import read_categorical_frame
from sciplot_core.studio_render.categorical_bound_series import bound_categorical_series


def resolve_values(source: dict[str, Any], ref: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    path = Path(source["path"])
    frame = read_categorical_frame(path, ref["categorical"])
    series, info = bound_categorical_series([frame], missing_values=ref["missing_values"], allow_given_gaps=True)
    facts = {field["index"]: field for field in frame.frame.attrs["categorical_value_facts"]}
    units = {field["unit"] for field in facts.values()}
    # The categorical reader already proves equivalent units. Keep each literal
    # spelling as source evidence even if a shared axis needs one spelling.
    first_unit = next(iter(facts.values()))["unit"]
    axis_unit = first_unit if len(units) == 1 else _comparable_unit(first_unit)
    rows = {(cell["sample"], cell["condition"], cell["column_index"]): cell["row_index"]
            for field in ("categorical_source_rows", "categorical_missing_cells") for cell in info[field]}
    datasets, members = {}, []
    for index, item in enumerate(series):
        identity = info["source_bindings"][item.x_name]
        condition = identity["condition"]
        column = identity["value_column"]
        quantity, unit = facts[column]["header"], facts[column]["unit"]
        observations = [{"sample": sample, "condition": condition, "row_index": rows[sample, condition or "", column],
                         "column_index": column, "value": value if math.isfinite(value) else None}
                        for sample, value in zip(identity["categories"], item.y_values, strict=True)]
        dataset = f"given:{index}"
        members.append({"dataset_id": dataset, "series_id": identity["source_id"], "label": item.label,
                        "quantity": quantity, "unit": unit, "mapped_unit": axis_unit, "observations": observations,
                        "condition": condition})
        datasets[dataset] = {"id": dataset, "columns": {
                "x": {"label": "Category position", "unit": "", "values": list(item.x_values)},
                "y": {"label": quantity, "unit": axis_unit, "values": [cell["value"] for cell in observations]}},
            "provenance": {"sources": [{"source_id": source["source_id"], "sha256": source["sha256"],
                                      "table_selection": source["table_selection"], "column_indices": {"y": column},
                                      "rows": sorted(cell["row_index"] for cell in observations)}], "transforms": []}}
    evidence = {"source_id": source["source_id"], "file_name": path.name, "sha256": source["sha256"],
                "sheet": source["table_selection"]["sheet"], "members": members}
    return datasets, evidence, info


def resolve_document_values(science: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    result = resolve_values(science["data_sources"][0], science["provenance"]["binding"][VALUES_RULE])
    members = {member["dataset_id"]: member for member in result[1]["members"]}
    used: set[str] = set()
    for slot in science["mappings"].values():
        key = slot["y"]["source_id"]
        member = members.get(key)
        if (member is None or key in used or slot["sample"] != member["series_id"] or slot["x_unit"] != ""
                or slot["y_unit"] != member["mapped_unit"] or slot["x"] != {"source_id": key, "column": "x"}
                or slot["y"] != {"source_id": key, "column": "y"}):
            fail("categorical_value_mapping_mismatch", "Bind one original value column and condition per series.",
                 "/scientific/mappings", "original_categorical_series")
        used.add(key)
    if used != set(members):
        fail("categorical_value_mapping_mismatch", "Each selected original value series needs one layer.",
             "/scientific/mappings", "original_categorical_series")
    return result
