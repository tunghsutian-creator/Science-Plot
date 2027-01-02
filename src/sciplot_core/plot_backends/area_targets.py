"""Resolve area marks against the native plan at one original sample index.

Boxes describe a category, bands a vertical section, scalar grids a cell.
The returned region scopes a separate ink probe. Geometry alone says nothing
about occlusion, transparency or the number of contributing observations.
"""

from itertools import groupby
from math import isfinite

from sciplot_core.plot_grammar.mark_geometry import fraction
from sciplot_core.plot_grammar.scalar_grids import scalar_grid_edges
from .figure_marks import mark_nodes
from .scalar_grid import grid_dataset_name


def _row_nodes(ir, view, layer, mark, data, index, valid, nodes):
    # Native lowering emits a polygon optionally preceded by open contours,
    # or a stem followed by two physical caps. Gaps emit no widgets.
    # Lower just this row again to check every path and its settings without
    # building another full set of widgets or inferring identity by distance.
    columns = {col: {"values": [data[k][index]]} for k, col in layer["mappings"].items()}
    row = dict(ir, datasets={layer["dataset_id"]: {"columns": columns}})
    expected = mark_nodes(row, view, layer, mark)
    count = len(expected)
    variable = (
        mark["type"] == "bar"
        or mark["type"] == "errorbar"
        and any(n["type"] == "polygon" for n in nodes)
    )
    if not variable and len(nodes) == count * sum(valid):
        start = count * sum(valid[:index])
    else:
        # Zero stack segments and clipped contrast strokes vary in count per row.
        if mark["type"] not in {"bar", "errorbar"} or mark_nodes(ir, view, layer, mark) != nodes:
            raise ValueError("Incomplete native mark.")
        for k, col in layer["mappings"].items():
            columns[col]["values"] = data[k][:index]
        start = len(mark_nodes(row, view, layer, mark)) if index else 0
    selected = nodes[start : start + count]
    base = expected[0]["path"]
    for offset, node in enumerate(expected, start):
        node["path"] = f"{base}_{offset}" if offset else base
    if expected != selected:
        raise ValueError("Unmatched native row.")
    return selected


def _cell(values, value):
    i = values.index(value)
    low, high = scalar_grid_edges(values)
    return (
        (values[i - 1] + value) / 2 if i else low,
        (values[i + 1] + value) / 2 if i + 1 < len(values) else high,
    )


def _pieces(ir, view, layer, mark, data, i, nodes, fx, fy):
    """Axis-aligned pieces in native relative coordinates, bottom left origin."""
    kind = mark["type"]
    roles = {
        "bar": ("x", "y"),
        "errorbar": ("x", "y", "y_low", "y_high"),
        "band": ("x", "y_low", "y_high"),
        "boxplot": ("x",),
        "scalar_grid": ("x", "y", "z"),
    }[kind]
    if "x_low" in data:
        roles = ("x", "y", "x_low", "x_high")
    if any(data[k][i] is None for k in roles):
        return None
    x = data["x"][i]
    if kind in {"bar", "errorbar", "band"}:
        valid = [None not in row for row in zip(*(data[k] for k in roles), strict=True)]
    if kind in {"bar", "errorbar"}:
        selected = _row_nodes(ir, view, layer, mark, data, i, valid, nodes)
        if kind == "bar":
            # The stroke is inside the requested bounds, so probe its full
            # visible extent rather than just the inset fill polygon.
            from sciplot_core.plot_grammar.stacked_bars import segment_at

            half = mark["width_data"] / 2
            segment = segment_at(mark, x)
            base = segment["base"] if segment else mark["baseline"]
            tip = segment["tip"] if segment else data["y"][i]
            return selected, [(fx(x - half), fy(base), fx(x + half), fy(tip))]
        pieces = []
        for node in selected:
            if node["type"] == "polygon":
                continue  # Contrast paint lies inside its original stroke.
            s = node["settings"]
            x1, y1, x2, y2 = (s[k][0] for k in ("xPos", "yPos", "xPos2", "yPos2"))
            if s["positioning"] == "axes":
                x1, y1, x2, y2 = fx(x1), fy(y1), fx(x2), fy(y2)
            pieces.append((x1, y1, x2, y2))
        return selected, pieces

    if kind == "band":
        # A band is one native polygon per contiguous run of at least two.
        slot = 0
        for present, run in groupby(range(len(valid)), key=valid.__getitem__):
            indices = list(run)
            if not present or len(indices) < 2:
                continue
            if indices[0] <= i <= indices[-1]:
                s = nodes[slot]["settings"]
                offset = i - indices[0]
                if "x_low" in data:
                    low, high = s["xPos"][offset], s["xPos"][-offset - 1]
                    y = data["y"][i]
                    if (
                        len(s["yPos"]) != 2 * len(indices)
                        or s["yPos"][offset] != y
                        or s["yPos"][-offset - 1] != y
                        or (low, high) != (data["x_low"][i], data["x_high"][i])
                    ):
                        raise ValueError("Unmatched vertical band run.")
                    return [nodes[slot]], [(fx(low), fy(y), fx(high), fy(y))]
                low, high = s["yPos"][offset], s["yPos"][-offset - 1]
                if (
                    len(s["xPos"]) != 2 * len(indices)
                    or s["xPos"][offset] != x
                    or s["xPos"][-offset - 1] != x
                    or (low, high) != (data["y_low"][i], data["y_high"][i])
                ):
                    raise ValueError("Unmatched band run.")
                return [nodes[slot]], [(fx(x), fy(low), fx(x), fy(high))]
            slot += 1
        return None

    if kind == "scalar_grid":
        y = data["y"][i]
        key = mark["id"]
        grid = ir["scalar_grids"][key]
        xs, ys = grid["x_values"], grid["y_values"]
        row = ys.index(y)
        zs = grid["z_values"][row]
        if zs[xs.index(x)] != data["z"][i]:
            raise ValueError("Unmatched grid value.")
        if grid.get("profile_rows"):
            key = f"{key}:{row}"
            xs = [a for a, z in zip(xs, zs, strict=True) if z is not None]
            low, high = y - 0.5, y + 0.5
        else:
            low, high = _cell(ys, y)
        left, right = _cell(xs, x)
        name = grid_dataset_name(key)
        (tile,) = (n for n in nodes if n["settings"].get("data") == name)
        if layer.get("facet"):
            from sciplot_core.plot_layout.physical import facet_bounds, profile_window

            a, b = facet_bounds(row, len(ys), ir)
            lo, hi = profile_window(ir, xs, ir["scales"][0]["domain"])
            left, right = max(lo, left), min(hi, right)
            if left >= right:
                return None
            return [tile], [(a + (b - a) * fx(left), 0.0, a + (b - a) * fx(right), 1.0)]
        return [tile], [(fx(left), fy(low), fx(right), fy(high))]

    if nodes != mark_nodes(ir, view, layer, mark):
        raise ValueError("Unmatched native box or whiskers.")
    (box,) = (node for node in nodes if node["type"] == "boxplot")
    s = box["settings"]
    if x != s["posn"][0]:
        return None
    cx = fx(x)
    # A single vertical native box has a slot of half the plot width.
    half = s["fillfraction"] / 4
    q1, q3, lo, hi = (fy(s[k][0]) for k in ("boxmin", "boxmax", "whiskermin", "whiskermax"))
    return nodes, [
        (cx - half, q1, cx + half, q3),
        (cx, lo, cx, q1),
        (cx, q3, cx, hi),
        (cx - half, fy(s["median"][0]), cx + half, fy(s["median"][0])),
        *((cx - half / 2, v, cx + half / 2, v) for v in (lo, hi)),
    ]


