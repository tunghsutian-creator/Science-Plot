"""Locate one vertex of a sealed native XY line, independent of its ink test."""

from math import dist

from sciplot_core.foundation.rectangle_geometry import clip_segment
from sciplot_core.plot_grammar.mark_geometry import fraction, visible_mark
from sciplot_core.plot_layout.decorations import PT_MM

from .figure_marks import mark_nodes


def _crossing(vertex, neighbours, frame):
    """Nearest frame entry of an adjacent segment, in physical drawing space."""
    entries = []
    for other in neighbours:
        segment = clip_segment(vertex, other, frame)
        # A single contact with an endpoint or corner has no visible length.
        if segment and dist(*segment) > 1e-9:
            entries.append(segment[0])
    if not entries:
        return {"status": "clipped"}
    x, y = min(entries, key=lambda p: dist(vertex, p))
    left, top, right, bottom = frame
    w, h = min(1, right - left), min(1, bottom - top)
    x0 = min(max(x - w / 2, left), right - w)
    y0 = min(max(y - h / 2, top), bottom - h)
    return {
        "status": "clipped",
        "edge_mm": [round(x, 4), round(y, 4)],
        "box_mm": [round(v, 4) for v in (x0, y0, w, h)],
    }


def line_target(ir, view, layer, mark, index, nodes):
    """Project the watched sample, never a nearby crossing or the whole line.

    The compiler verifies display curves preserve X, row order and missing
    breaks. Access those arrays directly, without expanding every segment.
    The small probe box is a patch of the graph, not an ink or visibility claim.
    """
    if (
        mark["type"] != "line"
        or not layer.get("visible", True)
        or not visible_mark("line", mark["style"])
        or nodes != mark_nodes(ir, view, layer, mark)
    ):
        return {"status": "unknown"}

    columns = ir["datasets"][layer["dataset_id"]]["columns"]
    xs, ys = (columns[layer["mappings"][k]]["values"] for k in ("x", "y"))
    if type(index) is not int or not 0 <= index < len(xs) or len(xs) != len(ys):
        return {"status": "unknown"}
    if xs[index] is None or ys[index] is None:
        return {"status": "missing"}
    display = ir.get("display_curves", {}).get(mark["id"])
    if display is not None:
        curve = display["curve"]
        if (
            display.get("source_dataset_id") != layer["dataset_id"]
            or display.get("x_column") != layer["mappings"]["x"]
            or display.get("y_column") != layer["mappings"]["y"]
            or len(curve["x"]) != len(xs)
            or len(curve["y"]) != len(ys)
            or curve["x"][index] != xs[index]
            or curve["y"][index] is None
        ):
            return {"status": "unknown"}
        xs, ys = curve["x"], curve["y"]

    # A finite run of one has no line. A coincident pair alone is ambiguous.
    neighbours = [
        (xs[i], ys[i])
        for i in (index - 1, index + 1)
        if 0 <= i < len(xs) and xs[i] is not None and ys[i] is not None
    ]
    if not neighbours:
        return {"status": "missing"}
    vertex = xs[index], ys[index]
    if all(other == vertex for other in neighbours):
        return {"status": "unknown"}

    scales = {s["id"]: s for s in ir["scales"]}
    sx, sy = scales[layer["x_scale"]], scales[layer["y_scale"]]
    left, top, width, height = next(
        p["plot_mm"] for p in ir["layout"]["panels"] if p["view_id"] == view["id"]
    )

    def project(pair):
        return (
            left + fraction(pair[0], sx) * width,
            top + (1 - fraction(pair[1], sy)) * height,
        )

    x, y = project(vertex)
    right, bottom = left + width, top + height
    if not (
        sx["domain"][0] <= vertex[0] <= sx["domain"][1]
        and sy["domain"][0] <= vertex[1] <= sy["domain"][1]
    ):
        return _crossing((x, y), map(project, neighbours), [left, top, right, bottom])

    radius = mark["style"]["line_width_pt"] * PT_MM / 2
    edge = min(x - left, right - x, y - top, bottom - y) <= radius
    x0, y0 = max(left, x - 0.5), max(top, y - 0.5)
    return {
        "status": "partial" if edge else "inside",
        "box_mm": [
            round(v, 4)
            for v in (x0, y0, min(right, x + 0.5) - x0, min(bottom, y + 0.5) - y0)
        ],
        "center_mm": [round(x, 4), round(y, 4)],
    }
