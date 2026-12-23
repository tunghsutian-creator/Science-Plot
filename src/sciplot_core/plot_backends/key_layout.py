"""One physical clearance calculation for Veusz keys, color strips and captions."""

from itertools import pairwise, chain

from sciplot_core.plot_layout.clearance import Clearance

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


class Ink(Clearance):
    def __init__(self, ir, view, frame):
        from .physical_markers import (
            physical_marker_radius_mm,
            physical_marker_occurrence,
        )

        physical = template(ir.get("rendering_contract"))
        groups = {}
        x, y, w, h = frame
        axis = max(a["style"]["line_width_pt"] for a in view["axes"]) * PT_MM / 2
        edge = render_value("legend.edge_padding_mm", ir.get("rendering_contract"))
        gap = render_value("legend.curve_clearance_mm", ir.get("rendering_contract"))
        scales = {s["id"]: s for s in ir["scales"]}
        selection = None
        for layer in view["layers"]:
            if not layer.get("visible", True):
                continue
            sx, sy = (scales[layer[t + "_scale"]] for t in "xy")
            data = coordinates(ir, layer)
            for mark in layer["marks"]:
                kind, style = mark["type"], mark["style"]
                segments, obstacles = groups.setdefault(mark["id"], ([], []))
                if kind == "rule":
                    if visible_mark(kind, style):
                        for line in mark_data_geometry(data, mark):
                            a, b = line.points[0]
                            if mark["orientation"] == "vertical":
                                u = x + w * fraction(a, sx)
                                segment = (u, y, u, y + h)
                            else:
                                v = y + h * (1 - fraction(b, sy))
                                segment = (x, v, x + w, v)
                            segments.append((*segment, style["line_width_pt"] * PT_MM / 2))
                    continue
                if kind == "scalar_grid":
                    # A continuous field has no certified free cells for an inset.
                    # Its own colour key is laid out outside the plotting area.
                    obstacles.append((x, y, x + w, y + h, 0))
                    continue
                if kind == "text" or not visible_mark(kind, style):
                    continue
                if kind == "point" and style.get("marker_density") == "physical":
                    if selection is None:
                        selection = physical_marker_occurrence(ir, view)
                        for glyph in selection.glyphs:
                            key = glyph.representative.mark_id
                            groups.setdefault(key, ([], []))[1].append(
                                (glyph.x_mm, glyph.y_mm, glyph.x_mm, glyph.y_mm, glyph.radius_mm)
                            )
                    continue
                radius = (
                    physical_marker_radius_mm(mark)
                    if kind == "point"
                    else 0
                    if kind == "bar"
                    else style.get("line_width_pt", style.get("border_width_pt", 0)) * PT_MM / 2
                )
                curve = ir.get("display_curves", {}).get(mark["id"], {}).get("curve")
                for part in mark_data_geometry(data, mark, display=curve):
                    if kind == "point" and part.run_index % style.get("marker_thin_factor", 1):
                        continue
                    points = [
                        (x + w * fraction(u, sx), y + h * (1 - fraction(v, sy)))
                        for u, v in part.points
                    ]
                    if kind == "errorbar":
                        half = style["cap_width_pt"] * PT_MM / 2
                        obstacles.extend((a - half, b, a + half, b, radius) for a, b in points)
                    if len(points) == 1 or part.kind == "polygon":
                        a, b = zip(*points, strict=True)
                        obstacles.append((min(a), min(b), max(a), max(b), radius))
                        continue
                    for (a, b), (u, v) in pairwise(points):
                        segments.append((a, b, u, v, radius))
        self.groups = groups
        super().__init__(
            frame,
            physical,
            axis,
            edge,
            gap,
            list(chain.from_iterable(g[0] for g in groups.values())),
            list(chain.from_iterable(g[1] for g in groups.values())),
        )

    def per_mark(self):
        """Keep object ownership through the same physical projections used by the key."""
        for identity, (segments, obstacles) in self.groups.items():
            if segments or obstacles:
                yield (
                    identity,
                    Clearance(
                        self.frame,
                        self.physical,
                        self.axis,
                        self.edge,
                        self.gap,
                        segments,
                        obstacles,
                    ),
                )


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
        frame = next(p["plot_mm"] for p in ir["layout"]["panels"] if p["view_id"] == ident)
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
                dict(
                    code="legend_clearance",
                    semantic_id=ident,
                    **audit,
                    **(
                        dict(
                            axis_deficit_mm=round(max(ink.edge - axis, 0), 3),
                            data_deficit_mm=round(max(ink.gap - data, 0), 3),
                            remedy="Shorten legend entries or select a wider panel.",
                        )
                        if ink.physical
                        else {}
                    ),
                )
            )
