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


def _peak_y(ir, view, item, sx, sy):
    """Interpolate only finite adjacent display samples, in the actual axis space."""
    target = item.get("target_layer")
    if target is None:
        return item["y"]
    layers = [
        layer
        for layer in view["layers"]
        if layer.get("visible", True)
        and target
        in (layer["id"], layer["id"].split(":")[2], layer["binding_id"], layer.get("sample_id"))
    ]
    if len(layers) != 1:
        raise ValueError(f"{item['id']} needs exactly one visible target_layer, received {target}.")
    layer = layers[0]
    if "y" in item:
        return item["y"]
    mark = next((m for m in layer["marks"] if m["type"] == "line"), None)
    if mark is None:
        raise ValueError(f"{item['id']} must target a line or supply y.")
    curve = ir.get("display_curves", {}).get(mark["id"], {}).get("curve")
    if curve is None:
        cols = ir["datasets"][layer["dataset_id"]]["columns"]
        curve = {d: cols[layer["mappings"][d]]["values"] for d in "xy"}
    x = item["x"]
    candidates = []
    previous = None
    for a, b in zip(curve["x"], curve["y"], strict=True):
        if a is None or b is None:
            previous = None
            continue
        if a == x:
            candidates.append(b)
        elif previous is not None:
            u, v = previous
            if min(a, u) < x < max(a, u):
                t = (fraction(x, sx) - fraction(u, sx)) / (fraction(a, sx) - fraction(u, sx))
                candidates.append(
                    v + t * (b - v)
                    if sy["transform"] == "linear"
                    else math.exp(math.log(v) + t * (math.log(b) - math.log(v)))
                )
        previous = a, b
    if not candidates:
        raise ValueError(f"{item['id']}: no displayed data at x={x} on {target}.")
    return max(candidates, key=lambda y: fraction(y, sy))


def _display_segments(ir, view, sx, sy, frame):
    from itertools import pairwise
    from .mark_geometry import layer_geometry

    x0, y0, w, h = frame
    for layer in view["layers"]:
        if not layer.get("visible", True) or layer["role"] == "guide":
            continue
        for part in layer_geometry(layer, ir["datasets"], display_curves=ir.get("display_curves")):
            if part.kind == "path":
                points = (
                    (x0 + w * fraction(a, sx), y0 + h * (1 - fraction(b, sy)))
                    for a, b in part.points
                )
                yield from pairwise(points)


def resolve_callouts(ir):
    """Seal label tiers after stack offsets, projection, alignment and broken frames."""
    from sciplot_core.plot_layout.decorations import text_width_mm
    from sciplot_core.foundation.rectangle_geometry import segment_box_distance

    scales = {s["id"]: s for s in ir["scales"]}
    panels = {p["view_id"]: p["plot_mm"] for p in ir["layout"]["panels"]}
    requested = set()
    drawn = set()
    for view in ir["views"]:
        peaks = [d for d in view.get("decorations", []) if d["type"] == "peak_callout"]
        if not peaks:
            continue
        sx, sy = (scales[view["layers"][0][d + "_scale"]] for d in "xy")
        x0, y0, w, h = panels[view["id"]]
        boxes = []
        paths = list(_display_segments(ir, view, sx, sy, panels[view["id"]]))
        for d in sorted(peaks, key=lambda d: (d["x"], d["id"])):
            address = f"decoration:{view['id'][5:].partition(':segment:')[0]}:{d['id']}"
            requested.add(address)
            x = d["x"]
            if not sx["domain"][0] <= x <= sx["domain"][1]:
                continue
            y = _peak_y(ir, view, d, sx, sy)
            if not sy["domain"][0] <= y <= sy["domain"][1]:
                continue
            px = x0 + w * fraction(x, sx)
            py = y0 + h * (1 - fraction(y, sy))
            dx, dy = d.get("offset_mm", [0, 3.5])
            guide = d.get("guide", "tick")
            cx, cy = px + dx, py - dy
            half = text_width_mm(d["text"], 6) / 2
            if guide == "drop_dashed":
                cy = min(cy, y0 + 2.6 - (dy - 3.5))
            elif "offset_mm" not in d:
                # The sloping sides of a peak can intersect the text even when
                # the anchor is clear. Test the entire estimated label rectangle.
                while cy > y0 + 1.4 and any(
                    segment_box_distance(a, b, [cx - half, cy - 1, cx + half, cy + 1]) < 1.8
                    for a, b in paths
                ):
                    cy -= 0.5
            for _ in range(len(boxes) + 1):
                other = next(
                    (
                        b
                        for b in boxes
                        if abs(b[0] - cx) < b[2] + half + 1.5 and abs(b[1] - cy) < 3.8 - 1e-8
                    ),
                    None,
                )
                if not other:
                    break
                cy = other[1] + (3.8 if guide == "drop_dashed" else -3.8)
                if cy < y0 + 1.4 or (guide == "drop_dashed" and cy > py - 2.6):
                    raise ValueError(
                        f"720 dpi: {address} overlaps {other[3]}. Adjust offset_mm or enlarge the frame."
                    )
            if not (x0 <= cx <= x0 + w and y0 <= cy <= y0 + h):
                raise ValueError(
                    f"720 dpi: {address} outside the frame. Adjust offset_mm or y limits."
                )
            boxes.append((cx, cy, half, address))
            if guide == "tick":
                leader = [[px, py - 0.35], [px, py - 1.0]]
            elif guide == "arrow":
                t = min(0.85, 1.55 / math.hypot(cx - px, cy - py))
                leader = [[cx + (px - cx) * t, cy + (py - cy) * t], [px, py]]
            else:
                leader = [[px, cy + 1.65], [px, y0 + h]]
            view.setdefault("peak_callouts", {})[d["id"]] = dict(
                anchor=[x, y], label_mm=[cx, cy], leader_mm=leader
            )
            drawn.add(address)
        # A long drop must leave a clear text band above the spectra even
        # when another label is staggered directly over the same column.
        for item in peaks:
            if item.get("guide") != "drop_dashed":
                continue
            plan = view.get("peak_callouts", {}).get(item["id"])
            if plan is None:
                continue
            start = plan["leader_mm"][0]
            for cx, cy, half, other in boxes:
                if abs(start[0] - cx) < half + 1.8 and not other.endswith(":" + item["id"]):
                    start[1] = max(start[1], cy + 2.7)
    if requested - drawn:
        raise ValueError(f"Peak outside the visible domain: {sorted(requested - drawn)}")
