"""Resolve presentation lines from the immutable measured datasets, never vice versa."""

import math
from typing import Any

from sciplot_core.plot_document.errors import fail

from sciplot_core.foundation.json_hashing import canonical_json_sha256


def peak_layers(views: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """A plotted measurement must keep its stored coordinates unobscured by display transforms."""
    return {
        layer["id"]: layer
        for view in views
        if "display_stack" not in view and "waterfall" not in view
        for layer in view["layers"]
        if layer.get("visible", True)
        and layer["role"] == "measurement"
        and set(layer["mappings"]) == {"x", "y"}
        and any(mark["type"] == "line" for mark in layer["marks"])
        and all(mark["type"] in {"line", "point"} for mark in layer["marks"])
    }


def resolve_display_curves(
    views: list[dict[str, Any]], datasets: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    result = {}
    for view in views:
        if "display_stack" in view or "waterfall" in view:
            result.update(_stacked_curves(view, datasets))
    return result


def validate_stack_view(view: dict[str, Any], scales: dict[str, Any]) -> None:
    layers = [layer for layer in view["layers"] if layer["role"] != "guide"]
    axes = {(layer["x_scale"], layer["y_scale"]) for layer in layers}
    if (
        len(layers) < 2
        or len(axes) != 1
        or not all(
            len(layer["marks"]) == 1
            and layer["marks"][0]["type"] == "line"
            and {"x", "y"} == set(layer["mappings"])
            and scales.get(layer["y_scale"], {}).get("transform") == "linear"
            for layer in layers
        )
    ):
        fail(
            "figure_display_stack_scope",
            "A spectral stack requires multiple linear-Y line-only curves sharing the same axes.",
            "/views/display_stack",
            "stack_scope",
        )


def _stacked_curves(view: dict[str, Any], datasets: dict[str, dict[str, Any]]) -> dict[str, Any]:
    from sciplot_core.plot_grammar.stacking import stack_display_responses

    records = []
    for layer in view["layers"]:
        if layer["role"] == "guide" or ("waterfall" in view and not layer.get("visible", True)):
            continue
        columns = datasets[layer["dataset_id"]]["columns"]
        x_column, y_column = (layer["mappings"][channel] for channel in ("x", "y"))
        records.append(
            (layer, x_column, y_column, columns[x_column]["values"], columns[y_column]["values"])
        )
    if "waterfall" in view:
        wf = view["waterfall"]
        values = [v for *_, ys in records for v in ys if v is not None]
        if len(records) < 2 or not values or max(values) <= min(values):
            raise ValueError("Waterfall needs two visible curves and a positive intensity span.")
        step = (max(values) - min(values)) * wf.get("offset_fraction", 0.85)
        responses = [
            [
                None if v is None else v + step * (len(records) - i - 1 if wf.get("reverse") else i)
                for v in ys
            ]
            for i, (*_, ys) in enumerate(records)
        ]
    else:
        responses = stack_display_responses(
            [
                tuple(
                    float("nan") if xv is None or yv is None else yv
                    for xv, yv in zip(x, y, strict=True)
                )
                for _, _, _, x, y in records
            ]
        )
    group_hash = canonical_json_sha256(
        {
            "policy": view.get("waterfall", view.get("display_stack")),
            "members": [
                {"layer_id": layer["id"], "dataset_id": layer["dataset_id"], "x": x, "y": y}
                for layer, _, _, x, y in records
            ],
        },
        allow_nan=False,
    )
    result = {}
    for (layer, x_column, y_column, x, y), response in zip(records, responses, strict=True):
        if any(
            xv is not None and yv is not None and not math.isfinite(shift)
            for xv, yv, shift in zip(x, y, response, strict=True)
        ):
            fail(
                "figure_display_stack_nonfinite",
                "The presentation stack could not retain finite response geometry.",
                "/views/display_stack",
                "finite_display_coordinates",
            )
        (mark,) = layer["marks"]
        result[mark["id"]] = {
            "source_dataset_id": layer["dataset_id"],
            "x_column": x_column,
            "y_column": y_column,
            "input_numeric_hash": canonical_json_sha256({"x": x, "y": y}, allow_nan=False),
            "stack_input_hash": group_hash,
            "curve": {
                "x": x,
                "y": [
                    None if xv is None or yv is None else shift
                    for xv, yv, shift in zip(x, y, response, strict=True)
                ],
            },
        }
    return result


def stack_labels(
    views: list[dict[str, Any]],
    scales: dict[str, Any],
    layout: dict[str, Any],
    display: dict[str, Any],
    guides: list[dict[str, Any]],
    *,
    font_size_pt: float,
) -> list[dict[str, Any]]:
    """Derive complete source labels from the same shifted curves in the physical frame."""
    from sciplot_core.plot_layout.direct_labels import (
        automatic_label_boxes_for_frame,
        DirectLabelBlocked,
        LabelTrace,
    )

    result = []
    for view in views:
        if "display_stack" not in view or any(
            g["visible"] and g["type"] == "legend" and g.get("view_id", view["id"]) == view["id"]
            for g in guides
        ):
            continue
        layers = [
            layer
            for layer in view["layers"]
            if layer.get("visible", True) and layer["role"] != "guide"
        ]
        if not layers:
            continue
        panel = next(item for item in layout["panels"] if item["view_id"] == view["id"])
        _, _, width, height = panel["plot_mm"]
        axes = {dimension: scales[layers[0][dimension + "_scale"]] for dimension in ("x", "y")}
        domains = {
            dim: axis["domain"][::-1] if axis["direction"] == "descending" else axis["domain"]
            for dim, axis in axes.items()
        }
        series = []
        for layer in layers:
            (mark,) = layer["marks"]
            curve = display[mark["id"]]["curve"]
            xs, ys = (
                tuple(float("nan") if value is None else value for value in curve[dim])
                for dim in ("x", "y")
            )
            series.append(
                LabelTrace(
                    layer["label"],
                    xs,
                    ys,
                    mark["style"]["line_color"],
                    line_width=mark["style"]["line_width_pt"],
                    line_style=mark["style"]["line_style"],
                )
            )
        placements = []
        for side in ("left", "right"):
            try:
                score, anchors = automatic_label_boxes_for_frame(
                    series,
                    bounds=(*domains["x"], *domains["y"]),
                    width=width,
                    height=height,
                    font_size_pt=font_size_pt,
                    side=side,
                    xlog=axes["x"]["transform"] == "log",
                )
                placements.append((score, side, anchors))
            except DirectLabelBlocked:
                continue
        if not placements:
            fail(
                "figure_display_stack_label_layout",
                "Inline labels do not fit. Use legend=True or a 110 mm high panel.",
                "/views/display_stack",
                "inline_label_clearance",
            )
        _, side, anchors = min(placements)
        for item, layer, (x, y) in zip(series, layers, anchors, strict=True):
            result.append(
                {
                    "id": layer["id"] + ":stack-label",
                    "text": item.label,
                    "visible": True,
                    "space": "data",
                    "view_id": view["id"],
                    "x_scale": layer["x_scale"],
                    "y_scale": layer["y_scale"],
                    "x": x,
                    "y": y,
                    "style": {
                        "font_size_pt": font_size_pt,
                        "color": item.color,
                        "align_h": side,
                        "align_v": "top",
                    },
                }
            )
    return result


def baseline_labels(view, scales, panel, geometry):
    from sciplot_core.plot_layout.baseline import anchors, FONT_PT, PT_MM
    from .mark_geometry import fraction
    from itertools import pairwise

    _, _, w, h = panel["plot_mm"]
    layers = [
        layer for layer in view["layers"] if layer["role"] != "guide" and layer.get("visible", True)
    ]
    traces = []
    for layer in layers:
        sx, sy = (scales[layer[d + "_scale"]] for d in ("x", "y"))
        style = layer["marks"][0]["style"]
        segments = []
        for path in geometry[layer["id"]]:
            points = ((w * fraction(x, sx), h * (1 - fraction(y, sy))) for x, y in path.points)
            segments.extend(pairwise(points))
        traces.append((layer["label"], style["line_width_pt"] * PT_MM / 2, segments))
    positions = anchors(traces, w, h)
    if positions is None:
        return None
    return [
        dict(
            id=layer["id"] + ":stack-label",
            text=layer["label"],
            visible=True,
            space="view",
            view_id=view["id"],
            x=x / w,
            y=y / h,
            style=dict(
                font_size_pt=FONT_PT,
                color=layer["marks"][0]["style"]["line_color"],
                align_h="center",
                align_v="bottom",
            ),
        )
        for layer, (x, y) in zip(layers, positions, strict=True)
    ]
