"""Geometry shared by marker validation and read-only revision projections."""

from math import isfinite


def box_mm(box, layout):
    x0, y0, x1, y1 = box
    width, height = layout["width_mm"], layout["height_mm"]
    return [round(v, 2) for v in (x0 * width, y0 * height, (x1 - x0) * width, (y1 - y0) * height)]


def numbers(values, count):
    return (
        isinstance(values, list)
        and len(values) == count
        and all(type(v) in (float, int) and isfinite(v) for v in values)
    )


def validate_box(data, objects, layout):
    box = data.get("box")
    if not numbers(box, 4) or not numbers([data.get("x"), data.get("y")], 2):
        raise ValueError("Supply a finite box and its centre.")
    x0, y0, x1, y1 = box
    if not (
        0 <= x0 < x1 <= 1
        and 0 <= y0 < y1 <= 1
        and abs(data["x"] - (x0 + x1) / 2) < 1e-8
        and abs(data["y"] - (y0 + y1) / 2) < 1e-8
    ):
        raise ValueError("Expected a normalized, ordered box with a matching centre.")
    mm = data.get("box_mm")
    width, height = layout["width_mm"], layout["height_mm"]
    expected = (x0 * width, y0 * height, (x1 - x0) * width, (y1 - y0) * height)
    if not numbers(mm, 4) or any(
        a < 0 or abs(a - b) > 0.005000001 for a, b in zip(mm, expected, strict=True)
    ):
        raise ValueError("box_mm must match the panel rectangle in millimetres.")
    targets = data.get("targets_in_box")
    if (
        not isinstance(targets, list)
        or len(targets) > 16
        or not all(isinstance(t, str) and t in objects for t in targets)
        or len(set(targets)) != len(targets)
    ):
        raise ValueError("Supply up to 16 distinct SVG addresses in targets_in_box.")
    for key in ("view_relative_box", "data_box"):
        if key not in data:
            continue
        region = data[key]
        if not isinstance(region, dict) or not isinstance(region.get("view_id"), str):
            raise ValueError(f"Supply a view_id for {key}.")
        owner = objects.get("view:" + region["view_id"])
        if owner is None:
            raise ValueError(f"Unknown view for {key}.")
        if key == "view_relative_box":
            if region.keys() != {"box", "view_id"} or not numbers(region["box"], 4):
                raise ValueError("Supply a view-relative [left, top, width, height].")
            x, y, w, h = region["box"]
            if not (0 <= x < x + w <= 1 + 1e-9 and 0 <= y < y + h <= 1 + 1e-9):
                raise ValueError("Relative box falls outside the parent.")
        elif (
            region.keys() != {"x", "y", "view_id"}
            or {"waterfall", "axis_break", "media", "coordinate"} & owner.keys()
            or not all(numbers(region[d], 2) and region[d][0] < region[d][1] for d in "xy")
        ):
            raise ValueError("Use ascending, finite Cartesian data_box intervals.")
