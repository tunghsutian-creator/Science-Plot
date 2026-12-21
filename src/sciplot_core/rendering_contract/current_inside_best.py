"""Pure current inside-best scoring and anchor projection over prepared geometry."""

import math
from typing import Any

from sciplot_core.foundation.rectangle_geometry import Point, clip_segment

from .native_key_budget import native_key_budget


def inside_best_geometry(
    curves: list[tuple[str, list[Point]]],
    options: dict[str, Any],
    *,
    margins_mm: dict[str, float],
    font_size_pt: float,
    key_length_mm: float,
    frame_visible: bool,
    paths: list[tuple[Point, ...]] | None = None,
) -> tuple[list[Point], dict[str, float | int]] | None:
    """Project explicit axes and the retained physical footprint model.

    Projected paths are already split at gaps, including point-only anchors.
    Older callers keep the retained preparation and near-degenerate fallback.
    Both project each axis in the actual displayed direction.
    """
    bounds = [(float(options[f"{axis}_min"]), float(options[f"{axis}_max"])) for axis in ("x", "y")]
    if paths is None and any(math.isclose(lo, hi) for lo, hi in bounds):
        return None
    transforms = [options[f"{axis}scale"] for axis in ("x", "y")]
    for index, axis in enumerate(("x", "y")):
        if options.get(f"reverse_{axis}") is True:
            bounds[index] = bounds[index][::-1]
    axis_ranges = [
        (math.log10(lo), math.log10(hi)) if transform == "log" else (lo, hi)
        for (lo, hi), transform in zip(bounds, transforms, strict=True)
    ]

    (x_low, x_high), (y_low, y_high) = axis_ranges
    x_span, y_span = x_high - x_low, y_high - y_low
    log_x, log_y = transforms[0] == "log", transforms[1] == "log"

    def project(coordinates: Point) -> Point:
        x, y = coordinates
        return (
            ((math.log10(x) if log_x else x) - x_low) / x_span,
            ((math.log10(y) if log_y else y) - y_low) / y_span,
        )

    samples: list[Point] = []
    if paths is not None:
        # Real display runs break at missing rows. Clip each actual segment
        # before scoring; outside endpoints may bound a visible segment.
        for path in paths:
            normalized = tuple(map(project, path))
            if len(normalized) == 1 and _in_view(normalized[0]):
                samples.append(normalized[0])
            last = None
            for a, b in zip(normalized, normalized[1:], strict=False):
                segment = (
                    (a, b)
                    if _in_view(a) and _in_view(b)
                    else clip_segment(a, b, [0.0, 0.0, 1.0, 1.0])
                )
                if segment is not None:
                    start, end = segment
                    if start != last:
                        samples.append(start)
                    samples.append(end)
                    samples.extend(_segment_samples(start, end))
                    last = end
    else:
        for _label, coordinates in curves:
            previous = None
            for x, y in coordinates:
                if (transforms[0] == "log" and x <= 0.0) or (transforms[1] == "log" and y <= 0.0):
                    continue
                point = project((x, y))
                if not _in_view(point):
                    continue
                samples.append(point)
                if previous is not None:
                    samples.extend(_segment_samples(previous, point))
                previous = point
    width_mm, height_mm = (
        max(1, int(float(size))) for size in options["size"].split("x", maxsplit=1)
    )
    graph_width = max(float(width_mm) - margins_mm["left"] - margins_mm["right"], 1.0)
    graph_height = max(float(height_mm) - margins_mm["top"] - margins_mm["bottom"], 1.0)
    count = len(curves)
    longest = max((len(label) for label, _coordinates in curves), default=0)
    columns = 1 if count <= 4 or (width_mm <= 60.5 and longest >= 22) else 2
    rows = max(1, math.ceil(count / columns))
    box_width, box_height, font_height = native_key_budget(
        label_cells=longest,
        font_size_pt=font_size_pt,
        key_length_mm=key_length_mm,
        columns=columns,
        rows=rows,
        frame_visible=frame_visible,
        margin_size=0.15,
    )
    return samples, {
        "columns": columns,
        "rows": rows,
        "font_height_mm": font_height,
        "graph_width_mm": graph_width,
        "graph_height_mm": graph_height,
        "box_width_mm": min(box_width, graph_width * 0.92),
        "box_height_mm": min(box_height, graph_height * 0.82),
    }


