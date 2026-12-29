"""Native physical marker outlines and frame-selected measured glyphs."""

from sciplot_core.rendering_contract.registry import unified
from importlib import import_module
import sys
from typing import Any

from sciplot_core.plot_grammar.marker_selection import MarkerSelection, marker_occurrence


def native_radius(style, binding):
    """Scale each Veusz unit path to the same maximum span before adding its pen."""
    radius = style["marker_size_pt"]
    if not unified(binding):
        return radius
    # Half of max(width, height) for the unscaled Veusz polygon paths.
    unit = {
        "diamond": 1.414,
        "triangle": 1.0392,
        "triangledown": 1.0392,
        "star": 1.1412,
        "cross": 1.1028,
    }.get(style["marker"], 1.0)
    return radius / unit


def physical_marker_radius_mm(
    mark: dict[str, Any], *, equalarea: bool = True, binding=None
) -> float:
    """Read the same Veusz marker outline, equal-area scale and miter as paint."""
    from math import hypot
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QPainterPath, QPainterPathStroker
    from sciplot_core.studio_core.runtime import ensure_veusz_runtime_path
    from sciplot_core.plot_layout.decorations import PT_MM

    style = mark["style"]
    name, size, width = (style[key] for key in ("marker", "marker_size_pt", "marker_line_width_pt"))
    if unified(binding):
        size = native_radius(style, binding)
        equalarea = False
    # A fine path polygonization makes outward rounding of curved outlines
    # smaller than the physical reconciliation tolerance, without weighting a
    # circular outline like a square bounding box.
    magnify = 100.0
    if "veusz" not in sys.modules:
        ensure_veusz_runtime_path()
    points = import_module("veusz.utils.points")
    path, _ = points.getPointPainterPath(name, size * magnify, width * magnify)
    if equalarea and name in points.area_scales:
        path = points.scalePath(path, points.area_scales[name])
    if not isinstance(path, QPainterPath):
        raise TypeError("The native marker did not produce a Qt painter path.")
    stroke = QPainterPathStroker()
    stroke.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
    stroke.setCapStyle(Qt.PenCapStyle.SquareCap)
    stroke.setMiterLimit(4.0)
    stroke.setWidth(max(width * magnify, 0.1))
    outline = stroke.createStroke(path)
    radius = 0.0
    for shape in (path, outline):
        for polygon in shape.toSubpathPolygons():
            for index in range(len(polygon)):
                point = polygon.at(index)
                radius = max(radius, hypot(point.x(), point.y()))
    return radius / magnify * PT_MM + 0.0001


def physical_marker_occurrence(ir: dict[str, Any], view: dict[str, Any]) -> MarkerSelection:
    from functools import partial

    return marker_occurrence(
        ir, view, footprint=partial(physical_marker_radius_mm, binding=ir.get("rendering_contract"))
    )
