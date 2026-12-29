"""Isolated native plotter for XYZ data. All inputs come from the reloaded VSZ."""

from contextlib import contextmanager
from itertools import pairwise
import json

import numpy as np
from veusz import document, setting, utils
from veusz.helpers import threed
from veusz.widgets.plotters3d import GenericPlotter3D

from sciplot_core.plot_grammar.continuous import color, diameter


@contextmanager
def registered():
    # Register only for this document. Do not alter subsequent 2D stylesheets.
    from .surface import MeasuredSurface

    previous = document.thefactory.regwidgets[MeasuredSurface.typename]
    document.thefactory.register(MeasuredSurface)
    document.thefactory.register(SpatialPlotter)
    try:
        yield
    finally:
        del document.thefactory.regwidgets[SpatialPlotter.typename]
        document.thefactory.register(previous)


class SpatialPlotter(GenericPlotter3D):
    typename = "sciplot3d"

    @classmethod
    def addSettings(cls, s):
        super().addSettings(s)
        s.add(setting.Str("geometry", ""))

    def dataDrawToObject(self, painter, axes):
        spec = json.loads(self.settings.geometry)
        values = {k: self.document.data[name].data for k, name in spec["columns"].items()}
        points = np.column_stack(
            [axis.dataToLogicalCoords(values[d]) for d, axis in zip("xyz", axes, strict=True)]
        )
        walls = spec["walls"]
        root = threed.ObjectContainer()
        pens = Primitives(root, spec, getattr(self.document, "_sciplot_svg_inks", None))
        if spec.get("solid"):
            base = axes[2].dataToLogicalCoords(np.array([spec["z_base"]]))[0]
            pens.solids(points, values, base)
            return root
        if spec.get("drop_lines", "none") != "none":
            from .surface import drops

            drops(pens, points, values, axes, self.document.data[spec["grid"]], spec["drop_lines"])
        pens.series(points, values)
        for dim, wall, side in ((2, "xy", 0), (1, "xz", 1), (0, "yz", 0)):
            if walls.get(wall):
                shadow = points.copy()
                shadow[:, dim] = (
                    side if axes[dim].settings.min < axes[dim].settings.max else 1 - side
                )
                pens.series(shadow, values, wall)
                if walls.get("drop_lines"):
                    pens.lines(
                        points,
                        shadow,
                        "#B6BDC5",
                        spec.get("guide_width_pt", 0.32),
                        "drop-" + wall,
                        True,
                    )
        return root


