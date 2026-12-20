"""Page regions in millimetres, independent of measured values and legend lengths."""

from sciplot_core.rendering_contract.registry import capabilities, contract_value


def template(binding):
    if capabilities(binding).physical_layout:
        return contract_value("layout.frame", binding)
    return None


def regions(frame, canvas, margins, first, with_key, column):
    width, height = canvas["width_mm"], canvas["height_mm"]
    side = None
    if first.get("facet"):
        margins = dict(
            zip(("left", "top", "right", "bottom"), frame["facet_mm"][:4], strict=True)
        )
    if "key_group" in first:
        if width >= 2 * column and with_key:
            left, top, right, bottom = frame["key_column_mm"]
            side = [
                column + left,
                top,
                width - column - left - right,
                height - top - bottom,
            ]
            margins["right"] += width - column
        elif width < 2 * column:
            margins["right"] = 21
    if "spokes" in first:
        cx, cy, _ = frame["radar_mm"]
        half = 25 if width >= 2 * column else 17
        if "key_group" not in first:
            cx = width / 2
        elif width < 2 * column:
            cx = 19
        margins = dict(
            left=cx - half,
            right=width - cx - half,
            top=cy - half,
            bottom=height - cy - half,
        )
    return margins, side


def projection(spec, properties):
    """Return (axis lengths, low/high insets). Keep explicit per-axis policies intact."""
    if not spec.get("publication_spacing") or spec["composition"]["kind"] != "single":
        return None
    view = spec["views"][0]
    layers = [layer for layer in view["layers"] if layer.get("visible", True)]
    if not layers or view.get("display_stack") or "spokes" in layers[0]:
        return None
    marks = {m["type"] for layer in layers for m in layer["marks"]}
    if "scalar_grid" in marks:
        return None

    def value(name):
        return properties[name]["value"]

    frame = value("layout.frame")
    from sciplot_core.plot_grammar.house import resolved_layout_input

    layout, margins = resolved_layout_input(spec)
    key = any(g["visible"] for g in spec["guides"])
    first = layers[0]
    margins, _ = regions(frame, layout, margins, first, key, value("canvas.width_mm"))
    w = layout["width_mm"] - margins["left"] - margins["right"]
    h = layout["height_mm"] - margins["top"] - margins["bottom"]
    x, y = (
        next(s["quantity"] for s in spec["scales"] if s["dimension"] == d) for d in "xy"
    )
    rows = (
        len(
            {
                s["condition_key"]
                for s in layers
                if "condition_key" in s and "sample_key" not in s
            }
        )
        if key
        else 0
    )
    row_height = value("legend.font_size_pt") * 25.4 / 72 * 1.32
    reserve = None
    if "bar" in marks:
        top = (
            max(frame["condition_top_mm"], 4.4 + row_height * rows)
            if rows
            else frame["bar_top_mm"]
        )
        pad = [0, 0, 0, top]
    elif "boxplot" in marks:
        pad = frame["box_mm"]
    elif x == "category" or any("point_label" in layer for layer in layers):
        b = frame["category_bottom_mm"]
        pad = [*frame["point_mm"][:2], b, frame["condition_top_mm"] if rows else b]
    elif "overview_key" in first or "key_group" in first:
        pad = frame["comparison_mm"].copy()
        if key and "overview_key" in first:
            count = len({s["overview_key"] for s in layers})
            reserve = (count * row_height, 0, 0)
    elif x == "molar_mass" or y == "distribution":
        pad = frame["peak_mm"]
    elif y in {"offset_heat_flow", "heat_flow"}:
        pad = frame["spectrum_mm"]
    elif x == "thickness_position":
        pad = frame["profile_mm"]
    elif x == "strain" or "point" in marks:
        pad = frame["point_mm"].copy()
    else:
        pad = frame["curve_mm"]
    if rows and "point" in marks:
        reserve = (rows * row_height, *frame["point_correction_mm"])
    pad = list(pad)
    pt = 25.4 / 72
    half_axis = value("axis.line_width_pt") * pt / 2
    for i, dim in enumerate("xy"):
        ink = value("line.width_pt") / 2
        for layer in layers:
            for mark in layer["marks"]:
                style = mark["style"]
                if mark["type"] == "point":
                    ink = max(
                        ink,
                        style.get(
                            "marker_size_pt",
                            (
                                value("marker.diameter_pt")
                                - value("marker.line_width_pt")
                            )
                            / 2,
                        )
                        + style.get(
                            "marker_line_width_pt", value("marker.line_width_pt")
                        )
                        / 2,
                    )
                if mark["type"] == "errorbar":
                    ink = max(
                        ink,
                        (
                            style.get(
                                "cap_width_pt", value("errorbar.adapter_cap_width_pt")
                            )
                            / 2
                            if dim == "x"
                            else 0
                        )
                        + style.get("line_width_pt", value("errorbar.line_width_pt"))
                        / 2,
                    )
                ink = max(ink, style.get("line_width_pt", 0) / 2)
        gap = (
            frame["spectrum_end_mm"]
            if i == 0 and y in {"offset_heat_flow", "heat_flow"}
            else frame["data_gap_mm"]
        )
        for j in (2 * i, 2 * i + 1):
            pad[j] = max(pad[j], half_axis + gap + pt * ink)
    result = {"x": (w, *pad[:2]), "y": (h, *pad[2:])}
    if reserve:
        height, below, above = reserve
        # A top legend can use the full width. Leave one physical pen budget
        # around it only if the extrema would actually enter that band.
        threshold = (
            height
            + value("legend.edge_padding_mm")
            + half_axis
            + frame["key_pad_mm"]
            + value("legend.curve_clearance_mm")
            + pt * ink
        )
        result["top_key"] = (threshold, below, above)
    return result


def key_correction(size, spec, scale, geometry, values):
    """One vertical adjustment. Only observations beneath an overview key constrain it."""
    from sciplot_core.plot_grammar.mark_geometry import fraction
    from .decorations import text_width_mm

    if scale["direction"] == "descending":
        return None
    length, low, high = size["y"]
    threshold, below, above = size["top_key"]
    peak = max(values)
    layers = spec["views"][0]["layers"]
    if "overview_key" in layers[0]:
        sx = next(s for s in spec["scales"] if s["id"] == layers[0]["x_scale"])
        font = contract_value("legend.font_size_pt", spec["rendering_contract"])
        right = 8.5 + max(text_width_mm(s["overview_key"], font) for s in layers)
        local = [
            y
            for s in layers
            for item in geometry[s["id"]]
            for x, y in item.points
            if size["x"][0] * fraction(x, sx) <= right
        ]
        if not local:
            return None
        peak = max(local)
    if (1 - fraction(peak, scale)) * length >= threshold:
        return None
    bottom = min(values)
    if bottom < peak < max(values):
        ratio = fraction(peak, dict(scale, domain=[bottom, max(values)]))
        threshold = length - low - (length - low - threshold) / ratio
    return length, low + below, max(high + above, threshold + 0.1)
