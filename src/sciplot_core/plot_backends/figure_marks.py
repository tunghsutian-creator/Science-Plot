"""Generic resolved mark lowering; scientific names never select native behavior."""

from sciplot_core.rendering_contract.registry import unified
from math import cos, pi, sin
from typing import Any
from sciplot_core.rendering_contract.registry import render_value

from sciplot_core.plot_backends.native_primitives import (
    dataset_name,
    display_dataset_name,
    native_name,
    number_unit,
    _text,
)
from sciplot_core.style_values import marker_transparency, normalize_line_style
from sciplot_core.plot_grammar.mark_geometry import (
    coordinates as coordinates,
    error_caps,
    fraction as fraction,
    mark_data_geometry,
    polygon_borders,
)


def marker_settings(style, binding=None):
    """Use the same physical geometry for measured points and both kinds of key."""
    from .physical_markers import native_radius

    transparency = marker_transparency(style.get("marker_opacity", 1))
    return {
        "marker": style["marker"],
        "MarkerFill/newMarkerSizes": not unified(binding),
        "markerSize": number_unit(native_radius(style, binding), "pt"),
        "MarkerLine/hide": False,
        "MarkerFill/hide": False,
        "MarkerLine/color": style["marker_color"],
        "MarkerFill/color": style.get("marker_fill_color", style["marker_color"]),
        "MarkerLine/width": number_unit(style["marker_line_width_pt"], "pt"),
        "MarkerFill/transparency": transparency,
        "MarkerLine/transparency": transparency,
    }


def graph_path(view_id: str) -> str:
    return f"/page1/{native_name('view', view_id)}"


def scale_name(scale_id: str) -> str:
    return native_name("scale", scale_id)


def mark_path(view_id: str, layer_id: str, mark_id: str) -> str:
    return f"{graph_path(view_id)}/{native_name('mark', layer_id + '/' + mark_id)}"


def _inset_bar(points, mark, scales, frame):
    """Inset the stroke centre in physical space. The stack seam stays put."""
    half = mark["style"]["border_width_pt"] * 25.4 / 144

    def inset(a, b, scale, mm, both=True):
        distance = mm * abs(fraction(a, scale) - fraction(b, scale))
        t = min(0.5 if both else 1, half / distance) if distance else 0

        def along(u, v):
            return u * (v / u) ** t if scale["transform"] == "log" else u + (v - u) * t

        return along(a, b), along(b, a) if both else b

    (left, base), _, (right, tip), _ = points
    left, right = inset(left, right, scales[0], frame[2])
    tip, base = inset(
        tip, base, scales[1], frame[3], mark["style"].get("baseline_border_visible", True)
    )
    return ((left, base), (right, base), (right, tip), (left, tip))


def _bar_path(points, mark, scales, frame, radius, layer):
    """Keep shared faces square. Only the segment above a seam draws that edge."""
    (_, base), _, (_, tip), _ = points
    if scales[1]["transform"] == "log" and base <= 0:
        base = scales[1]["domain"][0]
        points = tuple((x, base if i < 2 else y) for i, (x, y) in enumerate(points))
    (a, b), _, (u, v), _ = _inset_bar(points, mark, scales, frame)
    if "stack_inner" in layer and base:
        b = base
    if layer.get("stack_inner"):
        return ((a, b), (u, b), (u, tip), (a, tip))
    sx, sy = scales
    w = frame[2] * abs(fraction(a, sx) - fraction(u, sx))
    h = frame[3] * abs(fraction(b, sy) - fraction(v, sy))
    # The visible outer radius includes half of the pen.
    r = min(w / 2, h, radius - mark["style"]["border_width_pt"] * 25.4 / 144)
    if r <= 0:
        return ((a, b), (u, b), (u, v), (a, v))

    def along(lo, hi, f, scale):
        return lo * (hi / lo) ** f if scale["transform"] == "log" else lo + (hi - lo) * f

    arc = [(1 - cos(i * pi / 10), 1 - sin(i * pi / 10)) for i in range(6)]
    return (
        (a, b),
        (u, b),
        *((along(u, a, dx * r / w, sx), along(v, b, dy * r / h, sy)) for dx, dy in arc),
        *((along(a, u, dx * r / w, sx), along(v, b, dy * r / h, sy)) for dx, dy in reversed(arc)),
    )


