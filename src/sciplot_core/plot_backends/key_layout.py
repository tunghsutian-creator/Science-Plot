"""One physical clearance calculation for Veusz keys, color strips and captions."""

from math import ceil, hypot
from itertools import pairwise

import numpy as np

from sciplot_core.plot_grammar.mark_geometry import (
    fraction,
    mark_data_geometry,
    visible_mark,
)
from sciplot_core.plot_layout.decorations import PT_MM, text_width_mm
from sciplot_core.rendering_contract.registry import render_value
from sciplot_core.plot_layout.physical import template
from .figure_marks import coordinates


def advance(text, style, bold=False):
    from PyQt6.QtGui import QFont, QFontMetricsF, QGuiApplication

    size = style["font_size_pt"]
    if not QGuiApplication.instance():
        return text_width_mm(text, size)
    font = QFont(style["font_family"])
    font.setPixelSize(1000)
    font.setBold(bold)
    return QFontMetricsF(font).horizontalAdvance(text) * size * PT_MM / 1000


class Ink:
    def __init__(self, ir, view, frame):
        from .physical_markers import (
            physical_marker_radius_mm,
            physical_marker_occurrence,
        )

        self.frame = frame
        self.physical = template(ir.get("rendering_contract"))
        self.segments = []
        x, y, w, h = frame
        self.axis = max(a["style"]["line_width_pt"] for a in view["axes"]) * PT_MM / 2
        self.edge = render_value("legend.edge_padding_mm", ir.get("rendering_contract"))
        self.gap = render_value("legend.curve_clearance_mm", ir.get("rendering_contract"))
        scales = {s["id"]: s for s in ir["scales"]}
        obstacles = []
        selection = None
        for layer in view["layers"]:
            if not layer.get("visible", True):
                continue
            sx, sy = (scales[layer[t + "_scale"]] for t in "xy")
            data = coordinates(ir, layer)
            for mark in layer["marks"]:
                kind, style = mark["type"], mark["style"]
                if kind in ("rule", "text", "scalar_grid") or not visible_mark(
                    kind, style
                ):
                    continue
                if kind == "point" and style.get("marker_density") == "physical":
                    if selection is None:
                        selection = physical_marker_occurrence(ir, view)
                        obstacles.extend(
                            (s.x_mm, s.y_mm, s.x_mm, s.y_mm, s.radius_mm)
                            for s in selection.glyphs
                        )
                    continue
                radius = (
                    physical_marker_radius_mm(mark)
                    if kind == "point"
                    else 0 if kind == "bar" else style.get("line_width_pt", style.get("border_width_pt", 0))
                    * PT_MM
                    / 2
                )
                curve = ir.get("display_curves", {}).get(mark["id"], {}).get("curve")
                for part in mark_data_geometry(data, mark, display=curve):
                    if kind == "point" and part.run_index % style.get(
                        "marker_thin_factor", 1
                    ):
                        continue
                    points = [
                        (x + w * fraction(u, sx), y + h * (1 - fraction(v, sy)))
                        for u, v in part.points
                    ]
                    if kind == "errorbar":
                        half = style["cap_width_pt"] * PT_MM / 2
                        obstacles.extend(
                            (a - half, b, a + half, b, radius) for a, b in points
                        )
                    if len(points) == 1 or part.kind == "polygon":
                        a, b = zip(*points, strict=True)
                        obstacles.append((min(a), min(b), max(a), max(b), radius))
                        continue
                    for (a, b), (u, v) in pairwise(points):
                        if self.physical:
                            self.segments.append((a,b,u,v,radius))
                            continue
                        # Bound a diagonal by short rectangles. No curve may slip
                        # through a key just because its vertices are far apart.
                        n = min(256, max(1, ceil(min(abs(a - u), abs(b - v)) / 0.25)))
                        for i in range(n):
                            dx, dy = (u - a) / n, (v - b) / n
                            obstacles.append(
                                (
                                    a + i * dx + min(0, dx),
                                    b + i * dy + min(0, dy),
                                    a + i * dx + max(0, dx),
                                    b + i * dy + max(0, dy),
                                    radius,
                                )
                            )
        self.segments = np.asarray(self.segments, dtype=float).reshape(-1, 5).T
        self.obstacles = np.array(obstacles, dtype=float).reshape(-1, 5).T

    def gaps(self, rect, cells=()):
        if cells:
            x, y, _, _ = rect
            return self.gaps(rect)[0], min(
                self.gaps((x + a, y + b, w, h))[1] for a, b, w, h in cells
            )
        x, y, w, h = rect
        a, b, u, v, r = self.obstacles
        dx = np.maximum(0, np.maximum(a - x - w, x - u))
        dy = np.maximum(0, np.maximum(b - y - h, y - v))
        data = float((np.hypot(dx, dy) - r).min(initial=1e6))
        if self.segments.size:
            # Exact segment distance: orthogonal projections of the four corners,
            # endpoints and intersections. No interpolation or vertex sampling.
            a, b, u, v, r = self.segments
            dx, dy = u - a, v - b
            d2 = np.maximum(1e-30, dx * dx + dy * dy)
            s = np.minimum.reduce(
                [
                    np.hypot(
                        np.maximum(0, np.maximum(x - i, i - x - w)),
                        np.maximum(0, np.maximum(y - j, j - y - h)),
                    )
                    for i, j in ((a, b), (u, v))
                ]
            )
            for i in (x, x + w):
                for j in (y, y + h):
                    k = np.clip(((i - a) * dx + (j - b) * dy) / d2, 0, 1)
                    s = np.minimum(s, np.hypot(a + dx * k - i, b + dy * k - j))
            # Separating axes of a segment and an axis-aligned rectangle.
            hit = (
                (np.minimum(a, u) <= x + w)
                & (np.maximum(a, u) >= x)
                & (np.minimum(b, v) <= y + h)
                & (np.maximum(b, v) >= y)
                & (
                    abs((x + w / 2 - a) * dy - (y + h / 2 - b) * dx)
                    <= (w * abs(dy) + h * abs(dx)) / 2
                )
            )
            data = min(data, float((np.where(hit, 0, s) - r).min()))
        left, t, width, height = self.frame
        axis = (
            min(x - left, left + width - x - w, y - t, t + height - y - h) - self.axis
        )
        return axis, data

    def place(self, width, height, preferred, *, avoid=(), fixed=False, cells=()):
        origin, t, w, h = self.frame
        pad = self.edge + self.axis + (self.physical["key_pad_mm"] if self.physical else 0.18)
        left, top = origin + pad, t + pad
        right, bottom = origin + w - pad - width, t + h - pad - height
        corners = {
            "top-right": (right, top),
            "top-left": (left, top),
            "bottom-left": (left, bottom),
            "bottom-right": (right, bottom),
        }
        if preferred == "top-center":
            corners[preferred] = ((left + right) / 2, top)
        candidates = [corners[preferred]]
        if not fixed:
            candidates.extend(corners.values())
            for j in range(1, 12):
                f = j / 12
                candidates.extend((x, top + (bottom - top) * f) for x in (left, right))
                candidates.extend((left + (right - left) * f, y) for y in (top, bottom))
        best = None
        for x, y in candidates:
            rect = [x, y, width, height]
            edge, gap = self.gaps(rect, cells)
            for a, b, u, v in avoid:
                gap = min(
                    gap,
                    hypot(
                        max(a - x - width, x - a - u, 0),
                        max(b - y - height, y - b - v, 0),
                    ),
                )
            score = min(edge - self.edge, gap - self.gap)
            if score >= 0.06:
                return rect
            if best is None or score > best[0]:
                best = score, rect
        return best[1]