class Primitives:
    def __init__(self, root, spec, inks):
        self.root, self.spec, self.inks = root, spec, inks
        self.factor = spec["factor"]

    def rgb(self, ink, part):
        if self.inks is not None:
            # A scene is a single paint record. Tag before BSP subdivision so
            # even interleaved fragments with identical ink keep their owner.
            key = (self.spec["target"], self.spec["mark"], part, ink)
            ink = self.inks.setdefault(key, f"#{len(self.inks) + 1:06x}")
        return tuple(int(ink[i : i + 2], 16) / 255 for i in (1, 3, 5))

    def lines(self, a, b, ink, width, part, dash=False, opacity=1):
        prop = threed.LineProp(
            *self.rgb(ink, part), width=width * self.factor, refl=0, trans=1 - opacity
        )
        if dash:
            prop.setDashPattern(threed.ValVector(np.array([3.0, 3.0])))
        self.root.addObject(
            threed.LineSegments(threed.ValVector(np.ravel(a)), threed.ValVector(np.ravel(b)), prop)
        )

    def face(self, ink, part, opacity=1):
        # Veusz outlines exactly opaque facets with a fixed seam pen. Request
        # fill-only facets. The renderer truncates 255 * (1 - trans), so keep
        # a nonzero flag whose subtraction rounds back to exactly one.
        trans = 1 - opacity
        if not trans and "guide_width_pt" in self.spec:
            trans = 1e-20
        return threed.SurfaceProp(*self.rgb(ink, part), trans=trans, refl=0)

    def triangle(self, a, b, c, ink, part, opacity=1):
        prop = self.face(ink, part, opacity)
        self.root.addObject(threed.Triangle(*(threed.Vec3(*p) for p in (a, b, c)), prop))

    def solids(self, points, values, base):
        s = self.spec
        if "color" in values:
            inks = [color(s["field"], v) for v in values["color"]]
        else:
            palette = s["palette"]
            table = {v: palette[i % len(palette)] for i, v in enumerate(s["groups"])}
            inks = [table[v] for v in values[s["color_axis"]]]
        if s["solid"] == "bar":
            dx, dy = s["half_width"]
            for (x, y, z), ink in zip(points, inks, strict=True):
                dark = "#" + "".join(
                    f"{round(int(ink[i : i + 2], 16) * 0.64):02x}" for i in (1, 3, 5)
                )
                pen = threed.LineProp(
                    *self.rgb(dark, "bar-edge"),
                    width=s.get("axis_width_pt", 0.36) * self.factor,
                    refl=0,
                )
                face = self.face(ink, "bar-face")
                extents = (x - dx, x + dx, y - dy, y + dy, min(z, base), max(z, base))
                self.root.addObject(
                    threed.MultiCuboid(
                        *(threed.ValVector(np.array([v])) for v in extents), pen, face
                    )
                )
            return
        groups = {}
        for i, v in enumerate(values["y"]):
            groups.setdefault(v, []).append(i)
        for rows in groups.values():
            ink = inks[rows[0]]
            for i, j in pairwise(rows):
                a, b = points[i], points[j]
                p, q = a.copy(), b.copy()
                p[2] = q[2] = base
                # Split at the physical baseline instead of drawing a self-intersecting quad.
                if (a[2] - base) * (b[2] - base) < 0:
                    cut = a + (b - a) * ((base - a[2]) / (b[2] - a[2]))
                    self.triangle(a, p, cut, ink, "curtain", s["fill_opacity"])
                    self.triangle(cut, b, q, ink, "curtain", s["fill_opacity"])
                else:
                    if a[2] != base:
                        self.triangle(a, p, q, ink, "curtain", s["fill_opacity"])
                    if b[2] != base:
                        self.triangle(a, b, q, ink, "curtain", s["fill_opacity"])
            curve = points[rows]
            self.lines(curve[:-1], curve[1:], ink, s["style"]["line_width_pt"], "ridge")

    def series(self, points, values, wall=None):
        s = self.spec
        style = s["style"]
        field = s["field"]
        sizes = values.get("size")
        colors = values.get("color")
        if s["kind"] == "line":
            if len(points) < 2:
                raise ValueError("A spatial trajectory requires two or more observations.")
            for i, (p, q) in enumerate(pairwise(points)):
                ink = (
                    color(field, colors[i] / 2 + colors[i + 1] / 2)
                    if colors is not None
                    else style["line_color"]
                )
                width = (
                    diameter(s["bubble"], sizes[i] / 2 + sizes[i + 1] / 2)
                    if sizes is not None
                    else style["line_width_pt"]
                )
                self.lines(
                    p,
                    q,
                    "#BAC2CA" if wall else ink,
                    s.get("guide_width_pt", 0.5) if wall else width,
                    wall or "trajectory",
                    not wall and style.get("line_style") == "dashed",
                )
        else:
            for i, point in enumerate(points):
                ink = (
                    color(field, colors[i])
                    if colors is not None
                    else style.get("marker_fill_color", style["marker_color"])
                )
                size = (
                    diameter(s["bubble"], sizes[i])
                    if sizes is not None
                    else style["marker_size_pt"]
                )
                radius = (min(1.6, size / 2) if wall else size / 2) * self.factor
                if "point_radius_pt" in s:
                    radius = s["point_radius_pt"] * self.factor
                path, filled = utils.getPointPainterPath(style["marker"], radius, 0.0)
                rgb = self.rgb("#BFC6CD" if wall else ink, wall or "point")
                pen = (
                    None
                    if filled
                    else threed.LineProp(
                        *rgb, refl=0, width=s.get("axis_width_pt", 0.6) * self.factor
                    )
                )
                if "point_radius_pt" in s:
                    pen = threed.LineProp(
                        *rgb, refl=0, width=style["marker_line_width_pt"] * self.factor
                    )
                fill = (
                    threed.SurfaceProp(*rgb, refl=0, trans=1 - style.get("marker_opacity", 1))
                    if filled
                    else None
                )
                obj = threed.Points(
                    *(threed.ValVector(np.array([v])) for v in point), path, pen, fill
                )
                obj.scalepersp = obj.scaleline = False
                self.root.addObject(obj)


def vector_ramp(painter, rect, image):
    """Native PDF shading from the same ordered print-scale colors as the SVG."""
    from PyQt6.QtGui import QLinearGradient

    gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    for i in range(image.height()):
        gradient.setColorAt((i + 0.5) / image.height(), image.pixelColor(0, i))
    painter.fillRect(rect, gradient)


def verify_pdf(path):
    from pypdf import PdfReader

    (page,) = PdfReader(path, strict=True).pages
    if list(page.images) or any(
        op == b"INLINE IMAGE" for args, op in page.get_contents().operations
    ):
        raise ValueError("Spatial PDF contains an unexpected image.")
