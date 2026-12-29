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
        areas = self.areas_by_id = {}
        x, y, w, h = frame
        axis = max(a["style"]["line_width_pt"] for a in view["axes"]) * PT_MM / 2
        edge = render_value("legend.edge_padding_mm", ir.get("rendering_contract"))
        gap = render_value("legend.curve_clearance_mm", ir.get("rendering_contract"))
        scales = {s["id"]: s for s in ir["scales"]}
        selection = None
        if "media" in view:
            groups[view["id"] + ":media"] = ([], [(x, y, x + w, y + h, 0)])
        if coord := view.get("coordinate"):
            key = view["id"] + ":domain"
            groups[key] = ([], [])
            if coord["kind"] == "ternary":
                areas[key] = [([[(x, y + h), (x + w, y + h), (x + w / 2, y)]], axis)]
            else:
                groups[key][1].append((x + w / 2, y + h / 2, x + w / 2, y + h / 2, w / 2 + axis))
        for layer in view["layers"]:
            if not layer.get("visible", True):
                continue
            sx, sy = (scales[layer[t + "_scale"]] for t in "xy")
            data = coordinates(ir, layer)
            for mark in layer["marks"]:
                kind, style = mark["type"], mark["style"]
                segments, obstacles = groups.setdefault(mark["id"], ([], []))
                surfaces = areas.setdefault(mark["id"], [])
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
                    from sciplot_core.plot_grammar.scalar_grids import mask_runs

                    grid = ir["scalar_grids"][mark["id"]]
                    for a, b, c, d in mask_runs(grid):
                        rect = (
                            max(x, x + w * fraction(a, sx)),
                            max(y, y + h * (1 - fraction(d, sy))),
                            min(x + w, x + w * fraction(c, sx)),
                            min(y + h, y + h * (1 - fraction(b, sy))),
                            0,
                        )
                        if rect[2] > rect[0] and rect[3] > rect[1]:
                            obstacles.append(rect)
                    continue
                if kind == "text" or not visible_mark(kind, style):
                    continue
                if kind == "point" and "size" in data:
                    from sciplot_core.plot_grammar.continuous import diameter

                    for a, b, s in zip(data["x"], data["y"], data["size"], strict=True):
                        if None not in (a, b):
                            u, v = x + w * fraction(a, sx), y + h * (1 - fraction(b, sy))
                            obstacles.append((u, v, u, v, diameter(view["bubble"], s) * PT_MM / 2))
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
                    physical_marker_radius_mm(mark, binding=ir.get("rendering_contract"))
                    if kind == "point"
                    else 0
                    if kind == "bar"
                    else style.get("line_width_pt", style.get("border_width_pt", 0)) * PT_MM / 2
                )
                curve = ir.get("display_curves", {}).get(mark["id"], {}).get("curve")

                def page(points, sx=sx, sy=sy):
                    return [
                        (x + w * fraction(u, sx), y + h * (1 - fraction(v, sy))) for u, v in points
                    ]

                if kind == "polygon" and "parts" not in mark:
                    from sciplot_core.plot_grammar.vertices import paths

                    for _, rings in paths(data, True):
                        projected = [page(ring) for ring in rings]
                        if style["fill_opacity"]:
                            surfaces.append((projected, radius))
                        else:
                            for ring in projected:
                                segments.extend(
                                    (*a, *b, radius) for a, b in pairwise((*ring, ring[0]))
                                )
                    continue
                for part in mark_data_geometry(data, mark, display=curve, axis_min=sy["domain"][0]):
                    if kind == "segment":
                        from sciplot_core.plot_grammar.vertices import arrows

                        for head in arrows(*part.points, mark, (sx, sy), (w, h)):
                            surfaces.append(([page(head)], 0))
                    if kind == "point" and part.run_index % style.get("marker_thin_factor", 1):
                        continue
                    points = [
                        (x + w * fraction(u, sx), y + h * (1 - fraction(v, sy)))
                        for u, v in part.points
                    ]
                    if kind == "errorbar":
                        half = style["cap_width_pt"] * PT_MM / 2
                        if part.error_axis == "x":
                            obstacles.extend((a, b - half, a, b + half, radius) for a, b in points)
                        else:
                            obstacles.extend((a - half, b, a + half, b, radius) for a, b in points)
                    if part.kind == "polygon" and kind != "bar":
                        surfaces.append(([points], radius))
                        continue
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
            list(chain.from_iterable(areas.values())),
        )

    def per_mark(self):
        """Keep object ownership through the same physical projections used by the key."""
        for identity, (segments, obstacles) in self.groups.items():
            surfaces = self.areas_by_id.get(identity, [])
            if segments or obstacles or surfaces:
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
                        surfaces,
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
        if node["type"] == "key" and "cell" in guide:
            x, y, w, h = node["allowed_bounds_mm"]
            gap = min(left - x, t - y, x + w - r, y + h - b)
            if gap < -0.001:
                report["hard"].append(
                    dict(code="legend_cell_overflow", semantic_id=guide["id"], gap_mm=gap)
                )
            report.setdefault("legend_clearance", {})[guide["id"]] = dict(
                rect_mm=rect, cell_mm=[x, y, w, h], edge_mm=gap
            )
            continue
        frame = next(p["plot_mm"] for p in ir["layout"]["panels"] if p["view_id"] == ident)
        view = next(v for v in ir["views"] if v["id"] == ident)
        ink = Ink(ir, view, frame)
        axis, data = ink.gaps(rect)
        if cells:
            data = ink.gaps(origin, cells)[1]
        if node.get("outside"):
            axis = left - frame[0] - frame[2] - ink.axis
        protected = (
            "coordinate" in view
            or "media" in view
            or any(m["type"] == "scalar_grid" for layer in view["layers"] for m in layer["marks"])
        )
        if protected and data < ink.gap - 0.001:
            report["hard"].append(
                dict(
                    code="coordinate_legend_overlap",
                    semantic_id=ident,
                    other_id=ident + ":domain",
                    gap_mm=data,
                    threshold_mm=ink.gap,
                    deficit_mm=ink.gap - data,
                )
            )
        audit = dict(rect_mm=rect, axis_mm=round(axis, 3), data_mm=round(data, 3))
        if node["type"] == "key" and "native_layout" in guide:
            audit["columns"] = box.columns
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
    _bracket_clearance(ir, nodes, report, observations)


