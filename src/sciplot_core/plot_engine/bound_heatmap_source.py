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
    """Bind physical XYZ columns without inferring roles or projecting a grid.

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
    suffix = original.suffix.casefold()
    if suffix not in {".csv", ".tsv", ".xlsx"}:
        raise ValueError("Select an original long-form CSV, TSV or XLSX heatmap table.")
    workbook = suffix == ".xlsx"
    if workbook and (not isinstance(sheet, str) or not sheet.strip()):
        raise ValueError("An XLSX heatmap requires one exact original worksheet name.")
    if not workbook and sheet is not None:
        raise ValueError("A CSV/TSV heatmap has no worksheet; select sheet=null.")
    actual = read_path if read_path is not None else resolve_source_path(original, expected_sha256=sha256, source_id=source_id)
    start, end = table_selection["data_start_row"], table_selection["data_end_row"]
    header_rows, unit_row = table_selection["header_rows"], table_selection["unit_row"]
    bounds_error = "Heatmap metadata must precede the nonempty data rows; select bounds within the original table."
    if workbook:
        from sciplot_core.source_tables.raw_readers import read_selected_xlsx_cells

        if not max(*header_rows, unit_row) < start < end:
            raise ValueError(bounds_error)
        frame = read_selected_xlsx_cells(original, sheet, digest=sha256, read_path=actual,
                                         metadata_rows=(*header_rows, unit_row), start=start, end=end,
                                         columns=tuple(column_indices[role] for role in roles))
    else:
        frame = read_original_table(original, sheet, sha256, read_path=actual)
        if (not max(*header_rows, unit_row) < start < end <= len(frame)
                or max(column_indices.values()) >= frame.shape[1]):
            raise ValueError(bounds_error)

    columns: dict[str, dict[str, Any]] = {}
    for role in roles:
        index = column_indices[role]
        cells = frame.loc[start:end - 1, index]
        numbers = cells if workbook else coerce_numeric_series(cells)
        values: list[float | None] = []
        for row, raw, number in zip(range(start, end), cells, numbers, strict=True):
            if role == "z" and (raw is None if workbook else not has_content(raw)):
                values.append(None)
            elif number is None or isinstance(raw, bool) or not _finite(number):
                raise ValueError(f"Expected a finite {role.upper()} value at original row {row}, column {index}.")
            else:
                values.append(float(number))
        columns[role] = {"label": " ".join(normalize_cell(frame.at[row, index]) for row in header_rows).strip(),
                         "unit": normalize_cell(frame.at[unit_row, index]), "values": values}

    return {"id": source_id, "columns": columns, "provenance": {"sources": [{
        "source_id": source_id, "sha256": sha256, "table_selection": dict(table_selection),
        "column_indices": dict(column_indices), "rows": list(range(start, end)),
    }], "transforms": []}}


def _finite(value: int | float) -> bool:
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def resolve_bound_heatmap_source(source: dict[str, Any], indices: dict[str, int], *,
                                 read_path: Path | None = None) -> dict[str, Any]:
    """Present H1's XYZ input as the existing physically-addressed source dataset."""
    dataset = load_heatmap_source(source["path"], source_id=source["source_id"], sha256=source["sha256"],
                                  table_selection=source["table_selection"], column_indices=indices, read_path=read_path)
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


def validate_bound_heatmap_revision(root: Path, document: dict[str, Any],
                                    previous: dict[str, Any]) -> None:
    """Allow only finite Z corrections at the retained physical workbook cells."""
    from .content_store import resolve_document_content, resolve_provenance_value

    def reject() -> None:
        raise EngineError("bound_heatmap_science_edit_unsupported",
                          "Correct only finite Z values in the selected workbook. Preserve exact XYZ columns, XY values, units, rows and the null mask.")

    old = resolve_document_content(root, previous)
    prior = old["scientific"]
    current = document["scientific"]
    if len(prior["data_sources"]) != 1 or len(current["data_sources"]) != 1:
        reject()
    prior_source, = prior["data_sources"]
    source, = current["data_sources"]
    if (Path(prior_source["path"]).suffix.casefold() != ".xlsx"
            or Path(source["path"]).suffix.casefold() != ".xlsx"
            or {k: v for k, v in source.items() if k not in {"path", "sha256"}}
            != {k: v for k, v in prior_source.items() if k not in {"path", "sha256"}}
            or any(current[k] != prior[k] for k in ("mappings", "transforms"))
            or current["provenance"]["binding"][BOUND_HEATMAP_RULE]
            != prior["provenance"]["binding"][BOUND_HEATMAP_RULE]):
        reject()
    indices = current["provenance"]["binding"][BOUND_HEATMAP_RULE]["column_indices"]
    x, y, z = (heatmap_column_ids(indices)[axis] for axis in XYZ)
    previous_dataset = resolve_provenance_value(root, previous, "datasets")[source["source_id"]]
    next_dataset = load_bound_heatmap(document)[source["source_id"]]
    a, b = previous_dataset["columns"], next_dataset["columns"]
    if a[x] != b[x] or a[y] != b[y] or any(a[z][k] != b[z][k] for k in ("label", "unit")):
        reject()
    old_values, new_values = a[z]["values"], b[z]["values"]
    if old_values == new_values:
        raise EngineError("project_file_shared_source_unchanged", "No selected scalar Z values changed.")
    if [value is None for value in old_values] != [value is None for value in new_values]:
        reject()