def mark_geometry(
    ir: dict[str, Any], view: dict[str, Any], layer: dict[str, Any], mark: dict[str, Any]
) -> list[dict[str, Any]]:
    """Explicit mark geometry retains original source ordering and missing breaks."""
    kind = mark["type"]
    if kind == "point" and layer["mappings"].keys() & {"color", "size"}:
        from sciplot_core.plot_grammar.continuous import color, diameter

        data = coordinates(ir, layer)
        points = []
        for i, (x, y) in enumerate(zip(data["x"], data["y"], strict=True)):
            if None in (x, y):
                continue
            settings = dict(xData=[x], yData=[y])
            if "color" in data:
                rgb = color(view["continuous"], data["color"][i])
                settings.update({"MarkerFill/color": rgb, "MarkerLine/color": rgb})
            if "size" in data:
                radius = diameter(view["bubble"], data["size"][i]) / 2
                settings.update(
                    markerSize=number_unit(radius, "pt"),
                    marker="circle",
                    **{"MarkerLine/hide": True},
                )
            points.append(settings)
        return points
    if kind == "line" and ("interpolation" in mark or "area_fill" in mark):
        dim = "x_scale" if mark.get("horizontal") else "y_scale"
        scale = next(s for s in ir["scales"] if s["id"] == layer[dim])
        if scale["transform"] == "log" and mark.get("area_fill", {}).get("baseline") == 0:
            raise ValueError("Use area_fill baseline axis_min with a log axis.")
        display = ir.get("display_curves", {}).get(mark["id"], {}).get("curve")
        shapes = mark_data_geometry(
            coordinates(ir, layer), mark, display=display, axis_min=scale["domain"][0]
        )
        result = []
        for part in shapes:
            xs, ys = map(list, zip(*part.points, strict=True))
            if part.kind == "polygon":
                result.append(
                    {
                        "positioning": "axes",
                        "xPos": xs,
                        "yPos": ys,
                        "Fill/color": mark["style"]["line_color"],
                        "Fill/transparency": round(100 * (1 - mark["area_fill"]["opacity"])),
                        "Line/hide": True,
                        "Fill/hide": False,
                    }
                )
            else:
                result.append(dict(xData=xs, yData=ys))
        return result
    if layer["binding_id"] in view.get("closed_lines", ()):
        cols = ir["datasets"][layer["dataset_id"]]["columns"]
        xs, ys = (cols[layer["mappings"][k]]["values"] for k in "xy")
        close = (xs[0], ys[0]) != (xs[-1], ys[-1])
        return [dict(xData=xs + xs[: int(close)], yData=ys + ys[: int(close)])]
    if kind == "stick":
        return [
            dict(xPos=[a[0]], yPos=[a[1]], xPos2=[b[0]], yPos2=[b[1]])
            for part in mark_data_geometry(coordinates(ir, layer), mark)
            for a, b in [part.points]
        ]
    if kind in ("polygon", "segment") or (
        kind == "line"
        and (
            "parts" in mark
            or layer["mappings"].keys() & {"group_id", "order", "cycle_id", "branch_id"}
        )
    ):
        return vertex_settings(ir, view, layer, mark)
    if kind == "point" and mark["style"].get("marker_density") == "physical":
        return [{role + "Data": display_dataset_name(mark["id"], role) for role in ("x", "y")}]
    if kind == "line" and "model_span" in layer:
        data = coordinates(ir, layer)
        start, stop = layer["model_span"]
        parts = [
            (start, stop, "solid"),
            (0, start + 1, "dashed"),
            (stop - 1, len(data["x"]), "dashed"),
        ]
        return [
            {
                "xData": data["x"][i:j],
                "yData": data["y"][i:j],
                "PlotLine/style": normalize_line_style(style),
            }
            for i, j, style in parts
            if j - i >= 2
        ]
    if kind == "line" and mark["id"] in ir.get("display_curves", {}):
        return [
            {
                "xData": display_dataset_name(mark["id"], "x"),
                "yData": display_dataset_name(mark["id"], "y"),
            }
        ]
    if kind == "point" and layer.get("specimens") and unified(ir.get("rendering_contract")):
        from sciplot_core.plot_grammar.boxplots import specimen_summary

        if "bar" in specimen_summary(view, layer):
            # The native white under-stroke uses the same audited observation positions.
            data = coordinates(ir, layer)
            dots = dict(xData=data["x"], yData=data["y"])
            return [
                dots,
                {
                    **dots,
                    "MarkerFill/hide": True,
                    "MarkerLine/color": "#ffffff",
                    "MarkerLine/width": number_unit(
                        mark["style"]["marker_line_width_pt"] + 0.5, "pt"
                    ),
                },
            ]
    if kind in {"line", "point"} and ("category_offset" in layer or "point_dodge" in layer):
        data = coordinates(ir, layer)
        return [dict(xData=data["x"], yData=data["y"])]
    if kind == "point" and (
        layer.get("specimens") or any(m["type"] == "boxplot" for m in layer["marks"])
    ):
        category, value = ("y", "x") if layer["mappings"]["y"] == "x" else ("x", "y")
        return [
            {
                category + "Data": coordinates(ir, layer)[category],
                value + "Data": dataset_name(layer["dataset_id"], layer["mappings"][value]),
            }
        ]
    if kind in {"line", "point"}:
        return [
            {
                "xData": dataset_name(layer["dataset_id"], layer["mappings"]["x"]),
                "yData": dataset_name(layer["dataset_id"], layer["mappings"]["y"]),
            }
        ]
    data = coordinates(ir, layer)
    scales = {scale["id"]: scale for scale in ir["scales"]}
    x_scale, y_scale = scales[layer["x_scale"]], scales[layer["y_scale"]]
    if kind == "boxplot":
        from sciplot_core.plot_grammar.boxplots import box_summary

        box = box_summary(mark)
        low, high = x_scale["domain"]
        # A single native artist uses half the plot width as its reference slot.
        body = {
            "calculate": False,
            "direction": "vertical",
            "posn": [mark["position"] + mark.get("category_offset", 0)],
            "fillfraction": 2 * mark["width_data"] / (high - low),
            "median": [box.median],
            # Veusz counts boxes by this array. The mean marker is hidden.
            "mean": [box.mean if box.mean is not None else box.median],
            "boxmin": [box.q1],
            "boxmax": [box.q3],
            "whiskermin": [box.whisker_low],
            "whiskermax": [box.whisker_high],
            "Whisker/hide": True,
        }
        # Native whiskers cross the whole box. Draw the five sealed strokes separately.
        return [
            body,
            *(
                dict(xPos=[x], yPos=[y], xPos2=[u], yPos2=[v])
                for item in mark_data_geometry(data, mark)[-5:]
                for (x, y), (u, v) in [item.points]
            ),
        ]
    result: list[dict[str, Any]] = []
    binding = ir.get("rendering_contract")
    bar = next((m for m in layer["marks"] if m["type"] == "bar"), None)
    if bar:
        frame = next(p["plot_mm"] for p in ir["layout"]["panels"] if p["view_id"] == view["id"])
        from .bar_ink import contrasting_ink, clipped_strokes, thin_face

        if kind == "errorbar" and mark.get("auto_contrast") and contrasting_ink(ir, bar, mark):
            if bar.get("horizontal"):
                original = dict(
                    x=data["y"], y=data["x"], y_low=data["x_low"], y_high=data["x_high"]
                )
                rows = clipped_strokes(
                    original, bar, mark, y_scale, x_scale, (*frame[:2], frame[3], frame[2])
                )
                return [
                    {
                        (
                            "x" + k[1:]
                            if k.startswith("yPos")
                            else "y" + k[1:]
                            if k.startswith("xPos")
                            else k
                        ): v
                        for k, v in row.items()
                    }
                    for row in rows
                ]
            return clipped_strokes(data, bar, mark, x_scale, y_scale, frame)
    for row, item in enumerate(mark_data_geometry(data, mark)):
        if kind in {"bar", "band", "polygon"}:
            points = item.points
            face = {}
            if kind == "bar":
                from sciplot_core.plot_grammar.stacked_bars import segment_at

                horizontal = mark.get("horizontal")
                sx, sy, box = x_scale, y_scale, frame
                if horizontal:
                    points = tuple((y, x) for x, y in points)
                    sx, sy, box = y_scale, x_scale, (*frame[:2], frame[3], frame[2])
                segment = segment_at(mark, data["y" if horizontal else "x"][row])
                owner = layer
                effective, face = thin_face(points, mark, sx, sy, box)
                if segment:
                    owner = dict(layer, stack_inner=segment["inner"])
                    base = bool(segment["base"]) or effective["style"]["baseline_border_visible"]
                    effective = dict(
                        effective, style=dict(effective["style"], baseline_border_visible=base)
                    )
                    face.setdefault("Line/hide", segment["inner"] or not base)
                points = _bar_path(
                    points,
                    effective,
                    (sx, sy),
                    box,
                    render_value("bar.radius_mm", binding),
                    owner,
                )
                if horizontal:
                    points = tuple((y, x) for x, y in points)
                if effective["style"]["border_width_pt"] > 0:
                    base = effective["style"]["baseline_border_visible"]
                    if owner.get("stack_inner"):
                        # The following segment owns the one shared horizontal seam.
                        contours = [(points[0], points[3]), (points[1], points[2])]
                        if base:
                            contours.append((points[0], points[1]))
                    elif not base:
                        contours = polygon_borders(points, effective)
                    else:
                        contours = []
                    for contour in contours:
                        result.append(
                            dict(xData=[p[0] for p in contour], yData=[p[1] for p in contour])
                        )
            result.append({"xPos": [x for x, _ in points], "yPos": [y for _, y in points], **face})
        elif kind == "errorbar":
            (x, y), (u, v) = item.points
            result.append({"xPos": [x], "yPos": [y], "xPos2": [u], "yPos2": [v]})
            panel = next(p for p in ir["layout"]["panels"] if p["view_id"] == view["id"])
            vertical = item.error_axis == "x"
            endpoints = [(fraction(a, x_scale), fraction(b, y_scale)) for a, b in item.points]
            if vertical:
                endpoints = [(b, a) for a, b in endpoints]
            for start, end in error_caps(
                endpoints, mark["style"]["cap_width_pt"], panel["plot_mm"][3 if vertical else 2]
            ):
                x1, y1 = reversed(start) if vertical else start
                x2, y2 = reversed(end) if vertical else end
                result.append(
                    {
                        "positioning": "relative",
                        "xPos": [x1],
                        "yPos": [y1],
                        "xPos2": [x2],
                        "yPos2": [y2],
                    }
                )
        elif kind == "rule":
            x, y = item.points[0]
            if mark["orientation"] == "vertical":
                result.append(
                    {
                        "xPos": [x],
                        "yPos": [y_scale["domain"][0]],
                        "xPos2": [x],
                        "yPos2": [y_scale["domain"][1]],
                    }
                )
            else:
                result.append(
                    {
                        "xPos": [x_scale["domain"][0]],
                        "yPos": [y],
                        "xPos2": [x_scale["domain"][1]],
                        "yPos2": [y],
                    }
                )
        elif kind == "text":
            x, y = item.points[0]
            result.append({"xPos": [x], "yPos": [y]})
    return result