def _bracket_clearance(ir, nodes, report, observations):
    """Keep the comparison mark clear of both the printed key and its swatches."""
    from sciplot_core.plot_layout.publication import _rectangle_gap

    brackets = [n for n in nodes if "bracket_mm" in n]
    if not brackets:
        return
    labels = {t["semantic_id"]: t["bounds_mm"] for t in observations}
    gap = render_value("legend.curve_clearance_mm", ir.get("rendering_contract"))
    for guide in ir["guides"]:
        key = guide.get("view_id")
        if not guide["visible"] or not key or "cell" in guide:
            continue
        if guide.get("text_layout") == "legend-metric-flow":
            boxes = [report["legend_clearance"][key]["rect_mm"]]
        else:
            # The resolved key draws each symbol separately from the measured label.
            boxes = [entry["symbol_mm"] for entry in guide["entries"]]
            boxes.extend(
                b for name, b in labels.items() if name.startswith(guide["id"] + ":entry:")
            )
        top = guide["location"].startswith("top")
        for node in brackets:
            if node["view_id"] != key:
                continue
            identity = node["semantic_id"]
            parts = [node["bracket_mm"], labels[identity]]
            pairs = [(a, b) for a in parts for b in boxes if _rectangle_gap(a, b) < gap - 0.001]
            if not pairs:
                continue
            deficit = max(
                (b[1] + b[3] - a[1] if top else a[1] + a[3] - b[1]) + gap for a, b in pairs
            )
            report["hard"].append(
                dict(
                    code="response_clearance",
                    view_id=key,
                    semantic_id=identity,
                    other_id=guide["id"],
                    edge="top" if top else "bottom",
                    deficit_mm=round(deficit, 6),
                    threshold_mm=gap,
                    gap_mm=round(min(_rectangle_gap(a, b) for a, b in pairs), 6),
                )
            )
