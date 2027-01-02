"""Conservative physical decoration budgets; final native metrics are audited."""

from __future__ import annotations

import math
import unicodedata
from typing import Any

from sciplot_core.rendering_contract.native_key_budget import native_key_budget

PT_MM = 25.4 / 72.0
VISIBLE_GUTTERS = "visible_gutters_v3"
PHYSICAL_PROJECTIONS = "physical_projections_v4"
VISIBLE_POLICIES = (VISIBLE_GUTTERS, PHYSICAL_PROJECTIONS)
DECORATED_AXIS_POLICIES = (
    "decorated_secondary_sides_v1",
    "decorated_secondary_sides_v2",
    *VISIBLE_POLICIES,
)


def physical_projection(ir):
    margins = ir.get("style_provenance", {}).get("figure:panel_margins_mm", {})
    return margins.get("policy") == PHYSICAL_PROJECTIONS


def text_width_mm(text: str, font_size_pt: float) -> float:
    """An explicit conservative estimate, never presented as native text bounds."""
    return _text_cells(text) * font_size_pt * PT_MM * 0.72


def _text_cells(text: str) -> float:
    return sum(1.7 if unicodedata.east_asian_width(char) in {"W", "F"} else 1.0 for char in text)


def iso_line(item, scales, frame):
    """Clip an infinite line in linear or log coordinates, then project to page mm."""
    sx, sy = scales
    if sx["transform"] != sy["transform"] or any(s["quantity"] == "category" for s in scales):
        raise ValueError("iso_line requires two linear or two logarithmic axes.")

    def transform(v):
        if sx["transform"] == "log":
            if v <= 0:
                raise ValueError("iso_line logarithmic coordinates must be positive.")
            return math.log10(v)
        return v

    fields = item.keys() & {"through", "slope", "p1", "p2"}
    if fields == {"through", "slope"}:
        a, b = map(transform, item["through"])
        dx, dy = 1.0, item["slope"]
    elif fields == {"p1", "p2"}:
        a, b = map(transform, item["p1"])
        u, v = map(transform, item["p2"])
        dx, dy = u - a, v - b
    else:
        raise ValueError("Supply iso_line through and slope, or p1 and p2.")
    if not all(map(math.isfinite, (a, b, dx, dy))) or dx == dy == 0:
        raise ValueError("Use distinct finite iso_line coordinates.")
    lo, hi = -math.inf, math.inf
    fractions = []
    for origin, delta, scale in ((a, dx, sx), (b, dy, sy)):
        start, end = map(transform, scale["domain"])
        if delta:
            low, high = sorted(((start - origin) / delta, (end - origin) / delta))
            lo, hi = max(low, lo), min(high, hi)
        elif not start <= origin <= end:
            lo = hi
        if scale["direction"] == "descending":
            start, end = end, start
        fractions.append(((origin - start) / (end - start), delta / (end - start)))
    if not lo < hi:
        raise ValueError(f"iso_line {item.get('id', '')} is outside the visible axis limits.")
    x, y, w, h = frame
    (fx, du), (fy, dv) = fractions
    p, q = [(x + w * (fx + du * t), y + h * (1 - fy - dv * t)) for t in (lo, hi)]
    vx, vy = q[0] - p[0], q[1] - p[1]
    length = math.hypot(vx, vy)
    if not math.isfinite(length) or length <= 1e-10:
        raise ValueError("iso_line is outside the visible axis limits.")
    angle = math.degrees(math.atan2(vy, vx))
    if angle > 90 or angle <= -90:
        angle += 180 if angle <= -90 else -180
    t = item.get("text_position", 0.5)
    theta = math.radians(angle)
    label = [p[0] + t * vx + 1.1 * math.sin(theta), p[1] + t * vy - 1.1 * math.cos(theta)]
    return p, q, label, angle