def line_settings(style: dict[str, Any], prefix: str = "Line") -> dict[str, Any]:
    result = {
        f"{prefix}/color": style["line_color"],
        f"{prefix}/width": number_unit(style["line_width_pt"], "pt"),
        f"{prefix}/hide": False,
    }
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
    return {
        "label": _text(text),
        "Text/font": style["font_family"],
        "Text/size": number_unit(style["font_size_pt"], "pt"),
        "Text/color": style["color"],
        "Text/hide": False,
        **({"Text/bold": style["font_weight"] == "bold"} if "font_weight" in style else {}),
        "alignHorz": style["align_h"].replace("center", "centre"),
        "alignVert": style["align_v"].replace("center", "centre"),
        "margin": "0pt",
        "Border/hide": True,
        "Background/hide": True,
        "clip": False,
    }


def _median_color(ir, view, layer, mark):
    """Separate a median from touching quartile strokes without changing the scale."""
    from sciplot_core.plot_layout.decorations import PT_MM

    style = mark["style"]
    color = style["line_color"]
    if not (
        layer.get("box_point_layout")
        and unified(ir.get("rendering_contract"))
        and color == style["border_color"]
        and "line_color" not in mark.get("color_overrides", {})
        and any(m["type"] == "point" for m in layer["marks"])
    ):
        return color
    sy = next(s for s in ir["scales"] if s["id"] == layer["y_scale"])
    height = next(p["plot_mm"][3] for p in ir["layout"]["panels"] if p["view_id"] == view["id"])
    box = mark["summary"]
    median = fraction(box["median"], sy)
    gap = min(abs(fraction(box[q], sy) - median) for q in ("q1", "q3")) * height
    if gap <= (style["border_width_pt"] + style["line_width_pt"]) * PT_MM / 2 + 0.1:
        return render_value("foreground.color", ir["rendering_contract"])
    return color