def _in_view(point: Point) -> bool:
    return 0.0 <= point[0] <= 1.0 and 0.0 <= point[1] <= 1.0


def _segment_samples(a: Point, b: Point) -> list[Point]:
    return [
        (a[0] + (b[0] - a[0]) * (step / 5.0), a[1] + (b[1] - a[1]) * (step / 5.0))
        for step in range(1, 5)
    ]


def score_inside_best(
    samples: list[tuple[float, float]],
    footprint: dict[str, float | int],
    *,
    edge_padding_mm: float,
    clearance_mm: float,
    wide=False,
) -> dict[str, Any]:
    """Prefer familiar anchors once physical clearances are met."""
    graph_width_mm = float(footprint["graph_width_mm"])
    graph_height_mm = float(footprint["graph_height_mm"])
    width = float(footprint["box_width_mm"]) / graph_width_mm
    height = float(footprint["box_height_mm"]) / graph_height_mm
    horizontal_pad = min(edge_padding_mm / graph_width_mm, max(0.0, 1.0 - width))
    vertical_pad = min(edge_padding_mm / graph_height_mm, max(0.0, 1.0 - height))
    candidates = {
        "upper_right": (
            1.0 - horizontal_pad - width,
            1.0 - horizontal_pad,
            1.0 - vertical_pad - height,
            1.0 - vertical_pad,
        ),
        "lower_right": (
            1.0 - horizontal_pad - width,
            1.0 - horizontal_pad,
            vertical_pad,
            vertical_pad + height,
        ),
        "upper_left": (
            horizontal_pad,
            horizontal_pad + width,
            1.0 - vertical_pad - height,
            1.0 - vertical_pad,
        ),
        "lower_left": (
            horizontal_pad,
            horizontal_pad + width,
            vertical_pad,
            vertical_pad + height,
        ),
    }
    order = ("upper_right", "lower_right", "upper_left", "lower_left")
    if wide:
        # Compare the upper envelope rather than the number of samples on each side.
        envelope = [-1.0] * 10
        for x, y in samples:
            i = min(9, max(0, int(x * 10)))
            envelope[i] = max(envelope[i], y)
        pairs = [
            (a, b)
            for a, b in zip(envelope[:5], reversed(envelope[5:]), strict=True)
            if min(a, b) >= 0
        ]
        if (
            len(pairs) >= 3
            and max(abs(a - b) for a, b in pairs) < 0.12
            and min(pairs[0]) > max(pairs[-1]) + height
        ):
            candidates["upper_center"] = (
                (1 - width) / 2,
                (1 + width) / 2,
                *candidates["upper_right"][2:],
            )
            order = ("upper_center", *order)
    metrics: dict[str, dict[str, Any]] = {}
    for name, rectangle in candidates.items():
        left, right, bottom, top = rectangle
        minimum = math.inf
        overlaps = 0
        loads = []
        cutoff = max(clearance_mm, 1e-9)
        for x, y in samples:
            # Either axis alone bounds the Euclidean distance from below.
            # Skip only when neither the minimum nor any count can change.
            dx = (left - x if x < left else x - right if x > right else 0.0) * graph_width_mm
            if dx > cutoff and dx > minimum:
                continue
            dy = (bottom - y if y < bottom else y - top if y > top else 0.0) * graph_height_mm
            if dy > cutoff and dy > minimum:
                continue
            distance = math.hypot(dx, dy)
            if distance < minimum:
                minimum = distance
            if distance <= 1e-9:
                overlaps += 1
            if distance < clearance_mm:
                loads.append((clearance_mm - distance) / clearance_mm)
        near = len(loads)
        proximity_load = sum(loads)
        metrics[name] = {
            "rectangle_fraction": [round(value, 6) for value in rectangle],
            "overlap_samples": overlaps,
            "near_samples": near,
            "minimum_curve_clearance_mm": None if not math.isfinite(minimum) else round(minimum, 6),
            "clearance_deficit_mm": (
                0.0 if not math.isfinite(minimum) else round(max(clearance_mm - minimum, 0.0), 6)
            ),
            "proximity_load": round(proximity_load, 6),
        }

    def score(name: str) -> tuple[Any, ...]:
        item = metrics[name]
        minimum = item["minimum_curve_clearance_mm"]
        safe = minimum is None or float(minimum) >= clearance_mm
        return (
            int(item["overlap_samples"] > 0),
            int(item["overlap_samples"]),
            int(not safe),
            float(item["proximity_load"]),
            float(item["clearance_deficit_mm"]),
            0 if safe else -float(minimum),
            order.index(name),
        )

    selected = min(order, key=score) if samples else "lower_right"
    selected_metrics = metrics[selected]
    minimum = selected_metrics["minimum_curve_clearance_mm"]
    return {
        "position": selected,
        "method": "final_size_physical_clearance_v1",
        "required_curve_clearance_mm": clearance_mm,
        "edge_padding_mm": edge_padding_mm,
        "minimum_curve_clearance_mm": minimum,
        "clearance_status": (
            "safe"
            if minimum is None or float(minimum) >= clearance_mm
            else "best_available_needs_reserve"
        ),
        "footprint": {key: round(float(value), 6) for key, value in footprint.items()},
        "candidates": metrics,
    }