def suppression(layout: dict[str, Any], axes: list[dict[str, Any]]) -> set[str]:
    cells = {cell["view_id"]: cell for cell in layout["cells"]}
    hidden: set[str] = set()
    for group in layout.get("resolve", []):
        for dimension in ("x", "y"):
            if group.get(dimension) != "shared":
                continue
            candidates = [
                axis
                for axis in axes
                if axis["view_id"] in group["views"]
                and axis["side"] in ({"bottom", "top"} if dimension == "x" else {"left", "right"})
                and axis["visible"]
            ]
            for axis in candidates:
                own = cells[axis["view_id"]]
                for other in candidates:
                    if (
                        other["id"] == axis["id"]
                        or other["scale_id"] != axis["scale_id"]
                        or other["side"] != axis["side"]
                    ):
                        continue
                    peer = cells[other["view_id"]]
                    track = "column" if dimension == "x" else "row"
                    aligned = own[track] == peer[track] and own.get(track + "_span", 1) == peer.get(
                        track + "_span", 1
                    )
                    outer = {
                        "bottom": peer["row"] + peer.get("row_span", 1)
                        > own["row"] + own.get("row_span", 1),
                        "top": peer["row"] < own["row"],
                        "left": peer["column"] < own["column"],
                        "right": peer["column"] + peer.get("column_span", 1)
                        > own["column"] + own.get("column_span", 1),
                    }[axis["side"]]
                    if aligned and outer:
                        hidden.add(axis["id"])
    return hidden


def axis_ink_deficits(views, labels, *, retry=False, bottom=None):
    """Use native glyph bounds for both raised title runs and the widest visible tick."""
    axes = {
        a["id"]: (v["id"], a["id"], a["side"])
        for v in views
        if "coordinate" not in v
        for a in v["axes"]
        if (a["side"] == "left" or (bottom is not None and a["side"] == "bottom"))
        and a["visible"]
        and a["label_visible"]
    }
    left, pinned, ticks = {}, {}, {}
    for label in labels:
        key = axes.get(label["id"])
        if key and label["role"] in {"axis_label", "tick_label"}:
            x, y, width, height = label["bounds_mm"]
            if key[2] == "bottom":
                x, width, height = bottom - y - height, height, width
            left[key] = min(left.get(key, 0.8), x)
            if height > width and abs(x) < 1e-6:
                pinned[key] = width
            elif width >= height:
                ticks[key] = min(ticks.get(key, x), x)
    for key, x in left.items():
        if x < 0.8:
            # Veusz can clamp a title at zero and hide the widest ticks. On
            # retry allow its measured breadth plus room for the missing ticks.
            extra = 0
            if retry and key in pinned:
                width = pinned[key]
                extra = max(width / 2, 2 * width - ticks.get(key, width))
            view, axis, side = key
            yield dict(
                code=side + "_axis_ink",
                role="axis_label",
                view_id=view,
                semantic_id=axis,
                axis="y" if side == "left" else "x",
                deficit_mm=round(0.8 - x, 6),
                retry_mm=extra,
            )


def extra_title_mm(axis, default_size):
    if not axis["visible"] or not axis["label_visible"]:
        return 0
    lines = axis.get("label_lines", [axis["label"]])
    return (len(lines) - 1) * axis["style"].get("font_size_pt", default_size) * PT_MM * 1.35


