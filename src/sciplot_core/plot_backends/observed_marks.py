"""Resolve requested XY sample identities against a native QA painting.

One visible point mark per measurement layer, with or without a line. Centers
are painter inputs in page mm (origin upper left, y down), reconciled in
source order against the selection AND native path count. Drawn does not
guarantee unobscured ink. Clipping refers to the center, not the whole symbol.
Radius and signed gap are estimates using circumscribed marker outlines in
this panel. A negative gap means possible overlap, not proof of intersection.
"""

from collections import defaultdict
from math import ceil, floor, hypot, isclose
from typing import Any

from sciplot_core.plot_grammar.mark_geometry import visible_mark
from sciplot_core.plot_grammar.marker_selection import (
    MarkerGlyph,
    MarkerSelection,
    paired_marker_centers,
)
from .figure_marks import coordinates, mark_path
from .physical_markers import physical_marker_occurrence, physical_marker_radius_mm


def watched_points(
    ir: dict[str, Any],
    watch: dict[str, list[int]],
    occurrences: dict[str, MarkerSelection],
    painted: dict[str, list[tuple[float, float]]],
    records: dict[str, tuple[bool, int | None]],
) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[str, int]]:
    totals: dict[str, int] = {}
    result: dict[str, dict[str, dict[str, Any]]] = {
        key: {str(i): {"status": "unknown"} for i in indices} for key, indices in watch.items()
    }
    scales = {scale["id"]: scale for scale in ir["scales"]}
    for view in ir["views"]:
        layers = [
            layer
            for layer in view["layers"]
            if layer.get("visible", True) and layer["role"] == "measurement"
        ]
        if not any(layer["id"] in watch for layer in layers):
            continue
        vid = view["id"]
        plot = next(p["plot_mm"] for p in ir["layout"]["panels"] if p["view_id"] == vid)
        selection = occurrences.get(vid) or physical_marker_occurrence(ir, view)
        groups: dict[str, list[MarkerGlyph]] = defaultdict(list)
        owners = {}
        for glyph in selection.glyphs:
            rep = glyph.representative
            groups[rep.mark_id].append(glyph)
            for ref in glyph.observations:
                # A fixed manual mark can also be listed in a coincident
                # adaptive group. Prefer its own independently painted glyph.
                if str(ref.index) in result.get(ref.layer_id, {}) and (
                    ref == rep or ref not in owners
                ):
                    owners[ref] = rep

        measured = {}
        complete = True
        for layer in layers:
            marks = [
                m
                for m in layer["marks"]
                if m["type"] == "point"
                and visible_mark("point", {"marker_opacity": 1, **m["style"]})
            ]
            if len(marks) != 1:
                if marks:
                    complete = False
                continue
            key, mark = layer["id"], marks[0]
            path = mark_path(vid, key, mark["id"])
            actual, glyphs = painted.get(path, []), groups[mark["id"]]
            equalarea, count = records.get(path, (False, 0))
            if layer["mappings"].keys() & {"color", "size"}:
                actual = []
                count = 0
                for index in range(
                    len(
                        ir["datasets"][layer["dataset_id"]]["columns"][layer["mappings"]["x"]][
                            "values"
                        ]
                    )
                ):
                    widget = path if index == 0 else f"{path}_{index}"
                    actual.extend(painted.get(widget, ()))
                    count += records.get(widget, (False, 0))[1] or 0
            # Preserve the original finite-run order, including manual stride.
            # Do not guess a nearest index when native paths were coalesced.
            matched = count == len(actual) == len(glyphs) and all(
                isclose(g.x_mm, x, abs_tol=0.12) and isclose(g.y_mm, y, abs_tol=0.12)
                for g, (x, y) in zip(glyphs, actual, strict=True)
            )
            complete &= matched
            if matched and glyphs:
                radius = (
                    glyphs[0].radius_mm
                    if equalarea
                    else physical_marker_radius_mm(
                        mark, equalarea=False, binding=ir.get("rendering_contract")
                    )
                )
                for g, (x, y) in zip(glyphs, actual, strict=True):
                    measured[g.representative] = (
                        x,
                        y,
                        g.radius_mm if "size" in layer["mappings"] else radius,
                    )
            if key not in watch:
                continue
            data = coordinates(ir, layer)
            centers = paired_marker_centers(
                data, scales[layer["x_scale"]], scales[layer["y_scale"]], plot
            )
            inside = {c.index for c in centers if str(c.index) in result[key]}
            for i in watch[key]:
                if not 0 <= i < len(data["x"]) or data["x"][i] is None or data["y"][i] is None:
                    continue
                if i not in inside:
                    result[key][str(i)]["status"] = "clipped"
                elif matched:
                    result[key][str(i)]["status"] = "thinned"

        if complete and measured:
            totals[vid] = len(measured)
        for ref, rep in owners.items():
            row = result[ref.layer_id][str(ref.index)]
            if rep not in measured:
                row["status"] = "unknown"
                continue
            x, y, radius = measured[rep]
            row.update(
                status="drawn",
                center_mm=[round(x, 4), round(y, 4)],
                radius_bound_mm=ceil(radius * 1000) / 1000,
            )
            if ref != rep:
                row.update(status="shared", via=[rep.layer_id, rep.index])
            if complete and len(measured) > 1:
                gap = min(
                    hypot(x - a, y - b) - radius - r
                    for peer, (a, b, r) in measured.items()
                    if peer != rep
                )
                row["gap_bound_mm"] = floor(gap * 1000) / 1000
    return result, totals
