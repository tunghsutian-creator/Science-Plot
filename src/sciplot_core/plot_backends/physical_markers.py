"""Native physical marker outlines and frame-selected measured glyphs."""
from typing import Any


def physical_marker_radius_mm(mark: dict[str, Any]) -> float:
    """Read the same Veusz marker outline, equal-area scale and miter as paint."""
    from math import hypot
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QPainterPathStroker
    from veusz.utils.points import area_scales, getPointPainterPath, scalePath
    from sciplot_core.plot_layout.decorations import PT_MM

    style = mark["style"]
    name, size, width = (style[key] for key in ("marker", "marker_size_pt", "marker_line_width_pt"))
    # A fine path polygonization makes outward rounding of curved outlines
    # smaller than the physical reconciliation tolerance, without weighting a
    # circular outline like a square bounding box.
    magnify = 100.
    path, _ = getPointPainterPath(name, size * magnify, width * magnify)
    if name in area_scales:
        path = scalePath(path, area_scales[name])
    stroke = QPainterPathStroker()
    stroke.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
    stroke.setCapStyle(Qt.PenCapStyle.SquareCap)
    stroke.setMiterLimit(4.0)
    stroke.setWidth(max(width * magnify, 0.1))
    outline = stroke.createStroke(path)
    return (max((hypot(point.x(), point.y()) for shape in (path, outline)
                 for part in shape.toSubpathPolygons() for point in part), default=0.)
            / magnify * PT_MM + .0001)


def physical_marker_occurrence(ir: dict[str, Any], view: dict[str, Any]):
    from sciplot_core.plot_grammar.marker_selection import marker_occurrence

    return marker_occurrence(ir, view, footprint=physical_marker_radius_mm)
