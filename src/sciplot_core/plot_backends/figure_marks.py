"""Generic resolved mark lowering; scientific names never select native behavior."""

from statistics import fmean
from typing import Any

from sciplot_core.plot_backends.native_primitives import dataset_name, display_dataset_name, native_name, number_unit, _text
from sciplot_core.style_values import marker_transparency, normalize_line_style
from sciplot_core.plot_grammar.mark_geometry import data_coordinates, error_caps, fraction as fraction, mark_data_geometry, polygon_borders


def graph_path(view_id: str) -> str:
    return f"/page1/{native_name('view', view_id)}"


def scale_name(scale_id: str) -> str:
    return native_name("scale", scale_id)


def mark_path(view_id: str, layer_id: str, mark_id: str) -> str:
    return f"{graph_path(view_id)}/{native_name('mark', layer_id + '/' + mark_id)}"


def coordinates(ir: dict[str, Any], layer: dict[str, Any]) -> dict[str, list[Any]]:
    return data_coordinates(ir["datasets"], layer)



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

def mark_geometry(ir: dict[str, Any], view: dict[str, Any], layer: dict[str, Any], mark: dict[str, Any]) -> list[dict[str, Any]]:
    """Explicit mark geometry retains original source ordering and missing breaks."""
    kind = mark["type"]
    if kind == "point" and mark["style"].get("marker_density") == "physical":
        return [{role + "Data": display_dataset_name(mark["id"], role) for role in ("x", "y")}]
    if kind == "line" and ("interpolation" in mark or mark["id"] in ir.get("display_curves", {})):
        return [{"xData": display_dataset_name(mark["id"], "x"), "yData": display_dataset_name(mark["id"], "y")}]
    if kind in {"line", "point"}:
        return [{"xData": dataset_name(layer["dataset_id"], layer["mappings"]["x"]),
                 "yData": dataset_name(layer["dataset_id"], layer["mappings"]["y"])}]
    data = coordinates(ir, layer)
    scales = {scale["id"]: scale for scale in ir["scales"]}
    x_scale, y_scale = scales[layer["x_scale"]], scales[layer["y_scale"]]
    if kind == "boxplot":
        from sciplot_core.plot_grammar.boxplots import box_summary

        values = [y for x, y in zip(data["x"], data["y"], strict=True) if x is not None and y is not None]
        box = box_summary(values)
        low, high = x_scale["domain"]
        # A single native artist uses half the plot width as its reference slot.
        return [{"calculate": False, "direction": "vertical", "posn": [mark["position"]],
                 "fillfraction": 2 * mark["width_data"] / (high - low), "median": [box.median],
                 "mean": [fmean(values)], "boxmin": [box.q1], "boxmax": [box.q3],
                 "whiskermin": [box.whisker_low], "whiskermax": [box.whisker_high]}]
    result: list[dict[str, Any]] = []
    for item in mark_data_geometry(data, mark):
        if kind in {"bar", "band"}:
            if kind == "bar" and mark["style"].get("baseline_border_visible") is False and mark["style"]["border_width_pt"] > 0:
                # Separate three-sided outlines preserve the absence of a baseline
                # stroke. Put them before the fill for native reverse paint order.
                for (x1, y1), (x2, y2) in polygon_borders(item.points, mark):
                    result.append({"xPos": [x1], "yPos": [y1], "xPos2": [x2], "yPos2": [y2]})
            result.append({"xPos": [x for x, _ in item.points], "yPos": [y for _, y in item.points]})
        elif kind == "errorbar":
            (x, low), (_, high) = item.points
            result.append({"xPos": [x], "yPos": [low], "xPos2": [x], "yPos2": [high]})
            panel = next(p for p in ir["layout"]["panels"] if p["view_id"] == view["id"])
            fx = fraction(x, x_scale)
            endpoints = ((fx, fraction(low, y_scale)), (fx, fraction(high, y_scale)))
            for (x1, y1), (x2, y2) in error_caps(endpoints, mark["style"]["cap_width_pt"], panel["plot_mm"][2]):
                result.append({"positioning": "relative", "xPos": [x1], "yPos": [y1], "xPos2": [x2], "yPos2": [y2]})
        elif kind == "rule":
            x, y = item.points[0]
            if mark["orientation"] == "vertical":
                result.append({"xPos": [x], "yPos": [y_scale["domain"][0]],
                               "xPos2": [x], "yPos2": [y_scale["domain"][1]]})
            else:
                result.append({"xPos": [x_scale["domain"][0]], "yPos": [y],
                               "xPos2": [x_scale["domain"][1]], "yPos2": [y]})
        elif kind == "text":
            x, y = item.points[0]
            result.append({"xPos": [x], "yPos": [y]})
    return result


def line_settings(style: dict[str, Any], prefix: str = "Line") -> dict[str, Any]:
    result = {f"{prefix}/color": style["line_color"],
              f"{prefix}/width": number_unit(style["line_width_pt"], "pt"), f"{prefix}/hide": False}
    if "line_style" in style:
        result[f"{prefix}/style"] = normalize_line_style(style["line_style"])
    if "line_opacity" in style:
        result[f"{prefix}/transparency"] = round((1 - style["line_opacity"]) * 100)
    # Joins apply to XY polylines. A free Line/legend segment has no vertices
    # to join and its native settings do not expose joinStyle.
    if prefix == "PlotLine" and "line_join" in style:
        result[f"{prefix}/joinStyle"] = style["line_join"]
    return result