def native_cells(box, dpi, pad):
    unit = 25.4 / dpi
    return [
        (x * unit, y * unit, w * unit + 2 * pad, h * unit + 2 * pad)
        for x, y, w, h in getattr(box, "cells", ())
    ]


def audit_keys(ir, nodes, loaded, helper, dpi, report, observations):
    """Measure the bound native key or the entire strip including its labels."""
    from .house_guides import pen_inset

    for node in nodes:
        cells = ()
        if node["type"] == "key":
            ident = node["view_id"]
            guide = next(g for g in ir["guides"] if g["id"] == node["semantic_id"])
            key = loaded.resolveWidgetPath(None, node["path"])
            (box,) = helper.getControlGraph(key)
            pad = pen_inset(guide)
            cells = native_cells(box, dpi, pad)
            x, y, w, h = [v * 25.4 / dpi for v in (*box.posn, *box.dims)]
            rect = [x - pad, y - pad, w + 2 * pad, h + 2 * pad]
        elif "key_box_mm" in node:
            ident = node["key_view"]
            rect = node["key_box_mm"]
        else:
            continue
        origin = rect
        x, y, w, h = rect
        left, t, r, b = x, y, x + w, y + h
        for item in observations:
            if item["role"] == "legend" and item.get("view_id") == ident:
                a, c, u, v = item["bounds_mm"]
                left, t, r, b = min(a, left), min(c, t), max(a + u, r), max(b, c + v)
        rect = [left, t, r - left, b - t]
        frame = next(
            p["plot_mm"] for p in ir["layout"]["panels"] if p["view_id"] == ident
        )
        view = next(v for v in ir["views"] if v["id"] == ident)
        ink = Ink(ir, view, frame)
        axis, data = ink.gaps(rect)
        if cells:
            data = ink.gaps(origin, cells)[1]
        if node.get("outside"):
            axis = left - frame[0] - frame[2] - ink.axis
        audit = dict(rect_mm=rect, axis_mm=round(axis, 3), data_mm=round(data, 3))
        report.setdefault("legend_clearance", {})[ident] = audit
        if axis < ink.edge - 0.001 or data < ink.gap - 0.001:
            report["soft"].append(
                dict(code="legend_clearance", semantic_id=ident, **audit, **(
                    dict(axis_deficit_mm=round(max(ink.edge-axis,0),3),
                         data_deficit_mm=round(max(ink.gap-data,0),3),
                         remedy="Shorten legend entries or select a wider panel.") if ink.physical else {}))
            )
