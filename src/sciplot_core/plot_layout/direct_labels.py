"""Place stacked spectra labels within the current physical frame.

Planning reserves conservative text rectangles against complete clipped segments.
The native audit must independently establish actual painted clearance: this
estimate is never native evidence, and an infeasible fixed frame is a blocker.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import cast

from sciplot_core.foundation.rectangle_geometry import clip_segment, rectangle_distance
from sciplot_core.plot_layout.decorations import PT_MM, text_width_mm
from sciplot_core.policy.frame_export import DEFAULT_LEGEND_CURVE_CLEARANCE_MM

DIRECT_LABEL_EDGE_PADDING_MM = 0.25


class DirectLabelBlocked(ValueError):
    state = "needs_rule_repair"

    def __init__(self, reason_code: str, message: str) -> None:
        self.reason_code = reason_code
        super().__init__(message)


@dataclass(frozen=True)
class LabelTrace:
    label: str
    x_values: tuple[float, ...]
    y_values: tuple[float, ...]
    color: str
    line_width: float
    line_style: str


def _text_width(text: str, font_size_pt: float) -> float:
    # Reuse the existing conservative display-cell budget, with the wide Latin
    # capitals that exceed its average-cell allowance. Actual native metrics
    # remain the independent delivery gate, not this deterministic estimate.
    return (
        text_width_mm(text, font_size_pt)
        + sum(char in "MW@%" for char in text) * font_size_pt * PT_MM * 0.30
    )


def automatic_label_boxes_for_frame(
    series: list[LabelTrace],
    *,
    bounds: tuple[float | None, float | None, float | None, float | None],
    width: float,
    height: float,
    font_size_pt: float,
    side: str,
    xlog: bool = False,
    ylog: bool = False,
) -> tuple[float, list[tuple[float, float]]]:
    """Use the same full-label clearance solver against resolved physical dimensions."""
    if any(value is None or not math.isfinite(value) for value in bounds):
        raise DirectLabelBlocked(
            "direct_label_layout_unavailable",
            "Automatic labels require complete finite axis bounds.",
        )
    xmin, xmax, ymin, ymax = (float(cast(float, value)) for value in bounds)
    if xmax == xmin or ymax == ymin:
        raise DirectLabelBlocked(
            "direct_label_layout_unavailable", "Automatic labels require nonzero axis spans."
        )
    if (xlog and min(xmin, xmax) <= 0) or (ylog and min(ymin, ymax) <= 0):
        raise DirectLabelBlocked(
            "direct_label_layout_unavailable", "Logarithmic label axes require positive bounds."
        )
    tx = math.log10 if xlog else float
    ty = math.log10 if ylog else float
    left, right, bottom, top = tx(xmin), tx(xmax), ty(ymin), ty(ymax)
    gap = DEFAULT_LEGEND_CURVE_CLEARANCE_MM
    edge = DIRECT_LABEL_EDGE_PADDING_MM
    if width <= 2 * edge or height <= 2 * edge:
        raise DirectLabelBlocked(
            "direct_label_layout_infeasible",
            "The fixed graph frame cannot contain automatic labels.",
        )

    def project(x: float, y: float) -> tuple[float, float]:
        u = (tx(x) - left) / (right - left)
        return (u * width, (top - ty(y)) / (top - bottom) * height)

    segments: list[tuple[tuple[float, float], tuple[float, float], float]] = []
    anchor_points: list[list[tuple[float, float]]] = []
    for item in series:
        previous = None
        points = []
        radius = math.sqrt(2) * item.line_width * PT_MM / 2
        for x, y in zip(item.x_values, item.y_values, strict=True):
            if (
                not (math.isfinite(x) and math.isfinite(y))
                or (xlog and x <= 0)
                or (ylog and y <= 0)
            ):
                previous = None
                continue
            point = project(x, y)
            points.append(point)
            if previous is not None and item.line_style != "none":
                clipped = clip_segment(
                    previous, point, [-radius, -radius, width + radius, height + radius]
                )
                if clipped is not None:
                    segments.append((*clipped, radius))
            previous = point
        if not points:
            raise DirectLabelBlocked(
                "direct_label_layout_unavailable", "A labelled spectral curve has no finite points."
            )
        anchor_points.append(points)
    if not segments:
        raise DirectLabelBlocked(
            "direct_label_layout_unavailable",
            "No visible spectral segments establish automatic label clearance.",
        )

    occupied: list[list[float]] = []
    total = 0.0
    anchors = []
    for item, points in zip(series, anchor_points, strict=True):
        lines = str(item.label).splitlines() or [""]
        label_width = max(_text_width(line, font_size_pt) for line in lines) + 2 * edge
        label_height = font_size_pt * PT_MM * 1.8 * len(lines) + 2 * edge
        limit_x, limit_y = width - edge - label_width, height - edge - label_height
        if limit_x < edge or limit_y < edge:
            raise DirectLabelBlocked(
                "direct_label_layout_infeasible",
                "A complete inline label cannot fit inside the fixed frame; use an explicit legend or a larger figure.",
            )
        target_x = width * 0.06 if side == "left" else width * 0.94
        near = min(points, key=lambda point: abs(point[0] - target_x))
        preferred = near[0] if side == "left" else near[0] - label_width
        preferred = min(limit_x, max(edge, preferred))
        candidates = {
            edge,
            limit_x,
            preferred,
            *(edge + (limit_x - edge) * i / 20 for i in range(21)),
        }
        best = None
        for x in sorted(candidates):
            forbidden = []
            for a, b, radius in segments:
                padding = gap + radius
                # Horizontal slab clipping yields all segment y extents over the
                # entire text width, including between original sample points.
                slab = clip_segment(a, b, [x - padding, -1e100, x + label_width + padding, 1e100])
                if slab is not None:
                    low, high = sorted((slab[0][1], slab[1][1]))
                    forbidden.append((low - padding - label_height, high + padding))
            for box in occupied:
                if x <= box[2] + gap and x + label_width >= box[0] - gap:
                    forbidden.append((box[1] - gap - label_height, box[3] + gap))
            merged: list[list[float]] = []
            for lo, hi in sorted(forbidden):
                if merged and lo <= merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], hi)
                else:
                    merged.append([lo, hi])
            positions = {edge, limit_y, min(limit_y, max(edge, near[1]))}
            positions.update(
                value
                for lo, hi in merged
                for value in (lo - 1e-7, hi + 1e-7)
                if edge <= value <= limit_y
            )
            for y in positions:
                if any(lo <= y <= hi for lo, hi in merged):
                    continue
                box = [x, y, x + label_width, y + label_height]
                if any(rectangle_distance(box, other) < gap for other in occupied):
                    continue
                score = (x - preferred) ** 2 + (y - near[1]) ** 2
                candidate = (score, x, y)
                if best is None or candidate < best:
                    best = candidate
        if best is None:
            raise DirectLabelBlocked(
                "direct_label_layout_infeasible",
                "No complete inline-label placement clears every visible curve and label inside the fixed frame; choose a legend or larger frame.",
            )
        penalty, x, y = best
        total += penalty
        occupied.append([x, y, x + label_width, y + label_height])
        # The reserve box is larger than native glyphs. Its top-left/right
        # anchor is inset by the recorded physical planning edge padding.
        xp = x + edge if side == "left" else x + label_width - edge
        yp = y + edge
        fraction = xp / width
        px = left + fraction * (right - left)
        py = top - yp / height * (top - bottom)
        anchors.append((10**px if xlog else px, 10**py if ylog else py))
    return total, anchors
