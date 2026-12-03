"""Read-only hit testing on the paint snapshot of an exact native figure."""
from math import isfinite
from typing import Any

import numpy as np
from PyQt6.QtCore import QPointF

from sciplot_core.plot_backends.figure_marks import coordinates, graph_path, mark_nodes, scale_name
from sciplot_core.plot_backends.scalar_grid import grid_dataset_name
from sciplot_core.plot_grammar.mark_geometry import mark_data_geometry, visible_mark


def _slot(edges, value):
    # A hit exactly on a shared edge does not claim either physical cell.
    return next((i for i, (a, b) in enumerate(zip(edges, edges[1:], strict=False))
                 if min(a, b) < value < max(a, b)), None)


def native_hits(viewer: Any, ir: dict[str, Any], position: Any) -> list[dict[str, Any]]:
    """Resolve a viewport position to one represented glyph or scalar cell.

    Axes, reversal, zoom, and cell edges come from Veusz's painted scene.
    The returned index is the paired dataset index, not a file row.
    """
    helper = viewer.painthelper
    if helper is None:
        return []
    inverse, ok = viewer.viewportTransform().inverted()
    if not ok:
        return []
    position = QPointF(position)
    scene = inverse.map(position)
    px, py = scene.x() / helper.cgscale, scene.y() / helper.cgscale
    native = viewer.document
    hits = []
    for view in ir["views"]:
        graph = graph_path(view["id"])
        for layer in view["layers"]:
            if not layer.get("visible", True) or layer["role"] != "measurement":
                continue
            paint = []
            try:
                bounds = helper.widgetBounds(native.resolveWidgetPath(None, graph))
                for dimension in ("x", "y"):
                    axis = native.resolveWidgetPath(None, graph + "/" + scale_name(layer[dimension + "_scale"]))
                    paint.append((axis, bounds))
            except (LookupError, ValueError):
                continue
            (x_axis, xb), (y_axis, yb) = paint
            if not (xb[0] <= px <= xb[2] and yb[1] <= py <= yb[3]):
                continue
            def xplot(values, x_axis=x_axis, xb=xb):
                return x_axis.dataToPlotterCoords(xb, np.asarray(values, dtype=float))
            def yplot(values, y_axis=y_axis, yb=yb):
                return y_axis.dataToPlotterCoords(yb, np.asarray(values, dtype=float))

            for mark in layer["marks"]:
                kind = mark["type"]
                display = ir.get("display_curves", {}).get(mark["id"])
                if kind == "line" and (any(item["type"] == "point" for item in layer["marks"])
                                       or "interpolation" in mark or (display is not None and "stack_input_hash" not in display)):
                    continue
                if kind not in {"point", "line", "bar", "scalar_grid"}:
                    continue
                nodes = mark_nodes(ir, view, layer, mark)
                identity = {"view_id": view["id"], "layer_id": layer["id"], "mark_id": mark["id"], "family": {"point": "curve", "line": "curve", "bar": "replicate", "scalar_grid": "scalar"}[kind]}
                def painted(node):
                    try:
                        return (native.resolveWidgetPath(None, node["path"]), 0) in helper.states
                    except (LookupError, ValueError):
                        return False

                if kind == "scalar_grid":
                    if not any(node["type"] == "image" and painted(node) for node in nodes):
                        continue
                    grid = native.data[grid_dataset_name(mark["id"])]
                    xe, ye = grid.getPixelEdges(xplot, yplot)
                    row, column = _slot(ye, py), _slot(xe, px)
                    if row is not None and column is not None:
                        hits.append({**identity, "row": row, "column": column})
                    continue
                data = display["curve"] if kind == "line" and display else coordinates(ir, layer)
                if not visible_mark(kind, {"marker_opacity": 1, **mark["style"]}):
                    continue
                indices = [i for i, (x, y) in enumerate(zip(data["x"], data["y"], strict=True))
                           if x is not None and y is not None]
                if kind in {"point", "line"}:
                    if not nodes or not painted(nodes[0]):
                        continue
                    parts = mark_data_geometry(data, mark if kind == "point" else {**mark, "type": "point"})
                    drawn = ([i for i, p in enumerate(parts) if p.run_index > 0 or
                             (i + 1 < len(parts) and parts[i + 1].run_index == 1)]
                             if kind == "line" else range(len(parts)))
                    xs, ys = zip(*(part.points[0] for part in parts), strict=True) if parts else ((), ())
                    stride = nodes[0]["settings"].get("thinfactor", 1)
                    for i, (index, part, x, y) in enumerate(zip(indices, parts, xplot(xs), yplot(ys), strict=True)):
                        if (i in drawn and part.run_index % stride == 0 and isfinite(x) and isfinite(y)
                                and xb[0] <= x <= xb[2] and yb[1] <= y <= yb[3]):
                            at = viewer.viewportTransform().map(QPointF(x * helper.cgscale, y * helper.cgscale))
                            if (position.x() - at.x()) ** 2 + (position.y() - at.y()) ** 2 <= 6 ** 2:
                                hits.append({**identity, "index": index})
                elif len(indices) == 1 and round((1 - mark["style"]["fill_opacity"]) * 100) < 100:
                    # Each filled polygon is ordered by its paired source index.
                    polygons = (node for node in nodes if node["type"] == "polygon")
                    for _, node in zip(indices, polygons, strict=True):
                        if not painted(node):
                            continue
                        x, y = xplot(node["settings"]["xPos"]), yplot(node["settings"]["yPos"])
                        if min(x) < px < max(x) and min(y) < py < max(y):
                            hits.append(identity)
    return hits