def anchor_fraction(placement: dict[str, Any]) -> list[float]:
    """Project the rounded footprint into a graph-local bottom-left anchor."""
    footprint = placement["footprint"]
    graph_width = max(float(footprint["graph_width_mm"]), 1.0)
    graph_height = max(float(footprint["graph_height_mm"]), 1.0)
    width = min(float(footprint["box_width_mm"]), graph_width)
    height = min(float(footprint["box_height_mm"]), graph_height)
    edge = max(float(placement.get("edge_padding_mm") or 0.0), 0.0)
    horizontal = min(edge / graph_width, max(0.0, 1.0 - width / graph_width))
    vertical = min(edge / graph_height, max(0.0, 1.0 - height / graph_height))
    position = str(placement["position"])
    if position == "upper_center":
        return [(1.0 - width / graph_width) / 2, max(0.0, 1.0 - vertical - height / graph_height)]
    return [
        horizontal
        if position.endswith("left")
        else max(0.0, 1.0 - horizontal - width / graph_width),
        vertical
        if position.startswith("lower")
        else max(0.0, 1.0 - vertical - height / graph_height),
    ]


def clear_anchor(
    samples: list[Point],
    *,
    frame: tuple[float, float],
    box: tuple[float, float],
    padding: float,
    clearance: float,
) -> list[float] | None:
    """Search near the frame edges only after all four corners hit the data.

    Each point forbids a rectangle of lower-left key positions. A difference
    array makes this linear in path length plus the physical grid size.
    """
    width, height = frame
    w, h = box
    pitch = 0.5
    nx = 1 + math.floor((width - w - 2 * padding) / pitch)
    ny = 1 + math.floor((height - h - 2 * padding) / pitch)
    if min(nx, ny) < 1:
        return None
    mask = [[0] * (nx + 1) for _ in range(ny + 1)]
    for x, y in samples:
        xx, yy = x * width - padding, y * height - padding
        a = max(0, math.ceil((xx - clearance - w) / pitch))
        b = min(nx, math.floor((xx + clearance) / pitch) + 1)
        c = max(0, math.ceil((yy - clearance - h) / pitch))
        d = min(ny, math.floor((yy + clearance) / pitch) + 1)
        if a < b and c < d:
            mask[c][a] += 1
            mask[c][b] -= 1
            mask[d][a] -= 1
            mask[d][b] += 1
    best = None
    for j in range(ny):
        total = 0
        for i in range(nx):
            total += mask[j][i]
            mask[j][i] = total + (mask[j - 1][i] if j else 0)
            if not mask[j][i]:
                distance = min(i, nx - 1 - i) + min(j, ny - 1 - j)
                candidate = (distance, -j, -i)
                if best is None or candidate < best:
                    best = candidate
    if best is None:
        return None
    _, neg_y, neg_x = best
    return [(padding - neg_x * pitch) / width, (padding - neg_y * pitch) / height]
