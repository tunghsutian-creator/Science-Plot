"""Parse long-form and matrix-form heatmap source tables."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import math
from typing import Any


def _centers(values: Sequence[float], role: str, *, regular: bool = True) -> list[float]:
    if any(type(value) not in {int, float} or not math.isfinite(value) for value in values):
        raise ValueError(f"Declare finite numeric {role.upper()} cell centers.")
    centers = sorted(map(float, values))
    if len(centers) < 2 or len(set(centers)) != len(centers):
        raise ValueError(f"Declare at least two distinct {role.upper()} cell centers.")
    step = (centers[-1] - centers[0]) / (len(centers) - 1)
    if (
        not math.isfinite(step)
        or step <= 0
        or regular
        and any(
            not math.isclose(right - left, step, rel_tol=1e-9)
            for left, right in zip(centers, centers[1:], strict=False)
        )
    ):
        raise ValueError(f"The declared {role.upper()} centers must have a regular spacing.")
    return centers


def project_heatmap_grid(
    x_values: Sequence[float],
    y_values: Sequence[float],
    columns: Mapping[str, Sequence[float | None]],
    *,
    original_rows: Sequence[int] | None = None,
    profile_rows: bool = False,
) -> dict[str, Any]:
    """Project declared centers and exact cells once, yielding Y rows × X columns.

    In a sample profile, the X set is the union of the row-specific positions.
    Structural blanks identify coordinates belonging to other rows only.

    When source rows are known, an integer row beside a null Z is an explicit
    null observation; a null source row is an unobserved grid combination.
    """
    axes = {
        "x": _centers(x_values, "x", regular=False),
        "y": _centers(y_values, "y", regular=False),
    }
    if profile_rows and (
        any(z is None for z in columns.get("z", ()))
        or axes["y"] != list(range(1, len(axes["y"]) + 1))
    ):
        raise ValueError("Each sample profile needs numbered rows and explicit measurements.")
    roles = ("x", "y", "z")
    if set(columns) != set(roles) or len({len(values) for values in columns.values()}) != 1:
        raise ValueError("A heatmap grid requires equal-length X, Y and Z arrays.")
    if original_rows is not None and (
        len(original_rows) != len(columns["x"])
        or any(type(row) is not int or row < 0 for row in original_rows)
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
        if (
            isinstance(x, bool)
            or isinstance(y, bool)
            or x not in allowed_x
            or y not in allowed_y
            or x is None
            or y is None
        ):
            raise ValueError(
                f"{location.capitalize()} {row} does not match the declared X/Y centers."
            )
        if (x, y) in points:
            earlier = points[x, y][0]
            raise ValueError(
                f"Duplicate X/Y pair at {location}s {earlier} and {row}; resolve repeats explicitly."
            )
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
            raise ValueError(
                f"No original row records {role.upper()} center {min(missing):g}; whole axis positions cannot be inferred."
            )
    if z_min is None:
        raise ValueError("At least one original Z value must be finite.")
    grid: list[list[float | None]] = []
    rows: list[list[int | None]] = []
    for y in axes["y"]:
        pairs = [points.get((x, y), (None, None)) for x in axes["x"]]
        if profile_rows and sum(value is not None for _, value in pairs) < 2:
            raise ValueError("Each sample profile requires at least two positions.")
        if original_rows is not None:
            rows.append([row for row, _ in pairs])
        grid.append([value for _, value in pairs])
    return {
        "x_values": axes["x"],
        "y_values": axes["y"],
        "z_values": grid,
        "grid_shape": [len(axes["y"]), len(axes["x"])],
        "z_data_min": z_min,
        "z_data_max": z_max,
        **({"source_rows": rows} if original_rows is not None else {}),
    }


__all__ = ["project_heatmap_grid"]