def _target(selected, pieces, plot, kind):
    # Clip parts separately. An offscreen stem can leave one cap visible.
    seen = []
    partial = False
    for x, y, u, v in pieces:
        if not all(map(isfinite, (x, y, u, v))):
            raise ValueError("Nonfinite projection.")
        xmin, xmax = sorted((x, u))
        ymin, ymax = sorted((y, v))
        partial |= xmin < 0 or ymin < 0 or xmax > 1 or ymax > 1
        xmin, ymin, xmax, ymax = max(0, xmin), max(0, ymin), min(1, xmax), min(1, ymax)
        if (
            xmin <= xmax
            and ymin <= ymax
            and (kind != "scalar_grid" or (xmin < xmax and ymin < ymax))
        ):
            seen.append((xmin, ymin, xmax, ymax))
    if not seen:
        return {"status": "clipped"}
    left, bottom, right, top = zip(*seen, strict=True)
    px, py, w, h = plot
    x1, x2 = min(left) * w, max(right) * w
    y1, y2 = (1 - max(top)) * h, (1 - min(bottom)) * h
    # A section or clipped stem alone has no area. Probe a narrow strip.
    if x1 == x2:
        x1, x2 = max(0, x1 - 0.15), min(w, x2 + 0.15)
    if y1 == y2:
        y1, y2 = max(0, y1 - 0.15), min(h, y2 + 0.15)
    box = [round(v, 4) for v in (px + x1, py + y1, x2 - x1, y2 - y1)]
    if min(box[2:]) <= 0:
        return {"status": "unknown"}
    return {
        "status": "partial" if partial else "inside",
        "box_mm": box,
        "paths": [n["path"] for n in selected],
    }


def area_target(ir, view, layer, mark, index, nodes):
    """Resolve one zero-based source row, failing closed on unmatched plans."""
    try:
        columns = ir["datasets"][layer["dataset_id"]]["columns"]
        data = {k: columns[col]["values"] for k, col in layer["mappings"].items()}
        if type(index) is not int or not 0 <= index < len(data["x"]):
            return {"status": "unknown"}
        scales = {s["id"]: s for s in ir["scales"]}
        plot = next(p["plot_mm"] for p in ir["layout"]["panels"] if p["view_id"] == view["id"])
        parts = _pieces(
            ir,
            view,
            layer,
            mark,
            data,
            index,
            nodes,
            lambda x: fraction(x, scales[layer["x_scale"]]),
            lambda y: fraction(y, scales[layer["y_scale"]]),
        )
        if parts is None:
            return {"status": "missing"}
        return _target(*parts, plot, mark["type"])
    except (
        IndexError,
        KeyError,
        TypeError,
        ValueError,
        StopIteration,
        ArithmeticError,
    ):
        return {"status": "unknown"}