def decoration_budget(
    axes: list[dict[str, Any]], hidden: set[str], *, panel_label_height_mm: float, has_label: bool
) -> dict[str, float]:
    budget = {side: 2.0 for side in ("left", "right", "top", "bottom")}
    budget.update(min_width=12.0, min_height=12.0)
    if has_label:
        budget["top"] += panel_label_height_mm
    for axis in axes:
        if not axis["visible"] or axis["id"] in hidden:
            continue
        font = float(axis["style"]["font_size_pt"])
        tick_length = float(axis["style"]["tick_length_pt"]) * PT_MM
        ticks = axis.get("tick_labels", ["−0.00000", "0.00000"])
        if not axis.get("tick_labels_visible", True):
            ticks = []
        if not axis.get("ticks_visible", True):
            tick_length = 0
        widest = max((text_width_mm(str(label), font) for label in ticks), default=0.0)
        label = str(axis["label"]) if axis["label_visible"] else ""
        horizontal = axis["side"] in {"bottom", "top"}
        thickness = font * PT_MM * 1.7 if horizontal else widest
        thickness += tick_length + 2.0
        if label:
            thickness += font * PT_MM * 1.8 + 1.5 + extra_title_mm(axis, font)
            key = "min_width" if horizontal else "min_height"
            budget[key] = max(
                budget[key],
                max(text_width_mm(line, font) for line in axis.get("label_lines", [label])) + 3.0,
            )
        budget[axis["side"]] += thickness
        if horizontal:
            # End ticks extend half their measured width past the plot spine.
            budget["left"] = max(budget["left"], widest * 0.5 + 1.5)
            budget["right"] = max(budget["right"], widest * 0.5 + 1.5)
        else:
            budget["top"] = max(budget["top"], font * PT_MM + 1.5)
            budget["bottom"] = max(budget["bottom"], font * PT_MM + 1.5)
    return budget


def compact_right_power10_budget(axis: dict[str, Any]) -> float | None:
    """Budget the native %Ve spellings of exact decades, not fake decimal labels.

    The deliberately narrow branch does not alter tick values, typography, or
    other axis layouts. Native text bounds still gate publication.
    """
    if axis.get("tick_notation") != "power10" or not axis["ticks"]:
        return None
    exponents = []
    for tick in axis["ticks"]:
        if tick <= 0.0:
            return None
        log_tick = math.log10(tick)
        exponent = round(log_tick)
        if not math.isclose(log_tick, exponent, abs_tol=1e-11, rel_tol=0.0):
            return None
        exponents.append(exponent)
    style = axis["style"]
    em = float(style["font_size_pt"]) * PT_MM
    # Two base digits plus the largest signed superscript exponent. These
    # remain conservative glyph estimates; the renderer measures actual ink.
    tick_width = em * (2 * 0.72 + 0.50 * max(len(str(exp)) for exp in exponents))
    tick_length = (
        float(style["tick_length_pt"]) * PT_MM if style["tick_direction"] == "out" else 0.0
    )
    padding = float(style.get("tick_label_padding_pt", 0.0)) * PT_MM
    title_width = (
        1.20 * em + float(style.get("label_padding_pt", 0.0)) * PT_MM
        if axis["label_visible"] and axis["label"]
        else 0.0
    )
    return tick_width + tick_length + padding + title_width + 2.0


def guide_metrics(guide: dict[str, Any]) -> tuple[float, float, float]:
    """Budget width, height and inset in mm; native text is measured separately."""
    font = float(guide["style"]["font_size_pt"])
    labels = [str(entry["label"]) for entry in guide.get("entries", [])]
    columns = int(guide["columns"])
    rows = (len(labels) + columns - 1) // columns
    if guide.get("text_layout") == "legend-metric-flow":
        # Flow keys use configured native chrome, not the placeholder symbols
        # and 13 mm padding reserved for individually positioned labels.
        style = guide["style"]
        # Native corner keys inset by one line-height on both axes.
        return native_key_budget(
            labels=labels if "native_layout" in guide else None,
            label_cells=max(
                (
                    _text_cells(line)
                    for label in labels
                    for line in (label.split("\n") if "native_layout" in guide else [label])
                ),
                default=0,
            ),
            font_size_pt=font,
            key_length_mm=float(style["key_length_mm"]),
            columns=columns,
            rows=max(1, rows),
            frame_visible=bool(style["frame_visible"]),
            margin_size=float(style["margin_size"]),
        )
    cell_width = max((text_width_mm(label, font) for label in labels), default=0.0) + 9.0
    return columns * cell_width + 4.0, rows * font * PT_MM * 1.8 + 4.0, 1.0


def guide_size(guide: dict[str, Any]) -> tuple[float, float]:
    width, height, _ = guide_metrics(guide)
    return width, height
