"""Lower resolved metric-flow axes and line/point legends to native widgets.

This module consumes PlotIR only. House values, inheritance, membership and
ordering are resolved upstream; no policy or template is loaded here.
"""

from sciplot_core.rendering_contract.registry import contract_value, unified
from importlib import import_module
from typing import Any

from sciplot_core.plot_backends.figure_marks import (
    graph_path,
    line_settings,
    marker_settings,
    scale_name,
)
from sciplot_core.plot_backends.native_primitives import (
    NATIVE_MEASUREMENT_DPI,
    _text,
    native_name,
    number_unit,
)
from sciplot_core.plot_layout.decorations import guide_metrics
from .scientific_labels import axis_text_settings, native_label


def native_axis_style(style):
    """Shared native axis and colour-scale geometry from the resolved PlotIR."""
    return {
        **axis_text_settings(style),
        "outerticks": style["tick_direction"] == "out",
        "Line/hide": False,
        "Line/color": style["color"],
        "Line/width": number_unit(style["line_width_pt"], "pt"),
        "Line/transparency": 0,
        "MajorTicks/color": style["tick_color"],
        "MajorTicks/width": number_unit(style["major_tick_width_pt"], "pt"),
        "MajorTicks/length": number_unit(style["tick_length_pt"], "pt"),
        "MajorTicks/transparency": 0,
        "MinorTicks/hide": not style["minor_ticks_visible"],
        "MinorTicks/color": style["tick_color"],
        "MinorTicks/width": number_unit(style["minor_tick_width_pt"], "pt"),
        "MinorTicks/length": number_unit(style["minor_tick_length_pt"], "pt"),
        "MinorTicks/transparency": 0,
    }


def title_text(axis):
    lines = axis.get("label_lines", [axis["label"]])
    runs = axis.get("label_runs")

    def piece(start, end):
        if not runs:
            return None
        parts = []
        offset = 0
        for run in runs:
            text = run["text"]
            a, b = max(start - offset, 0), min(end - offset, len(text))
            if b > a:
                parts.append(dict(run, text=text[a:b]))
            offset += len(text)
        return parts

    result = []
    offset = 0
    for line in lines:
        result.append(native_label(line, piece(offset, offset + len(line))))
        offset += len(line) + 1
    return r"\\".join(result)


def axis_node(
    axis: dict[str, Any],
    scale: dict[str, Any],
    view: dict[str, Any],
    layout: dict[str, Any],
    panel: dict[str, Any],
) -> dict[str, Any]:
    """Lower physical axes using the resolved tick positions and labels."""
    del layout  # The containing graph already owns the resolved physical frame.
    style = axis["style"]
    low, high = scale["domain"]
    if scale["direction"] == "descending":
        low, high = high, low
    decorations = axis["visible"] and axis["id"] not in panel["suppressed_axis_ids"]
    settings: dict[str, Any] = {
        "direction": "horizontal" if scale["dimension"] == "x" else "vertical",
        "min": low,
        "max": high,
        "log": scale["transform"] == "log",
        "hide": not axis["visible"],
        "autoMirror": False,
        "reflect": False,
        "otherPosition": 1.0 if axis["side"] in {"top", "right"} else 0.0,
        "label": title_text(axis),
        "mode": "labels" if axis["tick_notation"] == "labels" else "numeric",
        "MajorTicks/manualTicks": axis["ticks"],
        "MajorTicks/hide": not (axis["ticks"] and axis.get("ticks_visible", True)),
        "MinorTicks/manualTicks": axis["minor_ticks"],
        "MinorTicks/number": style["minor_tick_count"],
        "Label/hide": not (decorations and axis["label_visible"]),
        **native_axis_style(style),
        "TickLabels/hide": not (
            decorations and bool(axis["ticks"]) and axis.get("tick_labels_visible", True)
        ),
        "TickLabels/format": {"general": "Auto", "power10": "%Ve", "labels": "Auto"}[
            axis["tick_notation"]
        ],
        "GridLines/hide": not style["grid_visible"],
        "MinorGridLines/hide": not style["minor_grid_visible"],
    }
    result: dict[str, Any] = {
        "type": "axis",
        "path": f"{graph_path(view['id'])}/{native_name('axis', axis['id'])}",
        "settings": settings,
    }
    # Veusz only admits category providers in increasing numeric bounds.
    # Category and coupled labels both need increasing bounds and reversed page positions.
    if axis["tick_notation"] == "labels" and scale["direction"] == "descending":
        settings.update(min=high, max=low, lowerPosition=1.0, upperPosition=0.0)
    if not axis.get("ticks_visible", True):
        settings["MinorTicks/hide"] = True
    if decorations and (
        not settings["TickLabels/hide"] or (axis["label_visible"] and axis["label"])
    ):
        result.update(
            semantic_id=axis["id"],
            role="axis_label",
            view_id=view["id"],
            allowed_bounds_mm=panel["cell_mm"],
        )
    return result


