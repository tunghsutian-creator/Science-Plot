"""Read-only, generation-bound pages of physical targets on a reviewed figure."""

from sciplot_core.current import figure
from sciplot_core.foundation.strict_json import encode_json_line
from sciplot_core.plot_grammar import spatial
from sciplot_core.plot_grammar.mark_geometry import coordinates, fraction
from .previews import panels


def _projection(fig):
    spec = fig["spec"]
    # The ordinary spectrum already has sealed domains. Do not reconstruct,
    # clip and hash every line segment just to read a window of vertices.
    if fig["rule_id"] == "ordinary_xy" and len(spec["views"]) == 1:
        view = spec["views"][0]
        if not ({"coordinate", "axis_break", "waterfall", "record_plot"} & view.keys()) and all(
            m["type"] in ("point", "line", "errorbar") and not layer.get("point_dodge")
            for layer in view["layers"]
            for m in layer["marks"]
        ):
            from sciplot_core.plot_grammar.compiler import point_frame

            layout = point_frame(spec, fig["datasets"])
            return dict(
                layout=layout, views=[view], scales=spec["scales"], datasets=fig["datasets"]
            )
    return figure.compile_plot(fig)


def _rect(box, cx, cy, w, h):
    x, y, width, height = box
    x0, x1 = max(x, cx - w / 2), min(x + width, cx + w / 2)
    y0, y1 = max(y, cy - h / 2), min(y + height, cy + h / 2)
    if x0 < x1 and y0 < y1:
        return [round(i, 5) for i in (x0, y0, x1, y1)]


def _stack(view):
    totals = {}
    for layer in view["layers"]:
        for mark in layer["marks"]:
            for part in mark.get("stack_rows", ()):
                totals[part["x"]] = part["tip"]
    return totals


def _cell(info, x, y):
    return not (
        (x > y and info["triangle"] == "lower")
        or (x < y and info["triangle"] == "upper")
        or (x == y and info["diagonal"] == "none")
    )


def _range(centers, project):
    from sciplot_core.plot_grammar.scalar_grids import scalar_grid_edges

    a, b = scalar_grid_edges(centers)
    edges = [a, *[(x + y) / 2 for x, y in zip(centers[:-1], centers[1:], strict=True)], b]
    return {c: (project(edges[i]), project(edges[i + 1])) for i, c in enumerate(centers)}


def _measurements(cols, index):
    values = {}
    for k in (
        "x",
        "y",
        "z",
        "color",
        "size",
        "x_low",
        "x_high",
        "y_low",
        "y_high",
        "x_err",
        "y_err",
    ):
        if k in cols:
            v = cols[k]["values"][index]
            if v is not None:
                values[{"x_err": "dx", "y_err": "dy"}.get(k, k)] = v
    if "y_end" in cols:
        a, b = values["y"], cols["y_end"]["values"][index]
        if b is not None:
            values.update(before=a, after=b, delta=b - a)
    return values


