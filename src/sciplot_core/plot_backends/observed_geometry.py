"""Join selected source rows, lowered primitives and native painter evidence."""

from collections import defaultdict

from .line_targets import line_target
from .native_ink import Ink


def _target(ir, view, layer, mark, index, nodes, point):
    if mark["type"] == "line":
        return line_target(ir, view, layer, mark, index, nodes)
    if mark["type"] == "point":
        if point["status"] != "drawn":
            return dict(status=point["status"])
        x, y = point["center_mm"]
        r = point["radius_bound_mm"]
        return dict(
            status="inside", box_mm=[round(v, 4) for v in (x - r, y - r, 2 * r, 2 * r)]
        )
    from .area_targets import area_target

    return area_target(ir, view, layer, mark, index, nodes)


def observe_regions(ir, nodes, helper, dpi, watch, points):
    """Sample narrow regions only. No replay or image travels back to the model."""
    watched = [
        (view, layer)
        for view in ir["views"]
        for layer in view["layers"]
        if layer["id"] in watch and layer.get("visible", True)
    ]
    # Scalar grids are single-layer figures. Attach identities to local copies
    # of their image nodes without changing the scientific IR or paint order.
    grids = [
        m["id"]
        for _, layer in watched
        for m in layer["marks"]
        if m["type"] == "scalar_grid"
    ]
    if len(grids) == 1:
        nodes = [
            dict(node, semantic_id=grids[0]) if node["type"] == "image" else node
            for node in nodes
        ]
    ink = Ink(helper, nodes, dpi)
    by_mark = defaultdict(list)
    for node in nodes:
        if "semantic_id" in node:
            by_mark[node["semantic_id"]].append(node)
    result = {}
    for view, layer in watched:
        key = layer["id"]
        parts = result[key] = {}
        for mark in layer["marks"]:
            kind = mark["type"]
            if kind not in {
                "line",
                "point",
                "bar",
                "errorbar",
                "band",
                "boxplot",
                "scalar_grid",
            }:
                continue
            rows = parts.setdefault(kind, {})
            for i in watch[key]:
                if kind == "boxplot":
                    xs = ir["datasets"][layer["dataset_id"]]["columns"][
                        layer["mappings"]["x"]
                    ]["values"]
                    if i >= len(xs) or xs[i] != mark["position"]:
                        continue
                if str(i) in rows:
                    rows[str(i)] = {"status": "unknown"}
                    continue
                mid = mark["id"]
                data = _target(
                    ir, view, layer, mark, i, by_mark[mid], points[key][str(i)]
                )
                paths = data.pop("paths", None)
                if "box_mm" in data and (
                    data["status"] in ("inside", "partial") or "edge_mm" in data
                ):
                    evidence = ink.probe(mid, data["box_mm"], paths=paths)
                    data["ink"] = "indistinct" if evidence == "covered" else evidence
                rows[str(i)] = data
        for rows in parts.values():
            for i in watch[key]:
                rows.setdefault(str(i), {"status": "unknown"})
    return result
