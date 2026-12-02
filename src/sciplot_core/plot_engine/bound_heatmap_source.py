"""Resolve a heatmap from the exact original rows and physical columns it binds."""

import math
from pathlib import Path
from typing import Any

from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE, XYZ, heatmap_column_ids
from sciplot_core.plot_ir.figure_document import figure_spec, is_figure
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.source_tables.parsing import coerce_numeric_series, has_content, normalize_cell


def load_heatmap_source(
    path: str | Path, *, source_id: str, sha256: str, table_selection: dict[str, Any],
    column_indices: dict[str, int], read_path: Path | None = None,
) -> dict[str, Any]:
    """Bind physical XYZ columns from CSV/TSV without inferring roles or projecting a grid.

    Unit and header rows use the existing zero-based source selection. Every
    selected record survives in the ordinary source dataset.
    """
    from sciplot_core.data_mapping.original_tables import read_original_table
    from sciplot_core.foundation.source_locations import resolve_source_path
    from sciplot_core.plot_document.validation import validate_wire
    from sciplot_core.plot_transforms.versions.v1.selection import table_selection_schema

    validate_wire(table_selection, table_selection_schema(), code="heatmap_table_selection")
    if (set(table_selection) != {"sheet", "header_rows", "unit_row", "data_start_row", "data_end_row"}
            or table_selection["unit_row"] is None):
        raise ValueError("Select exact original header and unit rows, sheet, and data bounds for the heatmap.")
    if table_selection["unit_row"] in table_selection["header_rows"]:
        raise ValueError("Select a distinct original unit row; it cannot also be a header row.")
    roles = ("x", "y", "z")
    if (set(column_indices) != set(roles) or any(type(index) is not int or index < 0 for index in column_indices.values())
            or len(set(column_indices.values())) != len(roles)):
        raise ValueError("Bind X, Y and Z to three different zero-based original columns.")
    original = Path(path).expanduser()
    sheet = table_selection["sheet"]
    if original.suffix.casefold() not in {".csv", ".tsv"}:
        raise ValueError("Strict heatmap binding requires CSV/TSV. Check workbook errors and formulas, then export its measured values to CSV/TSV.")
    if sheet is not None:
        raise ValueError("A CSV/TSV heatmap has no worksheet; select sheet=null.")
    actual = read_path if read_path is not None else resolve_source_path(original, expected_sha256=sha256, source_id=source_id)
    frame = read_original_table(original, sheet, sha256, read_path=actual)
    start, end = table_selection["data_start_row"], table_selection["data_end_row"]
    header_rows, unit_row = table_selection["header_rows"], table_selection["unit_row"]
    if (not max(*header_rows, unit_row) < start < end <= len(frame)
            or max(column_indices.values()) >= frame.shape[1]):
        raise ValueError("Heatmap metadata must precede the nonempty data rows; select bounds within the original table.")

    columns: dict[str, dict[str, Any]] = {}
    for role in roles:
        index = column_indices[role]
        cells = frame.iloc[start:end, index]
        values: list[float | None] = []
        for row, raw, number in zip(range(start, end), cells, coerce_numeric_series(cells), strict=True):
            if role == "z" and not has_content(raw):
                values.append(None)
            elif isinstance(raw, bool) or not math.isfinite(number):
                raise ValueError(f"Expected a finite {role.upper()} value at original row {row}, column {index}.")
            else:
                values.append(float(number))
        columns[role] = {"label": " ".join(normalize_cell(frame.iat[row, index]) for row in header_rows).strip(),
                         "unit": normalize_cell(frame.iat[unit_row, index]), "values": values}

    return {"id": source_id, "columns": columns, "provenance": {"sources": [{
        "source_id": source_id, "sha256": sha256, "table_selection": dict(table_selection),
        "column_indices": dict(column_indices), "rows": list(range(start, end)),
    }], "transforms": []}}


def resolve_bound_heatmap_source(source: dict[str, Any], indices: dict[str, int]) -> dict[str, Any]:
    """Present H1's XYZ input as the existing physically-addressed source dataset."""
    dataset = load_heatmap_source(source["path"], source_id=source["source_id"], sha256=source["sha256"],
                                  table_selection=source["table_selection"], column_indices=indices)
    physical = heatmap_column_ids(indices)
    dataset["columns"] = {physical[role]: column for role, column in dataset["columns"].items()}
    dataset["provenance"]["sources"][0]["column_indices"] = {physical[role]: indices[role] for role in XYZ}
    return dataset


def load_bound_heatmap(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    science = document["scientific"]
    sources = science["data_sources"]
    reference = science["provenance"].get("binding", {}).get(BOUND_HEATMAP_RULE)
    if (len(sources) != 1 or science["transforms"] or not is_figure(document)
            or not isinstance(reference, dict) or set(reference) != {"column_indices"}
            or "metadata_confirmations" in sources[0]):
        raise EngineError("bound_heatmap_source_invalid", "Use one original XYZ table with no transforms or unit overrides.")
    source, = sources
    indices = reference["column_indices"]
    try:
        dataset = resolve_bound_heatmap_source(source, indices)
    except (OSError, TypeError, ValueError) as exc:
        raise EngineError("bound_heatmap_source_invalid", str(exc)) from exc
    spec = figure_spec(document)
    layers = [layer for view in spec["views"] for layer in view["layers"]]
    physical = heatmap_column_ids(indices)
    if len(layers) != 1:
        raise EngineError("bound_heatmap_source_invalid", "Bind one heatmap layer to the selected physical columns.")
    layer, = layers
    mapping = science["mappings"][layer["id"]]
    if (layer["dataset_id"] != source["source_id"] or layer["mappings"] != physical
            or [mark["type"] for mark in layer["marks"]] != ["scalar_grid"]
            or any(mapping[axis].get("column") != dataset["columns"][physical[axis]]["label"] for axis in ("x", "y"))):
        raise EngineError("bound_heatmap_source_invalid", "The saved layer does not match the original XYZ column binding.")
    return {dataset["id"]: dataset}