def _layer(ir, view, layer, ds, src, box, totals, camera, start, end):
    cols = ds["columns"]
    data = coordinates(ir, layer)
    scales = {s["id"]: s for s in ir["scales"]}
    sx, sy = (scales[layer[k + "_scale"]] for k in "xy")
    left, top, w, h = box

    def px(x):
        return left + w * fraction(x, sx)

    def py(y):
        return top + h * (1 - fraction(y, sy))

    table = ds["provenance"]["sources"][0]
    rows = table.get("rows")
    categories = src.get("categories")
    matrix = view.get("matrix_plot")
    bar = next((m for m in layer["marks"] if m["type"] == "bar"), None)
    grid = next((m["grid"] for m in layer["marks"] if m["type"] == "scalar_grid"), None)
    segments = {part["x"]: part for part in (bar or {}).get("stack_rows", ())}
    facets = {}
    if layer.get("facet"):
        from sciplot_core.plot_grammar.scalar_grids import profile_cells
        from sciplot_core.plot_layout.physical import facet_bounds, profile_window

        field = ir["scalar_grids"][layer["marks"][0]["id"]]
        for slot, (y, xs, _) in enumerate(profile_cells(field)):
            a, b = facet_bounds(slot, len(field["y_values"]), ir)
            lo, hi = profile_window(ir, xs, sx["domain"])
            start_mm, span = left + a * w, (b - a) * w

            def at(value, x0=start_mm, width=span):
                return x0 + width * fraction(value, sx)

            facets[y] = (
                _range(xs, at),
                at,
                [at(lo), top, at(hi) - at(lo), h],
                src["link"]["row_samples"][slot],
            )
    elif grid:
        horizontal = _range(grid["x_values"], px)
        vertical = _range(grid["y_values"], py)
    axes = {}
    radial = (
        [
            (axis, value)
            for axis, value in zip(
                src.get("link", {}).get("axes", ()), src.get("radar_values", ()), strict=True
            )
            if value is not None
        ]
        if "radar_values" in src
        else []
    )
    if not radial and not view.get("coordinate") and not matrix and "raw_y" not in src:
        for k, scale in zip("xy", (sx, sy), strict=True):
            if (
                scale["transform"] == "linear"
                and scale.get("quantity") != "category"
                and layer["mappings"][k] == k
            ):
                axes[k] = [scale.get("quantity") or scale["id"], scale.get("unit", "")]
    points = []
    for i in range(start, end):
        x, y = data["x"][i], data["y"][i]
        if x is None or y is None:
            continue
        values = _measurements(cols, i)
        if "raw_y" in src:
            values["y"] = src["raw_y"][i]
        rect = None
        if camera:
            cam, limits = camera
            pos = [
                spatial.fraction(view["coordinate"]["axes"][d], limits[d], values[d]) for d in "xyz"
            ]
            cx, cy = cam.screen(pos, box)
        elif matrix:
            if not _cell(matrix, x, y):
                continue
            names = matrix["variables"]
            step = min(w, h) / len(names)
            cx, cy = left + (x - 0.5) * step, top + (y - 0.5) * step
            rect = _rect(box, cx, cy, step, step)
            values.update(x=names[int(x) - 1], y=names[int(y) - 1], z=values.pop("color"))
        elif facets:
            cells, position, band, sid = facets[y]
            lft, rgt = cells[x]
            rect = _rect(band, (lft + rgt) / 2, top + h / 2, rgt - lft, h)
            if not rect:
                continue
            cx, cy = position(x), top + h / 2
            values["y"] = sid
        elif bar:
            flip = bar.get("horizontal")
            center, value, at, level = (y, x, py, px) if flip else (x, y, px, py)
            a, b = bar["baseline"], value
            if group := segments.get(center):
                a, b = group["base"], group["tip"]
                values["total"] = totals[center]
            if bar.get("span"):
                a, b = value, data["x_end" if flip else "y_end"][i]
                values.update(low=values.pop("before"), high=values.pop("after"))
            values["value"] = values["y"]
            half = bar["width_data"] / 2
            width = abs(at(center + half) - at(center - half))
            mid = (level(a) + level(b)) / 2
            length = abs(level(a) - level(b))
            rect = (
                _rect(box, mid, at(center), length, width)
                if flip
                else _rect(box, at(center), mid, width, length)
            )
            if not rect:
                continue
            cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
        else:
            cx, cy = px(x), py(y)
            if grid:
                if "z" not in values:
                    continue
                lft, rgt = horizontal[x]
                up, down = vertical[y]
                rect = _rect(box, (lft + rgt) / 2, (up + down) / 2, abs(rgt - lft), abs(down - up))
        if not rect and not (
            left - 1e-6 <= cx <= left + w + 1e-6 and top - 1e-6 <= cy <= top + h + 1e-6
        ):
            continue
        if categories and not matrix and 0 < round(values["x"]) <= len(categories):
            values["category"] = categories[round(values["x"]) - 1]
        j = i // len(src["matrix_columns"]) if src.get("matrix_columns") else i
        row = rows[j] if rows and j < len(rows) else j + 1
        if radial:
            axis, value = radial[i]
            row = rows[0]
            values = dict(axis=axis["name"], value=value, unit=axis["unit"])
        point = dict(x_mm=round(cx, 5), y_mm=round(cy, 5), row=row, **values)
        if rect:
            point["bounds"] = rect
        specimens = src.get("specimens", ())
        if specimen := specimens[i] if i < len(specimens) else src.get("specimen_id"):
            point["specimen"] = specimen
        points.append(point)
        if "before" in values and "x_end" in data and "y_end" in data:
            # Both ends of a dumbbell refer to the same frozen observation.
            ex, ey = px(data["x_end"][i]), py(data["y_end"][i])
            if left <= ex <= left + w and top <= ey <= top + h:
                points.append(dict(point, x_mm=round(ex, 5), y_mm=round(ey, 5), y=point["after"]))
    return dict(
        view=view["id"],
        layer=layer["id"],
        sample=src.get("sample_id") or src.get("sample") or layer["label"],
        axes=axes,
        points=points,
    )


