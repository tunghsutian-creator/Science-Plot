"""Wire fields for an explicit original-table heatmap."""

from typing import Any

from .schema import closed

BOUND_HEATMAP_RULE = "bound_heatmap"
XYZ = ("x", "y", "z")


def heatmap_column_ids(indices: dict[str, int]) -> dict[str, str]:
    """Use the managed source's canonical names for the three physical columns."""
    return {role: f"column:{indices[role]}" for role in XYZ}


def heatmap_column_indices_schema() -> dict[str, Any]:
    return closed({axis: {"type": "integer", "minimum": 0} for axis in XYZ})


def heatmap_table_selection_schema() -> dict[str, Any]:
    from sciplot_core.mapping_contract.table_selection import table_selection_schema

    properties = table_selection_schema()["properties"]
    return closed({"sheet": {**properties["sheet"], "minLength": 1}, "header_rows": properties["header_rows"],
                   "unit_row": {"type": "integer", "minimum": 0},
                   **{name: properties[name] for name in ("data_start_row", "data_end_row")}})