def mark_nodes(
    ir: dict[str, Any], view: dict[str, Any], layer: dict[str, Any], mark: dict[str, Any]
) -> list[dict[str, Any]]:
    kind, style = mark["type"], mark["style"]
    base: dict[str, Any] = {
        "hide": not layer.get("visible", True),
        "xAxis": scale_name(layer["x_scale"]),
        "yAxis": scale_name(layer["y_scale"]),
    }
    if kind == "scalar_grid":
        from sciplot_core.plot_backends.scalar_grid import scalar_nodes

        return scalar_nodes(
            ir,
            view,
            mark,
            mark_path(view["id"], layer["id"], mark["id"]),
            x_axis=base["xAxis"],
            y_axis=base["yAxis"],
        )
    native_type = {
        "line": "xy",
        "point": "xy",
        "bar": "polygon",
        "band": "polygon",
        "rule": "line",
        "segment": "line",
        "stick": "line",
        "polygon": "polygon",
        "errorbar": "line",
        "text": "label",
        "boxplot": "boxplot",
    }[kind]
    if kind in {"line", "point"}:
        base.update(
            {
                "key": "",
                "PlotLine/hide": kind != "line",
                "marker": "none",
                "MarkerLine/hide": True,
                "MarkerFill/hide": True,
                "ErrorBarLine/hide": True,
                "FillAbove/hide": True,
                "FillBelow/hide": True,
            }
        )
        if kind == "line":
            base.update(line_settings(style, "PlotLine"))
        else:
            base.update(marker_settings(style, ir.get("rendering_contract")))
            base["thinfactor"] = (
                1
                if style.get("marker_density") == "physical"
                else style.get("marker_thin_factor", 1)
            )
    elif kind == "boxplot":
        base.update(
            {
                "Fill/color": style["fill_color"],
                "Fill/transparency": round((1 - style["fill_opacity"]) * 100),
                "Fill/hide": False,
                "Border/color": style["border_color"],
                "Border/width": number_unit(style["border_width_pt"], "pt"),
                "Border/hide": style["border_width_pt"] == 0,
                "Whisker/color": style["line_color"],
                "Whisker/width": number_unit(style["line_width_pt"], "pt"),
                "Whisker/hide": False,
                "meanmarker": "none",
                "outliersmarker": "none",
                "MarkersLine/hide": True,
                "MarkersFill/hide": True,
            }
        )
    else:
        base["positioning"] = "axes"
        if kind in {"bar", "band", "polygon"}:
            base.update(
                {
                    "Fill/color": style["fill_color"],
                    "Fill/transparency": round((1 - style["fill_opacity"]) * 100),
                    "Fill/hide": False,
                    "Line/color": style["border_color"],
                    "Line/width": number_unit(style["border_width_pt"], "pt"),
                    "Line/hide": style["border_width_pt"] == 0,
                }
            )
        elif kind in {"rule", "errorbar", "segment", "stick"}:
            base.update(
                {
                    "mode": "point-to-point",
                    "clip": True,
                    "arrowleft": "none",
                    "arrowright": "none",
                    **line_settings(style),
                }
            )
        else:
            base.update(text_settings(mark["text"], style))
    path = mark_path(view["id"], layer["id"], mark["id"])
    nodes = []
    for index, geometry in enumerate(mark_geometry(ir, view, layer, mark)):
        settings, node_type = {**base, **geometry}, native_type
        if kind == "line" and "xPos" in geometry:
            node_type = "polygon"
            settings = {"xAxis": base["xAxis"], "yAxis": base["yAxis"], **geometry}
        if kind == "text" and "labels" in mark:
            settings.update(text_settings(mark["labels"][index], style))
        if kind in ("segment", "errorbar") and "Fill/color" in geometry:
            node_type = "polygon"
            settings = {
                "xAxis": base["xAxis"],
                "yAxis": base["yAxis"],
                "Fill/hide": False,
                "Line/hide": True,
                "Fill/transparency": 0,
                **geometry,
            }
        if kind == "boxplot" and index:
            node_type = "line"
            settings = {
                "positioning": "axes",
                "mode": "point-to-point",
                "clip": True,
                "xAxis": base["xAxis"],
                "yAxis": base["yAxis"],
                **line_settings(style),
                **geometry,
            }
            if index == 3:  # median, after the two stems
                settings["Line/color"] = _median_color(ir, view, layer, mark)
                settings["Line/width"] = number_unit(
                    render_value("box.median_width_pt", ir.get("rendering_contract")), "pt"
                )
        if (
            kind == "polygon"
            and "ring_id" in layer["mappings"]
            or kind == "bar"
            and (
                "stack_rows" in mark
                or layer.get("stack_inner")
                or style.get("baseline_border_visible") is False
            )
        ):
            if "xData" in geometry:
                node_type = "xy"
                settings = {
                    "xAxis": base["xAxis"],
                    "yAxis": base["yAxis"],
                    "marker": "none",
                    "key": "",
                    "PlotLine/hide": False,
                    "PlotLine/width": base["Line/width"],
                    "PlotLine/color": base["Line/color"],
                    "MarkerLine/hide": True,
                    "MarkerFill/hide": True,
                    "ErrorBarLine/hide": True,
                    "FillAbove/hide": True,
                    "FillBelow/hide": True,
                    **geometry,
                }
            elif "stack_rows" not in mark:
                settings["Line/hide"] = True
        settings["hide"] = not layer.get("visible", True) or (
            kind == "point" and style.get("marker_opacity") == 0
        )
        nodes.append(
            {
                "type": node_type,
                "path": path if index == 0 else f"{path}_{index}",
                "settings": settings,
                "mark_id": mark["id"],
                "semantic_id": f"{mark['id']}:row:{index}" if kind == "text" else mark["id"],
                "view_id": view["id"],
                "role": "annotation" if kind == "text" else "mark",
            }
        )
    if kind == "errorbar" and {"x_low", "y_low"} <= layer["mappings"].keys():
        # Each complete observation consists of X then Y, one shaft and two caps per axis.
        for i, node in enumerate(nodes):
            row, stroke = divmod(i, 6)
            node.update(
                error_axis="xy"[stroke // 3],
                error_row=row,
                error_stroke=("shaft", "low", "high")[stroke % 3],
            )
    if (
        layer["role"] == "geometry"
        and kind in ("polygon", "line", "segment")
        and layer["mappings"].keys() & {"group_id", "ring_id"}
    ):
        from sciplot_core.plot_grammar.vertices import part_keys

        for node, (group, ring) in zip(nodes, part_keys(coordinates(ir, layer), mark), strict=True):
            node["group_id"] = group
            if ring is not None:
                node["ring_id"] = ring
    # Veusz paints the last child first. Keep the opaque box behind its median.
    if kind == "polygon":
        return sorted(nodes, key=lambda n: n["type"] == "polygon")
    return nodes[1:] + nodes[:1] if kind == "boxplot" else nodes


def vertex_settings(ir, view, layer, mark):
    from sciplot_core.plot_grammar.vertices import arrows, paths, groups

    kind = mark["type"]
    data = coordinates(ir, layer)
    frames = {p["view_id"]: p["plot_mm"] for p in ir["layout"]["panels"]}
    scales = {s["id"]: s for s in ir["scales"]}
    axes = [scales[layer[d + "_scale"]] for d in "xy"]
    out = []

    def cols(points, channel):
        return {k + channel: [p[i] for p in points] for i, k in enumerate("xy")}

    cycles = data.get("cycle_id")
    starts = [part[0][0] for _, part in groups(data)] if cycles else []
    for i, part in enumerate(mark_data_geometry(data, mark)):
        if kind == "segment":
            a, b = part.points
            shaft = dict(xPos=[a[0]], yPos=[a[1]], xPos2=[b[0]], yPos2=[b[1]])
            rgb = mark["style"]["line_color"]
            if "color" in data:
                from sciplot_core.plot_grammar.continuous import color

                rgb = shaft["Line/color"] = color(view["continuous"], data["color"][i])
            out.append(shaft)
            for arrow in arrows(a, b, mark, axes, frames[view["id"]][2:]):
                out.append(
                    {
                        **cols(arrow, "Pos"),
                        "Fill/color": rgb,
                        "positioning": "axes",
                    }
                )
        elif kind == "line":
            points = cols(part.points, "Data")
            if "parts" in mark and "color" in mark["parts"][i]:
                points.update(
                    {
                        "PlotLine/color": mark["parts"][i]["color"],
                        "PlotLine/joinStyle": "round",
                        "PlotLine/capStyle": "round",
                    }
                )
            elif cycles and cycles[starts[i]] != cycles[0]:
                options = view.get("trajectory")
                policy = options if isinstance(options, dict) else {}
                opacity = mark["style"].get("line_opacity", 1) * policy.get(
                    "subsequent_opacity", 0.55
                )
                points["PlotLine/transparency"] = round((1 - opacity) * 100)
                if "subsequent_style" in policy:
                    points["PlotLine/style"] = normalize_line_style(policy["subsequent_style"])
            out.append(points)
        else:
            geom = cols(part.points, "Pos")
            if "parts" in mark:
                # Sealed scalar faces reproduce the opaque colour key, independently
                # of the uniform, translucent area style used for ordinary polygons.
                geom["Fill/color"] = mark["parts"][i]["color"]
                geom["Fill/transparency"] = 0
            out.append(geom)
    if "ring_id" in data and kind == "polygon" and mark["style"]["border_width_pt"]:
        out.extend(
            cols((*ring, ring[0]), "Data") for _, rings in paths(data, True) for ring in rings
        )
    return out