def axis_label_nodes(
    axis: dict[str, Any],
    scale: dict[str, Any],
    view: dict[str, Any],
    scales: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Explicit label providers use axis metrics; no synthetic scientific dataset."""
    if axis.get("tick_notation") != "labels" or not axis.get("tick_labels_visible", True):
        return []
    horizontal = scale["dimension"] == "x"
    other_id = view["layers"][0]["y_scale" if horizontal else "x_scale"]
    other = scales[other_id]["domain"][0]
    settings: dict[str, Any] = {
        "xAxis": native_name("axis", axis["id"]) if horizontal else scale_name(other_id),
        "yAxis": scale_name(other_id) if horizontal else native_name("axis", axis["id"]),
        "hide": False,
        "key": "",
        "marker": "none",
        "PlotLine/hide": True,
        "MarkerLine/hide": True,
        "MarkerFill/hide": True,
        "ErrorBarLine/hide": True,
        "FillAbove/hide": True,
        "FillBelow/hide": True,
        "Label/hide": True,
    }
    return [
        {
            "type": "xy",
            "path": f"{graph_path(view['id'])}/{native_name('axis-label', axis['id'] + ':' + str(index))}",
            "settings": {
                **settings,
                "labels": _text(label),
                "xData": [tick if horizontal else other],
                "yData": [other if horizontal else tick],
            },
        }
        for index, (tick, label) in enumerate(zip(axis["ticks"], axis["tick_labels"], strict=True))
    ]


def legend_nodes(guide: dict[str, Any], ir: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Return a closed native key plan, or None for an unsupported guide shape.

    Each entry gets one data-free XY symbol provider combining its resolved
    line and point channels. The native key's explicit order includes only
    these providers, so drawing-layer order and extra plotters cannot add,
    duplicate or reorder labels. Complex marks retain the caller's explicit
    generic-guide path rather than silently losing their symbols.
    """
    view_id = guide.get("anchor_view", guide.get("view_id"))
    if view_id is None:
        return None
    if not guide["visible"]:
        return []
    layers = {
        layer["id"]: layer
        for view in ir["views"]
        if view["id"] == view_id or guide["scope"] == "figure"
        for layer in view["layers"]
    }
    entries = guide["entries"]
    for entry in entries:
        kinds = [mark["type"] for mark in entry["marks"]]
        if (
            not kinds
            or any(
                kind
                not in {
                    "polygon",
                    "segment",
                    "stick",
                    "line",
                    "point",
                    "errorbar",
                    "bar",
                    "boxplot",
                    "band",
                }
                for kind in kinds
            )
            or not set(kinds) & {"segment", "stick", "polygon", "line", "point", "bar", "boxplot"}
            or len(kinds) != len(set(kinds))
            or entry["layer_id"] not in layers
        ):
            return None
    panel = next(panel for panel in ir["layout"]["panels"] if panel["view_id"] == view_id)
    parent, style = graph_path(view_id), guide["style"]
    scope = next(v for v in ir["views"] if v["id"] == view_id)
    anchor_layer = next(iter(scope["layers"]))
    providers = [
        _symbol_provider(guide, entry, anchor_layer, index, parent, ir.get("rendering_contract"))
        for index, entry in enumerate(entries)
    ]
    settings: dict[str, Any] = {
        "hide": False,
        "title": "",
        "order": ",".join(node["path"].rsplit("/", 1)[1] for node in providers),
        "orderswap": False,
        "exclude": "",
        "symbolswap": False,
        "Text/font": style["font_family"],
        "Text/size": number_unit(style["font_size_pt"], "pt"),
        "Text/color": style["color"],
        "Text/bold": style["font_weight"] == "bold",
        "Text/hide": False,
        "keyLength": number_unit(style["key_length_mm"], "mm"),
        "marginSize": style["margin_size"],
        "columns": guide["columns"],
        "Background/hide": not style["frame_visible"],
        "Border/hide": not style["frame_visible"],
        "horzPosn": "left" if guide["location"].endswith("left") else "right",
        "vertPosn": "top" if guide["location"].startswith("top") else "bottom",
    }
    if "native_layout" in guide:
        settings["compactRows"] = True
    if "position_fraction" in guide:
        horizontal, vertical = guide["position_fraction"]
        manual = True
        if "rendering:inside_best_binding" in ir.get("style_provenance", {}):
            # This position is a score-derived hint, not an authored corner.
            # Check the native key's authored packing in this actual frame,
            # not the scorer's hypothetical row count and plot size. Keep the
            # same scored corner when the manual anchor cannot contain it.
            _, _, width, height = panel["plot_mm"]
            body_width, body_height, _ = guide_metrics(guide)
            manual = (
                body_width <= (1 - horizontal) * width and body_height <= (1 - vertical) * height
            )
        if manual:
            settings.update(
                horzPosn="manual", vertPosn="manual", horzManual=horizontal, vertManual=vertical
            )
    key = {
        "type": "key",
        "path": f"{parent}/{native_name('legend', guide['id'])}",
        "settings": settings,
        "semantic_id": guide["id"],
        "role": "legend",
        "view_id": view_id,
        "allowed_bounds_mm": ir["layout"]["figure_guide_bounds_mm"]
        if "cell" in guide
        else panel["plot_mm"],
    }
    # Graph children paint backwards. Providers contain no data, and the key
    # precedes actual marks when the caller assembles the drawing plan.
    return [key, *providers]


def _symbol_provider(
    guide: dict[str, Any],
    entry: dict[str, Any],
    layer: dict[str, Any],
    index: int,
    parent: str,
    binding=None,
) -> dict[str, Any]:
    settings: dict[str, Any] = {
        "hide": False,
        "xData": [],
        "yData": [],
        "key": r"\\".join(_text(line) for line in entry["label"].split("\n"))
        if "native_layout" in guide
        else _text(entry["label"]),
        "xAxis": scale_name(layer["x_scale"]),
        "yAxis": scale_name(layer["y_scale"]),
        "PlotLine/hide": True,
        "marker": "none",
        "MarkerLine/hide": True,
        "MarkerFill/hide": True,
        "ErrorBarLine/hide": True,
        "FillAbove/hide": True,
        "FillBelow/hide": True,
    }
    for mark in entry["marks"]:
        style = mark["style"]
        if mark["type"] in ("segment", "stick", "line"):
            settings.update(line_settings(style, "PlotLine"))
        elif mark["type"] in ("polygon", "bar", "boxplot"):
            settings.update(
                marker_settings(
                    dict(
                        marker="square",
                        marker_color=style["border_color"],
                        marker_fill_color=style["fill_color"],
                        marker_line_width_pt=style["border_width_pt"],
                        marker_size_pt=(
                            contract_value("marker.diameter_pt", binding) - style["border_width_pt"]
                        )
                        / 2
                        if unified(binding)
                        else guide["style"]["font_size_pt"] * 0.28,
                    ),
                    binding,
                )
            )
        elif mark["type"] == "point" and style["marker_opacity"] != 0:
            settings.update(marker_settings(style, binding))
    return {
        "type": "xy",
        "path": f"{parent}/{native_name('legend-symbol', guide['id'] + ':' + str(index))}",
        "settings": settings,
    }


def _measure_key(document, key, frame, dpi):
    helper = import_module("veusz.document").PaintHelper(
        document,
        document.pageSize(0, dpi=(dpi, dpi), integer=False),
        dpi=(dpi, dpi),
    )
    key.draw(frame, helper)
    (box,) = helper.getControlGraph(key)
    return box


def fit_scored_keys(interface: Any, ir: dict, nodes: list[dict[str, Any]]) -> None:
    """Fit the measured key including the pen ends in the actual native frame."""
    from .key_layout import Ink, native_cells

    guides = ir["guides"]
    locations = {guide["id"]: guide["location"] for guide in guides}
    document = interface.document
    dpi = NATIVE_MEASUREMENT_DPI
    for node in nodes:
        location = locations.get(node.get("semantic_id", ""))
        if location is None or node["type"] != "key":
            continue
        key = document.resolveWidgetPath(None, node["path"])
        x, y, width, height = node["allowed_bounds_mm"]
        frame = tuple(mm * dpi / 25.4 for mm in (x, y, x + width, y + height))
        box = _measure_key(document, key, frame, dpi)
        view = next(v for v in ir["views"] if v["id"] == node["view_id"])
        guide = next(g for g in guides if g["id"] == node["semantic_id"])
        # The native key's control rectangle omits projecting pen end caps.
        inset = pen_inset(guide)
        kw, kh = (n * 25.4 / dpi + 2 * inset for n in box.dims)
        avoid = [n["avoid_mm"] for n in nodes if "avoid_mm" in n and n["view_id"] == view["id"]]
        if label := view["layers"][0].get("corner_label"):
            from .key_layout import advance

            lw = advance(label, guide["style"], True)
            avoid.append([x + width - 2 - lw, y + 1.7, lw, 2.6])
        if "cell" in guide:
            if kw > width or kh > height:
                raise ValueError("The measured shared legend exceeds its allocated cell.")
            left, top = x + (width - kw) / 2, y + (height - kh) / 2
            x, y, width, height = next(
                p["plot_mm"] for p in ir["layout"]["panels"] if p["view_id"] == node["view_id"]
            )
        else:
            ink = Ink(ir, view, node["allowed_bounds_mm"])
            fixed = "position_fraction" not in guide
            cells = native_cells(box, dpi, inset)
            rect = ink.place(kw, kh, location, avoid=avoid, cells=cells, fixed=fixed)
            if (
                guide.get("native_layout") == "auto"
                and guide["columns"] == 1
                and len(ir["views"]) == 1
                and 5 <= len(guide["entries"]) <= 10
                and kh > 0.42 * height
            ):
                # Compare real native layouts at the same scale. A rejected
                # trial must restore the single-column setting before save.
                path = node["path"] + "/columns"
                interface.Set(path, 2)
                double = _measure_key(document, key, frame, dpi)
                tw, th = (n * 25.4 / dpi + 2 * inset for n in double.dims)
                chosen = False
                if tw <= 0.62 * width:
                    pairs = native_cells(double, dpi, inset)
                    trial = ink.place(tw, th, location, avoid=avoid, cells=pairs, fixed=fixed)
                    axis, gap = ink.placement_gaps(trial, pairs, avoid)
                    if (
                        axis >= ink.edge
                        and gap >= ink.gap
                        and ink.gaps(trial, pairs)[1] > ink.gaps(rect, cells)[1]
                    ):
                        rect = trial
                        chosen = True
                if not chosen:
                    interface.Set(path, 1)
                if rect[2] > width or rect[3] > height:
                    raise ValueError(
                        "No measured legend fits. Shorten the labels or enlarge the panel."
                    )
            left, top, _, kh = rect
        for k, v in dict(
            horzPosn="manual",
            vertPosn="manual",
            horzManual=(left + inset - x) / width,
            vertManual=(y + height - top - kh + inset) / height,
        ).items():
            interface.Set(node["path"] + "/" + k, v)


def pen_inset(guide):
    from sciplot_core.plot_layout.decorations import PT_MM

    return (
        max(
            (
                m["style"].get("line_width_pt", 0)
                for entry in guide["entries"]
                for m in entry["marks"]
            ),
            default=0,
        )
        * PT_MM
        / 2
    )