def _record_targets(ir, view, layer, ds, src, start, end):
    """Use the renderer's actual ruler intersections and ribbon ports, without a Qt process."""
    import json
    from sciplot_core.plot_backends.record_plot import draw
    from sciplot_core.plot_grammar.record_plot import records

    panel = next(p for p in ir["layout"]["panels"] if p["view_id"] == view["id"])
    cfg = view["record_plot"]
    raw, _ = records(cfg, ds["columns"])
    rows = ds["provenance"]["sources"][0].get("rows")
    points = []
    for node in draw(ir, view, panel):
        if node.get("part") not in ("profile", "ribbon") or not start <= node["row"] < end:
            continue
        i = node["row"]
        row = rows[i] if rows else i + 1
        path = json.loads(node["settings"]["geometry"])["points"]
        if node["part"] == "profile":
            for (x, y), axis in zip(path, cfg["axes"], strict=True):
                points.append(
                    dict(
                        x_mm=round(x, 5),
                        y_mm=round(y, 5),
                        row=row,
                        category=raw["x"][i],
                        quantity=axis["name"],
                        unit=axis["unit"],
                        value=raw[axis["column"]][i],
                    )
                )
        else:
            # Opposite ports straddle the two vertical closing edges in the cubic path.
            mid = (len(path) - 1) // 2
            for a, b in ((0, -1), (mid - 1, mid + 2)):
                x, y = path[a]
                points.append(
                    dict(
                        x_mm=round(x, 5),
                        y_mm=round((y + path[b][1]) / 2, 5),
                        row=row,
                        source=raw["x"][i],
                        target=raw["target"][i],
                        value=raw["y"][i],
                    )
                )
    return dict(view=view["id"], layer=layer["id"], sample=src["sample"], axes={}, points=points)


def _page(fig, ir, offset, count):
    frames = {p["view_id"]: p["plot_mm"] for p in ir["layout"]["panels"]}
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    total = 0
    layers = []
    for view in ir["views"]:
        if "media" in view:
            continue
        coord = view.get("coordinate", {})
        camera = None
        if coord.get("kind") == "cartesian_3d":
            camera = (
                spatial.Camera(coord),
                spatial.domains(
                    coord, [fig["datasets"][layer["dataset_id"]] for layer in view["layers"]]
                ),
            )
        totals = _stack(view)
        for layer in view["layers"]:
            key = layer["dataset_id"]
            if key not in sources or layer.get("role") == "guide" or not layer.get("visible", True):
                continue
            ds = fig["datasets"][key]
            if not {"x", "y"} <= ds["columns"].keys():
                continue
            n = len(ds["columns"]["x"]["values"])
            start, end = max(0, offset - total), min(n, offset + count - total)
            total += n
            if start < end:
                src = sources[key]
                if "record_plot" in view:
                    layers.append(_record_targets(ir, view, layer, ds, src, start, end))
                    continue
                stats = fig.get("statistics", {}).get(src.get("statistic_id"), {})
                if "specimens" in stats:
                    src = dict(src, specimens=stats["specimens"])
                group = _layer(
                    ir,
                    view,
                    layer,
                    ds,
                    src,
                    frames[view["id"]],
                    totals,
                    camera,
                    start,
                    end,
                )
                if group["points"]:
                    layers.append(group)
    result = dict(
        width_mm=ir["layout"]["width_mm"], height_mm=ir["layout"]["height_mm"], layers=layers
    )
    if offset + count < total:
        result["next_offset"] = offset + count
    return result


def snapshot(fig, offset=0):
    if type(offset) is not int or offset < 0:
        raise ValueError("Expected a nonnegative point offset.")
    ir = _projection(fig)
    count = 512
    while count:
        result = _page(fig, ir, offset, count)
        if len(encode_json_line(result)) < 119000:
            return result
        count //= 2
    raise ValueError("Point label too long.")


def panel_points(study, name, expected=None, offset=0, proposal_id=None):
    with study.locked(readonly=True):
        if proposal_id is None:
            doc, generation = study.view_document(expected)
        else:
            doc, record = study.review_document(proposal_id, name, expected)
            generation = record["generation"]
        fig = panels(doc).get(name)
        if not fig:
            raise ValueError("Unknown panel.")
    return dict(snapshot(fig, offset), generation=generation)
