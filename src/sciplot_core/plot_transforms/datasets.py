"""Validate a prepared snapshot. No stored transform executable is accepted."""

from copy import deepcopy
from typing import Any

from sciplot_core.plot_document.errors import fail
from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed
from sciplot_core.plot_document.validation import validate_wire


def table_selection_schema() -> dict[str, Any]:
    row = {"type": "integer", "minimum": 0}
    return {
        "type": "object",
        "additionalProperties": False,
        "description": "Original worksheet and this pair's own data rows (end exclusive). Omission on a pair inherits the current table selection.",
        "properties": {
            "sheet": {"type": ["string", "null"]},
            "header_rows": {
                "type": "array",
                "minItems": 1,
                "maxItems": 8,
                "uniqueItems": True,
                "items": row,
            },
            "data_start_row": row,
            "data_end_row": row,
            "unit_row": {"type": ["integer", "null"], "minimum": 0},
            "sample_row": {"type": ["integer", "null"], "minimum": 0},
            "sample_value": {"type": "string", "minLength": 1},
            "expand_merged_metadata": {
                "type": "boolean",
                "description": "Explicitly associate merged XLSX metadata with its original anchor; measurement cells are never expanded.",
            },
        },
        "required": ["sheet", "header_rows", "data_start_row", "data_end_row"],
    }


def dataset_schema() -> dict[str, Any]:
    column = closed(
        {
            "label": {"type": "string"},
            "unit": {"type": "string"},
            "values": {"type": "array", "items": {"type": ["number", "null"]}},
        }
    )
    source = closed(
        {
            "source_id": IDENTIFIER,
            "sha256": DIGEST,
            "table_selection": table_selection_schema(),
            "column_indices": {
                "type": "object",
                "propertyNames": IDENTIFIER,
                "additionalProperties": {"type": "integer", "minimum": 0},
            },
            "rows": {"type": "array", "items": {"type": "integer", "minimum": 0}},
        }
    )
    return closed(
        {
            "id": IDENTIFIER,
            "columns": {
                "type": "object",
                "minProperties": 1,
                "propertyNames": IDENTIFIER,
                "additionalProperties": column,
            },
            "provenance": closed(
                {
                    "sources": {"type": "array", "minItems": 1, "items": source},
                    "transforms": {"type": "array", "maxItems": 0},
                }
            ),
        }
    )


def _check_dataset(value: Any) -> None:
    validate_wire(value, dataset_schema(), code="transform_dataset_invalid")
    counts = {len(column["values"]) for column in value["columns"].values()}
    if len(counts) != 1:
        fail(
            "transform_ragged_dataset",
            "Columns in one table snapshot must retain the same original row region.",
            "/columns",
            "equal_row_count",
        )
    for source in value["provenance"]["sources"]:
        rows = source["rows"]
        if rows != sorted(set(rows)):
            fail(
                "transform_source_order",
                "Original row references must be unique and increasing.",
                "/provenance/sources/rows",
                "original_row_order",
            )


def validate_dataset(value: Any) -> dict[str, Any]:
    _check_dataset(value)
    return deepcopy(value)
