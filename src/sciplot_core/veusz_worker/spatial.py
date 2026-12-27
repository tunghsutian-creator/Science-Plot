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
    document.thefactory.register(SpatialPlotter)
    try:
        yield
    finally:
        del document.thefactory.regwidgets[SpatialPlotter.typename]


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
        pens.series(points, values)
        for dim, wall, side in ((2, "xy", 0), (1, "xz", 1), (0, "yz", 0)):
            if walls.get(wall):
                shadow = points.copy()
                shadow[:, dim] = (
                    side if axes[dim].settings.min < axes[dim].settings.max else 1 - side
                )
                pens.series(shadow, values, wall)
                if walls.get("drop_lines"):
                    pens.lines(points, shadow, "#B6BDC5", 0.32, "drop-" + wall, True)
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

    def lines(self, a, b, ink, width, part, dash=False):
        prop = threed.LineProp(*self.rgb(ink, part), width=width * self.factor, refl=0)
        if dash:
            prop.setDashPattern(threed.ValVector(np.array([3.0, 3.0])))
        self.root.addObject(
            threed.LineSegments(threed.ValVector(np.ravel(a)), threed.ValVector(np.ravel(b)), prop)
        )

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
                    0.5 if wall else width,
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
                path, filled = utils.getPointPainterPath(style["marker"], radius, 0.0)
                rgb = self.rgb("#BFC6CD" if wall else ink, wall or "point")
                pen = None if filled else threed.LineProp(*rgb, refl=0, width=0.6 * self.factor)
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
