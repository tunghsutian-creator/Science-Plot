"""Exact measured anchor and an independent physical label origin."""

import math
from typing import Any

from sciplot_core.plot_document.errors import fail
from sciplot_core.plot_transforms.lineage import row_origins

from .display import peak_layers
from .mark_geometry import fraction


MARKER_DIAMETER_MM = 1.2


def peak_layer(annotation: dict[str, Any], views: list[dict[str, Any]]) -> dict[str, Any]:
    """Share observation admission and require exit through that layer's exact axes."""
    layer = peak_layers(views).get(annotation["observed_peak"]["layer_id"])
    if layer is None or any(
        annotation[axis + "_scale"] != layer[axis + "_scale"] for axis in ("x", "y")
    ):
        fail(
            "figure_observed_peak_layer",
            "An observed peak needs its exact visible measured line and axes.",
            "/annotations",
            "measured_xy_curve",
        )
    if math.hypot(*annotation["offset_mm"]) < 2:
        fail(
            "figure_observed_peak_offset",
            "Separate the label from the measured point by at least 2 mm.",
            "/annotations/offset_mm",
            "physical_label_offset",
        )
    return layer


def peak_text_alignment(offset: list[float]) -> dict[str, str]:
    dx, dy = offset
    if abs(dx) >= abs(dy):
        return {"align_h": "left" if dx > 0 else "right", "align_v": "center"}
    return {"align_h": "center", "align_v": "top" if dy > 0 else "bottom"}


def peak_positions(
    annotation: dict[str, Any],
    views: list[dict[str, Any]],
    scales: dict[str, Any],
    layout: dict[str, Any],
    datasets: dict[str, Any],
) -> tuple[list[float], list[float]]:
    layer = peak_layer(annotation, views)
    peak = annotation["observed_peak"]
    dataset = datasets[layer["dataset_id"]]
    index = peak["point_index"]
    x, y = peak["source"]["x"], peak["source"]["y"]
    sources = dataset["provenance"]["sources"]
    if (
        len(sources) != 1
        or any(sources[0][key] != ref[key] for ref in (x, y) for key in ("source_id", "sha256"))
        or x["row_index"] != y["row_index"]
        or x["column_index"] == y["column_index"]
    ):
        fail(
            "figure_observed_peak_binding",
            "The anchor is not bound to a single exact paired original row.",
            "/annotations/observed_peak",
            "measured_source",
        )
    original = sources[0]
    if row_origins(dataset)[index : index + 1] != [
        [{"source_id": x["source_id"], "row": x["row_index"]}]
    ] or any(ref["column_index"] not in original["column_indices"].values() for ref in (x, y)):
        fail(
            "figure_observed_peak_binding",
            "The anchor does not match the curve's retained physical row and columns.",
            "/annotations/observed_peak",
            "measured_row",
        )
    fractions = []
    for axis in ("x", "y"):
        coordinate = dataset["columns"][layer["mappings"][axis]]["values"][index]
        if coordinate is None or coordinate != annotation[axis]:
            fail(
                "figure_observed_peak_coordinates",
                "The annotation coordinates must equal the selected measured point.",
                "/annotations/observed_peak",
                "exact_curve_coordinates",
            )
        scale = scales[annotation[axis + "_scale"]]
        if annotation["visible"] and not scale["domain"][0] <= coordinate <= scale["domain"][1]:
            fail(
                "figure_observed_peak_outside_view",
                "The measured point is outside its unchanged axes.",
                "/annotations/observed_peak",
                "anchor_domain",
            )
        fractions.append(fraction(coordinate, scale))
    left, top, width, height = next(
        p["plot_mm"] for p in layout["panels"] if p["view_id"] == annotation["view_id"]
    )
    anchor = [left + fractions[0] * width, top + (1 - fractions[1]) * height]
    radius = MARKER_DIAMETER_MM / 2
    if annotation["visible"] and not (
        radius <= anchor[0] <= layout["width_mm"] - radius
        and radius <= anchor[1] <= layout["height_mm"] - radius
    ):
        fail(
            "figure_observed_peak_outside_canvas",
            "The marker does not fit around the point on this page.",
            "/annotations/observed_peak",
            "marker_canvas_bounds",
        )
    return anchor, [
        value + delta for value, delta in zip(anchor, annotation["offset_mm"], strict=True)
    ]
