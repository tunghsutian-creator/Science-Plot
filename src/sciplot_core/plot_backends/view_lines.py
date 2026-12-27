"""Draw grid and zoom guides in final page millimetres, separate from observations."""

from itertools import pairwise
from sciplot_core.foundation.rectangle_geometry import segment_box_distance
from sciplot_core.plot_layout.decorations import PT_MM
from .figure_marks import graph_path, fraction, line_settings
from .native_primitives import native_name


def connectors(box, inset):
    """Parallel ordering on opposite facing edges guarantees disjoint open segments."""
    left, t, r, b = box
    x, y, w, h = inset
    u, v = x + w, y + h
    choices = [
        (x - r, ((r, t), (x, y)), ((r, b), (x, v))),
        (left - u, ((left, t), (u, y)), ((left, b), (u, v))),
        (y - b, ((left, b), (x, y)), ((r, b), (u, y))),
        (t - v, ((left, t), (x, v)), ((r, t), (u, v))),
    ]
    gap, first, second = max(choices, key=lambda row: row[0])
    if gap <= 0:
        raise ValueError("Place the zoom inset outside its selected data window.")
    return first, second


def stroke(path, role, owner, target, a, b, width):
    return dict(
        type="line",
        path=path,
        role=role,
        view_id=owner,
        line_target=target,
        settings={
            "positioning": "relative",
            "mode": "point-to-point",
            "xPos": [a[0]],
            "yPos": [1 - a[1]],
            "xPos2": [b[0]],
            "yPos2": [1 - b[1]],
            **line_settings(
                dict(
                    line_color="#D5D8DB" if role == "grid" else "#56565A",
                    line_style="dashed",
                    line_width_pt=width,
                )
            ),
        },
    )


def ornaments(ir, view, panel, graphs, foreground):
    scales = {s["id"]: s for s in ir["scales"]}
    key = view["id"]
    for axis in view["axes"]:
        if not axis.get("grid_lines") or not axis["visible"]:
            continue
        scale = scales[axis["scale_id"]]
        for i, tick in enumerate(axis["ticks"]):
            value = fraction(tick, scale)
            if not 0 < value < 1:
                continue
            a, b = (
                ((value, 0), (value, 1))
                if scale["dimension"] == "x"
                else ((0, 1 - value), (1, 1 - value))
            )
            path = graph_path(key) + "/" + native_name("grid", axis["id"] + ":" + str(i))
            graphs.append(stroke(path, "grid", key, key, a, b, 0.35))
    if "callout" not in view:
        return
    layout = ir["layout"]
    parent = panel["parent_view"]
    main = next(v for v in ir["views"] if v["id"] == parent)
    x, y, w, h = next(p["plot_mm"] for p in layout["panels"] if p["view_id"] == parent)

    def limits(d):
        scale = scales[main["axes"][d]["scale_id"]]
        domain = scales[view["axes"][d]["scale_id"]]["domain"]
        a, b = sorted(fraction(z, scale) for z in domain)
        if not 0 <= a < b <= 1:
            raise ValueError("zoom.callout must lie inside the parent domain.")
        return a, b

    left, right = (x + w * t for t in limits(0))
    bottom, top = (y + h * (1 - t) for t in limits(1))
    vertices = [(left, top), (right, top), (right, bottom), (left, bottom), (left, top)]
    lines = list(pairwise(vertices))
    if view["callout"] == "corners":
        lines.extend(connectors((left, top, right, bottom), panel["cell_mm"]))

    def page(point):
        return point[0] / layout["width_mm"], point[1] / layout["height_mm"]

    for i, (a, b) in enumerate(lines):
        size = 0.55 if i < 4 else 0.5
        node = stroke(
            "/page1/" + native_name("zoom", key + ":" + str(i)),
            "zoom_callout",
            parent,
            key,
            page(a),
            page(b),
            size,
        )
        node["callout_mm"] = (a, b, size * PT_MM / 2)
        foreground.append(node)


def audit(nodes, observations, report, ink):
    pairs = []
    for node in nodes:
        if "callout_mm" not in node:
            continue
        a, b, radius = node["callout_mm"]
        owner = node["view_id"]
        for label in observations:
            if label.get("view_id") != owner:
                continue
            x, y, w, h = label["bounds_mm"]
            gap = segment_box_distance(a, b, [x, y, x + w, y + h]) - radius
            threshold = ink[owner].gap
            row = dict(
                semantic_id=node["line_target"],
                other_id=label["semantic_id"],
                gap_mm=round(gap, 6),
                threshold_mm=threshold,
                deficit_mm=round(max(0, threshold - gap), 6),
            )
            pairs.append(row)
            if gap < threshold:
                report["hard"].append(dict(code="zoom_callout_clearance", **row))
                report["status"] = "failed"
    report["measurement"]["zoom_callout_clearance"] = pairs
    report["checks"].append("zoom_callout_clearance")