def text_settings(text: str, style: dict[str, Any]) -> dict[str, Any]:
    return {"label": _text(text), "Text/font": style["font_family"],
            "Text/size": number_unit(style["font_size_pt"], "pt"), "Text/color": style["color"],
            "Text/hide": False, **({"Text/bold": style["font_weight"] == "bold"} if "font_weight" in style else {}), "alignHorz": style["align_h"].replace("center", "centre"),
            "alignVert": style["align_v"].replace("center", "centre"), "margin": "0pt",
            "Border/hide": True, "Background/hide": True, "clip": False}


def mark_nodes(ir: dict[str, Any], view: dict[str, Any], layer: dict[str, Any], mark: dict[str, Any]) -> list[dict[str, Any]]:
    kind, style = mark["type"], mark["style"]
    base: dict[str, Any] = {"hide": not layer.get("visible", True), "xAxis": scale_name(layer["x_scale"]),
                            "yAxis": scale_name(layer["y_scale"])}
    if kind == "scalar_grid":
        from sciplot_core.plot_backends.scalar_grid import scalar_nodes

        return scalar_nodes(ir, view, mark, mark_path(view["id"], layer["id"], mark["id"]),
                            x_axis=base["xAxis"], y_axis=base["yAxis"])
    native_type = {"line": "xy", "point": "xy", "bar": "polygon", "band": "polygon",
                   "rule": "line", "errorbar": "line", "text": "label", "boxplot": "boxplot"}[kind]
    if kind in {"line", "point"}:
        base.update({"key": "", "PlotLine/hide": kind != "line", "marker": "none",
                     "MarkerLine/hide": True, "MarkerFill/hide": True, "ErrorBarLine/hide": True,
                     "FillAbove/hide": True, "FillBelow/hide": True})
        if kind == "line":
            base.update(line_settings(style, "PlotLine"))
        else:
            base.update({"marker": style["marker"], "markerSize": number_unit(style["marker_size_pt"], "pt"),
                         "MarkerLine/hide": False, "MarkerFill/hide": False,
                         "MarkerLine/color": style["marker_color"], "MarkerFill/color": style.get("marker_fill_color", style["marker_color"]),
                         "MarkerLine/width": number_unit(style["marker_line_width_pt"], "pt")})
            if style.get("marker_density") == "physical":
                base.update({"MarkerFill/newMarkerSizes": True, "thinfactor": 1})
            if "marker_opacity" in style:
                transparency = marker_transparency(style["marker_opacity"])
                base.update({"MarkerFill/transparency": transparency, "MarkerLine/transparency": transparency,
                    "thinfactor": 1 if style.get("marker_density") == "physical" else style["marker_thin_factor"]})
    elif kind == "boxplot":
        base.update({"Fill/color": style["fill_color"], "Fill/transparency": round((1 - style["fill_opacity"]) * 100),
                     "Fill/hide": False, "Border/color": style["border_color"],
                     "Border/width": number_unit(style["border_width_pt"], "pt"),
                     "Border/hide": style["border_width_pt"] == 0,
                     "Whisker/color": style["line_color"], "Whisker/width": number_unit(style["line_width_pt"], "pt"),
                     "Whisker/hide": False, "meanmarker": "none", "outliersmarker": "none",
                     "MarkersLine/hide": True, "MarkersFill/hide": True})
    else:
        base["positioning"] = "axes"
        if kind in {"bar", "band"}:
            base.update({"Fill/color": style["fill_color"], "Fill/transparency": round((1 - style["fill_opacity"]) * 100),
                         "Fill/hide": False, "Line/color": style["border_color"],
                         "Line/width": number_unit(style["border_width_pt"], "pt"),
                         "Line/hide": style["border_width_pt"] == 0})
        elif kind in {"rule", "errorbar"}:
            base.update({"mode": "point-to-point", "clip": True, "arrowleft": "none", "arrowright": "none",
                         **line_settings(style)})
        else:
            base.update(text_settings(mark["text"], style))
    path = mark_path(view["id"], layer["id"], mark["id"])
    nodes = []
    for index, geometry in enumerate(mark_geometry(ir, view, layer, mark)):
        settings, node_type = {**base, **geometry}, native_type
        if kind == "bar" and style.get("baseline_border_visible") is False:
            if "xPos2" in geometry:
                node_type = "line"
                settings = {"hide": False, "positioning": "axes", "xAxis": base["xAxis"], "yAxis": base["yAxis"],
                    "mode": "point-to-point", "clip": True, "arrowleft": "none", "arrowright": "none", "Fill/hide": True,
                    **line_settings({"line_color": style["border_color"], "line_width_pt": style["border_width_pt"]}), **geometry}
            else:
                settings["Line/hide"] = True
        settings["hide"] = not layer.get("visible", True) or (kind == "point" and style.get("marker_opacity") == 0)
        nodes.append({"type": node_type, "path": path if index == 0 else f"{path}_{index}",
                      "settings": settings, "semantic_id": mark["id"], "view_id": view["id"],
                      "role": "annotation" if kind == "text" else "mark"})
    return nodes
