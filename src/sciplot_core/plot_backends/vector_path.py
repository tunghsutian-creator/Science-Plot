"""Physical page paths serialized as individual, semantically addressable native widgets."""

import json
from collections import defaultdict
from .figure_marks import graph_path, scale_name
from .native_primitives import native_name


def uses_paths(view):
    return (
        "record_plot" in view
        or "matrix_plot" in view
        or "pathway" in view
        or "radial_scaling" in view.get("coordinate", {})
    )


def nodes(ir, view, panel):
    if "record_plot" in view:
        from .record_plot import draw as draw_records

        return draw_records(ir, view, panel)
    if "matrix_plot" in view:
        from .matrix_plot import draw as draw_cells

        return draw_cells(ir, view, panel)
    if "radial_scaling" in view.get("coordinate", {}):
        from .rose import draw as draw_rose

        return draw_rose(ir, view, panel)
    from .pathway import draw

    return draw(ir, view, panel["plot_mm"])


def path(
    view, layer, part, row, points, *, ink, width=0, fill=None, opacity=1, dash=False, cubic=False
):
    mark = layer["marks"][0]["id"]
    ident = f"{mark}:{part}:{row}"
    spec = dict(
        points=points, width=width, ink=ink, fill=fill, opacity=opacity, dash=dash, cubic=cubic
    )
    return dict(
        type="scipath",
        path=graph_path(view["id"]) + "/" + native_name("part", ident),
        view_id=view["id"],
        mark_id=mark,
        semantic_id=mark,
        part=part,
        row=row,
        settings=dict(
            xAxis=scale_name(layer["x_scale"]),
            yAxis=scale_name(layer["y_scale"]),
            geometry=json.dumps(spec, allow_nan=False, separators=(",", ":")),
        ),
    )


def audit(ir, view, loaded):
    panel = next(p for p in ir["layout"]["panels"] if p["view_id"] == view["id"])
    expected = defaultdict(list)
    for node in nodes(ir, view, panel):
        if node["type"] != "scipath":
            continue
        obj = loaded.resolveWidgetPath(None, node["path"])
        if obj.typename != "scipath" or any(
            loaded.resolveSettingPath(obj, k).get() != v for k, v in node["settings"].items()
        ):
            raise ValueError("Native path no longer matches its bound scientific operands.")
        expected[node["mark_id"]].append(node["settings"])
    return expected


def outline(spec):
    """Only for conservative collision testing. Export always uses the native cubics."""
    points = spec["points"]
    if not spec["cubic"]:
        return points
    result = [points[0]]
    for i in range(0, len(points) - 1, 3):
        for j in range(1, 49):
            t = j / 48
            u = 1 - t
            result.append(
                tuple(
                    u**3 * a + 3 * u * u * t * b + 3 * u * t * t * c + t**3 * d
                    for a, b, c, d in zip(*points[i : i + 4], strict=True)
                )
            )
    return result


def verify_captions(nodes, observations, result):
    """Promote native overlaps of required scientific labels to hard failures."""
    from sciplot_core.plot_layout.publication import _rectangle_gap

    ids = {n["semantic_id"] for n in nodes if "avoid_mm" in n}
    for i, item in enumerate(observations):
        if item["semantic_id"] not in ids:
            continue
        for j, other in enumerate(observations):
            if j == i or (j < i and other["semantic_id"] in ids):
                continue
            if _rectangle_gap(item["bounds_mm"], other["bounds_mm"]) < -0.001:
                result["hard"].append(
                    dict(
                        code="caption_overlap",
                        semantic_id=item["semantic_id"],
                        other_id=other["semantic_id"],
                    )
                )
    for issue in result["soft"]:
        if issue["code"] == "text_data_collision" and issue["semantic_id"] in ids:
            result["hard"].append(issue)
    result["checks"].append("scientific_captions")
    if result["hard"]:
        result["status"] = "failed"
