"""Parse long-form and matrix-form heatmap source tables."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
from pathlib import Path
from typing import Any

import pandas as pd

from sciplot_core.source_tables.models import HeatmapTable
from sciplot_core.source_tables.parsing import (
    coerce_axis_series,
    coerce_numeric_series,
    drop_fully_empty_columns,
    ensure_header_row_content,
    ensure_minimum_rows,
    has_content,
    looks_numeric,
    normalize_cell,
)
from sciplot_core.source_tables.raw_readers import read_raw_table
from sciplot_core.source_tables.text_normalization import (
    canonicalize_token,
    normalize_label,
    normalize_unit,
)


def load_heatmap_table(
    path: str | Path,
    *,
    start_row: int = 3,
    sheet_name: str | int = 0,
) -> HeatmapTable:
    """Read and parse a long-form or matrix-form heatmap table."""

    return load_heatmap_table_from_frame(
        read_raw_table(path, sheet_name=sheet_name),
        start_row=start_row,
    )


def load_heatmap_table_from_frame(
    raw: pd.DataFrame,
    *,
    start_row: int = 3,
) -> HeatmapTable:
    """Parse semantic X/Y/Z rows, falling back to a numeric matrix layout."""

    raw = drop_fully_empty_columns(raw)
    if raw.empty or raw.shape[1] != 3:
        return _load_heatmap_matrix(raw)

    # A matrix with two X positions also has three columns. Its corner
    # label is not a measurement, and the two X headers are numeric.
    corner, *x_headers = raw.iloc[0].tolist()
    if not looks_numeric(corner) and all(looks_numeric(value) for value in x_headers):
        return _load_heatmap_matrix(raw)

    ensure_minimum_rows(raw, start_row + 1, table_name="Heatmap table")
    ensure_header_row_content(
        raw,
        0,
        row_name="role row",
        table_name="Heatmap table",
    )
    ensure_header_row_content(
        raw,
        1,
        row_name="label row",
        table_name="Heatmap table",
    )
    roles = [canonicalize_token(value) for value in raw.iloc[0].tolist()]
    role_index = {
        role: index for index, role in enumerate(roles) if role in {"x", "y", "z"}
    }
    if set(role_index) != {"x", "y", "z"}:
        raise ValueError("Heatmap table role row must contain exactly X, Y and Z.")

    label_row = raw.iloc[1]
    unit_row = raw.iloc[2]
    ordered = raw.iloc[
        start_row:,
        [
            role_index["x"],
            role_index["y"],
            role_index["z"],
        ],
    ].copy()
    ordered.columns = ["x", "y", "z"]
    ordered["z"] = pd.to_numeric(ordered["z"], errors="coerce")
    ordered["x"] = coerce_axis_series(ordered["x"])
    ordered["y"] = coerce_axis_series(ordered["y"])
    ordered = ordered[
        ordered["x"].map(has_content) & ordered["y"].map(has_content)
    ].reset_index(drop=True)
    if ordered.empty:
        raise ValueError("Heatmap table does not contain any valid X/Y coordinates.")
    if not ordered["z"].notna().any():
        raise ValueError("Heatmap table does not contain any numeric Z values.")

    return HeatmapTable(
        x_label=normalize_label(label_row.iloc[role_index["x"]], unit=unit_row.iloc[role_index["x"]]) or "X",
        y_label=normalize_label(label_row.iloc[role_index["y"]], unit=unit_row.iloc[role_index["y"]]) or "Y",
        z_label=normalize_label(label_row.iloc[role_index["z"]], unit=unit_row.iloc[role_index["z"]]) or "Z",
        x_unit=normalize_unit(unit_row.iloc[role_index["x"]]),
        y_unit=normalize_unit(unit_row.iloc[role_index["y"]]),
        z_unit=normalize_unit(unit_row.iloc[role_index["z"]]),
        data=ordered,
    )


def _load_heatmap_matrix(raw: pd.DataFrame) -> HeatmapTable:
    if raw.shape[0] < 2 or raw.shape[1] < 2:
        raise ValueError(
            "Heatmap matrix table must include at least two rows and two columns."
        )
    x_cells = raw.iloc[0, 1:].tolist()
    y_cells = raw.iloc[1:, 0].tolist()
    if not all(looks_numeric(value) for value in x_cells) or not all(
        looks_numeric(value) for value in y_cells
    ):
        raise ValueError(
            "Heatmap matrix table must use numeric X coordinates in row 1 and "
            "numeric Y coordinates in column 1."
        )
    value_block = raw.iloc[1:, 1:].apply(pd.to_numeric, errors="coerce")
    if value_block.dropna(how="all").empty:
        raise ValueError("Heatmap matrix table does not contain numeric Z values.")
    x_values = [float(normalize_cell(value)) for value in x_cells]
    y_values = [float(normalize_cell(value)) for value in y_cells]
    rows: list[dict[str, float | None]] = []
    for y_index, y_value in enumerate(y_values):
        for x_index, x_value in enumerate(x_values):
            z_value = value_block.iat[y_index, x_index]
            rows.append({
                "x": x_value, "y": y_value,
                "z": None if pd.isna(z_value) else float(z_value),
            })
    return HeatmapTable(
        x_label="X",
        y_label=normalize_label(raw.iat[0, 0]) or "Y",
        z_label="Z",
        x_unit="",
        y_unit="",
        z_unit="",
        data=pd.DataFrame(rows),
    )


def _regular_centers(values: Sequence[float], role: str) -> list[float]:
    if any(type(value) not in {int, float} or not math.isfinite(value) for value in values):
        raise ValueError(f"Declare finite numeric {role.upper()} cell centers.")
    centers = sorted(map(float, values))
    if len(centers) < 2 or len(set(centers)) != len(centers):
        raise ValueError(f"Declare at least two distinct {role.upper()} cell centers.")
    step = (centers[-1] - centers[0]) / (len(centers) - 1)
    if not math.isfinite(step) or step <= 0 or any(
        not math.isclose(right - left, step, rel_tol=1e-9)
        for left, right in zip(centers, centers[1:], strict=False)
    ):
        raise ValueError(f"The declared {role.upper()} centers must have a regular spacing.")
    return centers


def project_heatmap_grid(
    x_values: Sequence[float], y_values: Sequence[float],
    columns: Mapping[str, Sequence[float | None]], *, original_rows: Sequence[int] | None = None,
) -> dict[str, Any]:
    """Project declared regular centers and exact cells once, yielding Y rows × X columns.

    When source rows are known, an integer row beside a null Z is an explicit
    null observation; a null source row is an unobserved grid combination.
    """
    axes = {"x": _regular_centers(x_values, "x"), "y": _regular_centers(y_values, "y")}
    roles = ("x", "y", "z")
    if set(columns) != set(roles) or len({len(values) for values in columns.values()}) != 1:
        raise ValueError("A heatmap grid requires equal-length X, Y and Z arrays.")
    if original_rows is not None and (
        len(original_rows) != len(columns["x"]) or any(type(row) is not int or row < 0 for row in original_rows)
        or list(original_rows) != sorted(set(original_rows))
    ):
        raise ValueError("Heatmap source row references must match the original ordered arrays.")
    allowed_x, allowed_y = set(axes["x"]), set(axes["y"])
    seen_x: set[float] = set()
    seen_y: set[float] = set()
    points: dict[tuple[float, float], tuple[int, float | None]] = {}
    location = "original row" if original_rows is not None else "dataset row"
    z_min: float | None = None
    z_max: float | None = None
    for index, (x, y, z) in enumerate(zip(*(columns[role] for role in roles), strict=True)):
        row = index if original_rows is None else original_rows[index]
        if isinstance(x, bool) or isinstance(y, bool) or x not in allowed_x or y not in allowed_y or x is None or y is None:
            raise ValueError(f"{location.capitalize()} {row} does not match the declared X/Y centers.")
        if (x, y) in points:
            earlier = points[x, y][0]
            raise ValueError(f"Duplicate X/Y pair at {location}s {earlier} and {row}; resolve repeats explicitly.")
        if z is not None:
            if isinstance(z, bool) or not math.isfinite(z):
                raise ValueError(f"Expected a finite Z value at {location} {row}.")
            z_min = z if z_min is None else min(z_min, z)
            z_max = z if z_max is None else max(z_max, z)
        points[x, y] = (row, z)
        seen_x.add(x)
        seen_y.add(y)
    for role, seen in (("x", seen_x), ("y", seen_y)):
        if missing := set(axes[role]) - seen:
            raise ValueError(f"No original row records {role.upper()} center {min(missing):g}; whole axis positions cannot be inferred.")
    if z_min is None:
        raise ValueError("At least one original Z value must be finite.")
    grid: list[list[float | None]] = []
    rows: list[list[int | None]] = []
    for y in axes["y"]:
        pairs = [points.get((x, y), (None, None)) for x in axes["x"]]
        if original_rows is not None:
            rows.append([row for row, _ in pairs])
        grid.append([value for _, value in pairs])
    return {"x_values": axes["x"], "y_values": axes["y"], "z_values": grid,
            "grid_shape": [len(axes["y"]), len(axes["x"])], "z_data_min": z_min, "z_data_max": z_max,
            **({"source_rows": rows} if original_rows is not None else {})}


__all__ = ["load_heatmap_table", "load_heatmap_table_from_frame", "project_heatmap_grid"]
