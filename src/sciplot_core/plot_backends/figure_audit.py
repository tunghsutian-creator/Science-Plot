"""Exact source-array, scale binding and mark-geometry native evidence for IR v3."""

import math
from typing import Any

from sciplot_core.plot_backends.native_primitives import native_datasets, native_name
from sciplot_core.plot_backends.figure_marks import graph_path, scale_name, mark_path, mark_geometry
from sciplot_core.veusz_worker.numeric_evidence import dataset_evidence, scalar_grid_evidence


def _same(actual: Any, expected: Any) -> bool:
    if hasattr(actual, "tolist"):
        actual = actual.tolist()
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(_same(a, b) for a, b in zip(actual, expected, strict=True))
        )
    if isinstance(expected, float) and math.isnan(expected):
        return isinstance(actual, float) and math.isnan(actual)
    return bool(actual == expected)


def check_aspect(view, scales, width, height):
    ratio = view["aspect"]
    if ratio == "equal":
        dx, dy = (
            abs(b - a) for a, b in (scales[view["layers"][0][d + "_scale"]]["domain"] for d in "xy")
        )
        error = abs(width / dx - height / dy)
    else:
        error = abs(width / height - ratio)
    if min(width, height) <= 0 or not error < 1e-4:
        raise ValueError(f"Native equal_aspect mismatch for {view['id']}: {error}.")
    return dict(view_id=view["id"], aspect=ratio, width_mm=width, height_mm=height, error=error)


def check_coupled(loaded, graph, axis, scale):
    """Compare reloaded manual ticks and the independent native label providers."""
    from sciplot_core.current.coupled_axes import conversion

    model = conversion(scale, axis["coupled_x"])
    name = native_name("axis", axis["id"])
    widget = graph.getChild(name)
    expected = scale["domain"]
    if widget is None or any(
        widget.settings.get(k).get() != value
        for k, value in dict(
            min=expected[0],
            max=expected[1],
            lowerPosition=float(scale["direction"] == "descending"),
            upperPosition=float(scale["direction"] == "ascending"),
            log=scale["transform"] == "log",
            otherPosition=1.0,
            direction="horizontal",
            mode="labels",
        ).items()
    ):
        raise ValueError(f"Changed coupled_x axis {axis['id']}.")
    ticks = loaded.resolveSettingPath(widget, "MajorTicks/manualTicks").get()
    if not _same(ticks, axis["ticks"]):
        raise ValueError(f"Changed coupled_x ticks on {axis['id']}.")
    errors = []
    for i, x in enumerate(ticks):
        text = axis["tick_labels"][i]
        if axis.get("tick_labels_visible", True):
            node = graph.getChild(native_name("axis-label", f"{axis['id']}:{i}"))
            if (
                node is None
                or node.settings.get("xAxis").get() != name
                or not _same(node.settings.get("xData").get(), [x])
            ):
                raise ValueError(f"Displaced coupled_x label {axis['id']}:{i}.")
            actual = node.settings.get("labels").get()
            if actual != text:
                raise ValueError(f"Incorrect coupled_x label {axis['id']}:{i}.")
            text = actual
        value = float(text)
        error = abs(model.forward(x) - value) / (abs(value) or 1)
        if not error < 1e-4:
            raise ValueError(f"coupled_x conversion error on {axis['id']}:{i} = {error}.")
        errors.append(error)
    return dict(axis_id=axis["id"], ticks=len(ticks), max_relative_error=max(errors))


def scientific_audit(ir: dict[str, Any], loaded: Any) -> dict[str, Any]:
    from sciplot_core.foundation.json_hashing import canonical_json_sha256 as content_hash

    arrays = native_datasets(ir)
    grids = ir.get("scalar_grids", {})
    if grids:
        from sciplot_core.plot_backends.scalar_grid import native_tiles, scalar_nodes

    expected_grids = {
        name: (data, coords, grid["z_unit"])
        for mid, grid in grids.items()
        for name, data, coords in native_tiles(mid, grid)
    }
    if any("surface_binding" in v.get("coordinate", {}) for v in ir["views"]):
        from .surface import tables

        for name, data, coords, unit in tables(ir):
            expected_grids[name] = (data, coords, unit)
    if set(loaded.data) != set(arrays) | expected_grids.keys():
        raise ValueError("Managed Figure has undeclared or missing native datasets.")
    for name in arrays:
        dataset = loaded.data[name]
        if (type(dataset).__module__, type(dataset).__name__) != (
            "veusz.datasets.oned",
            "Dataset",
        ) or getattr(dataset, "linked", None) is not None:
            raise ValueError(
                "Managed Figure datasets must be plain numeric arrays without native expressions or links."
            )
        if any(getattr(dataset, field, None) is not None for field in ("serr", "nerr", "perr")):
            raise ValueError(
                "Managed Figure native datasets must not contain hidden uncertainty channels."
            )
    datasets = [
        dataset_evidence(loaded, dataset_name=name, expected_values=values, dimensions=1)
        for name, values in arrays.items()
    ]
    for name, (data, coords, unit) in expected_grids.items():
        evidence = scalar_grid_evidence(
            loaded,
            dataset_name=name,
            expected_z=data,
            expected_x_centres=coords["xcent"],
            expected_y_centres=coords.get("ycent"),
            expected_y_range=coords.get("yrange"),
        )
        datasets.append({**evidence, "unit": unit})
    scale_records = {item["id"]: item for item in ir["scales"]}
    layers = []
    assets = []
    aspects = []
    coupled = []
    for view in ir["views"]:
        if view.get("media"):
            from .media import audit

            assets.append(audit(ir, view, loaded))
        if "continuous" in view:
            from .scalar_grid import continuous_nodes

            for node in continuous_nodes(ir, view, graph_path(view["id"])):
                widget = loaded.resolveWidgetPath(None, node["path"])
                if widget.typename != node["type"] or any(
                    not _same(loaded.resolveSettingPath(widget, k).get(), v)
                    for k, v in node["settings"].items()
                ):
                    raise ValueError("The native colorbar no longer matches the physical field.")
        graph = loaded.resolveWidgetPath(None, graph_path(view["id"]))
        for scale_id in {
            layer[dimension + "_scale"] for layer in view["layers"] for dimension in ("x", "y")
        }:
            scale = scale_records[scale_id]
            axis = graph.getChild(scale_name(scale_id))
            domain = list(scale.get("native_domain", scale["domain"]))
            if scale["direction"] == "descending":
                domain.reverse()
            expected_axis = {
                "min": domain[0],
                "max": domain[1],
                "log": scale["transform"] == "log",
                "direction": "horizontal" if scale["dimension"] == "x" else "vertical",
            }
            if axis is None or any(
                not _same(axis.settings.get(key).get(), value)
                for key, value in expected_axis.items()
            ):
                raise ValueError(f"Managed Figure scale {scale_id} has changed native mapping.")
        for axis in view["axes"]:
            if "coupled_x" in axis:
                coupled.append(check_coupled(loaded, graph, axis, scale_records[axis["scale_id"]]))
        if "aspect" in view:

            def margin(side, graph=graph):
                value = graph.settings.get(side + "Margin").get()
                if not value.endswith("mm"):
                    raise ValueError("Expected native millimetre margins.")
                return float(value[:-2])

            bleed = next(p for p in ir["layout"]["panels"] if p["view_id"] == view["id"]).get(
                "bleed_mm", 0
            )
            aspects.append(
                check_aspect(
                    view,
                    scale_records,
                    ir["layout"]["width_mm"] - margin("left") - margin("right") - 2 * bleed,
                    ir["layout"]["height_mm"] - margin("top") - margin("bottom") - 2 * bleed,
                )
            )
        from .vector_path import uses_paths

        paths = None
        if uses_paths(view):
            from .vector_path import audit as path_audit

            paths = path_audit(ir, view, loaded)
        spatial = {}
        if view.get("coordinate", {}).get("kind") == "cartesian_3d":
            from .spatial import audit as spatial_audit

            spatial = spatial_audit(ir, view, loaded)
        for layer in view["layers"]:
            marks = []
            for mark in layer["marks"]:
                if paths is not None:
                    geometry = paths[mark["id"]]
                    marks.append(
                        dict(
                            id=mark["id"],
                            type=mark["type"],
                            native_primitive_count=len(geometry),
                            geometry_hash=content_hash(geometry),
                            geometry_checked=True,
                        )
                    )
                    continue
                if spatial:
                    marks.append(
                        dict(
                            id=mark["id"],
                            type=mark["type"],
                            native_primitive_count=1,
                            geometry_hash=spatial[mark["id"]],
                            geometry_checked=True,
                        )
                    )
                    continue
                base_path = mark_path(view["id"], layer["id"], mark["id"])
                if mark["type"] == "scalar_grid":
                    nodes = scalar_nodes(
                        ir,
                        view,
                        mark,
                        base_path,
                        x_axis=scale_name(layer["x_scale"]),
                        y_axis=scale_name(layer["y_scale"]),
                    )
                    for expected in nodes:
                        widget = loaded.resolveWidgetPath(None, expected["path"])
                        if widget.typename != expected["type"] or any(
                            not _same(loaded.resolveSettingPath(widget, key).get(), value)
                            for key, value in expected["settings"].items()
                        ):
                            raise ValueError(
                                f"Managed scalar grid {mark['id']} changed its image or bound colorbar settings."
                            )
                    marks.append(
                        {
                            "id": mark["id"],
                            "type": "scalar_grid",
                            "native_primitive_count": sum(n["type"] == "image" for n in nodes),
                            "geometry_hash": content_hash(nodes),
                            "geometry_checked": True,
                            "color_range": grids[mark["id"]]["color_range"],
                        }
                    )
                    continue
                base_name = native_name("mark", layer["id"] + "/" + mark["id"])
                geometry = mark_geometry(ir, view, layer, mark)
                if mark["type"] in {"polygon", "stick", "segment", "text"} or layer[
                    "mappings"
                ].keys() & {
                    "order",
                    "group_id",
                    "cycle_id",
                    "branch_id",
                }:
                    _check_primitives(ir, view, layer, mark, loaded, base_path)
                actual_nodes = [
                    child
                    for child in graph.children
                    if child.name == base_name or child.name.startswith(base_name + "_")
                ]
                if len(actual_nodes) != len(geometry):
                    raise ValueError(
                        f"Managed Figure mark {mark['id']} changed its scientific primitive count."
                    )
                for index, expected_geometry in enumerate(geometry):
                    widget = loaded.resolveWidgetPath(
                        None, base_path if index == 0 else f"{base_path}_{index}"
                    )
                    if mark["type"] == "boxplot" and widget.typename != (
                        "line" if index else "boxplot"
                    ):
                        raise ValueError(
                            f"Managed Figure mark {mark['id']} is not a native boxplot."
                        )
                    for key, value in {
                        "xAxis": scale_name(layer["x_scale"]),
                        "yAxis": scale_name(layer["y_scale"]),
                        **expected_geometry,
                    }.items():
                        if not _same(loaded.resolveSettingPath(widget, key).get(), value):
                            raise ValueError(
                                f"Managed Figure mark {mark['id']} changed scientific geometry channel {key}."
                            )
                marks.append(
                    {
                        "id": mark["id"],
                        "type": mark["type"],
                        "native_primitive_count": len(geometry),
                        "geometry_hash": content_hash(geometry),
                        "geometry_checked": True,
                    }
                )
            mappings = {
                channel: {
                    "column_id": column,
                    "values_hash": content_hash(
                        ir["datasets"][layer["dataset_id"]]["columns"][column]["values"]
                    ),
                }
                for channel, column in layer["mappings"].items()
            }
            layers.append(
                {
                    "id": layer["id"],
                    "view_id": view["id"],
                    "dataset_id": layer["dataset_id"],
                    "x_scale": layer["x_scale"],
                    "y_scale": layer["y_scale"],
                    "mappings": mappings,
                    "marks": marks,
                }
            )
    return {
        "kind": "sciplot_managed_native_audit",
        "status": "passed",
        "schema_version": 2,
        "scientific_hash": ir["scientific_hash"],
        "ir_hash": ir["ir_hash"],
        "datasets": datasets,
        **({"media": assets} if assets else {}),
        **({"equal_aspect": aspects} if aspects else {}),
        **({"coupled_axes": coupled} if coupled else {}),
        "layers": layers,
        "scales": list(scale_records.values()),
        "view_ids": [view["id"] for view in ir["views"]],
    }


def _check_primitives(ir, view, layer, mark, loaded, path):
    """Walk bound row indices independently from the geometry writer and native painter."""
    from sciplot_core.plot_backends.figure_marks import mark_nodes
    from sciplot_core.plot_grammar.mark_geometry import fraction

    for node in mark_nodes(ir, view, layer, mark):
        widget = loaded.resolveWidgetPath(None, node["path"])
        if widget.typename != node["type"] or any(
            not _same(loaded.resolveSettingPath(widget, k).get(), v)
            for k, v in node["settings"].items()
        ):
            raise ValueError(f"Changed native appearance for {mark['id']}.")
    if mark["type"] not in {"polygon", "stick", "segment", "line"} or "parts" in mark:
        return
    columns = ir["datasets"][layer["dataset_id"]]["columns"]
    data = {k: columns[v]["values"] for k, v in layer["mappings"].items()}
    if layer.get("half_density"):
        from sciplot_core.plot_grammar.boxplots import half_density

        data = half_density(columns)
    rows = list(zip(data["x"], data["y"], strict=True))

    def channel(i, name):
        target = loaded.resolveWidgetPath(None, path + (f"_{i}" if i else ""))
        return loaded.resolveSettingPath(target, name).get()

    def vertices(i, suffix="Pos"):
        return list(zip(channel(i, "x" + suffix), channel(i, "y" + suffix), strict=True))

    if mark["type"] == "stick":
        for i, (x, y) in enumerate(rows):
            if any(
                channel(i, key) != [expected]
                for key, expected in (
                    dict(xPos=mark["base"], xPos2=x, yPos=y, yPos2=y)
                    if mark.get("horizontal")
                    else dict(xPos=x, xPos2=x, yPos=mark["base"], yPos2=y)
                ).items()
            ):
                raise ValueError(f"Changed reference stick {mark['id']} at row {i}.")
        return
    if mark["type"] == "segment":
        frame = next(p["plot_mm"] for p in ir["layout"]["panels"] if p["view_id"] == view["id"])
        scales = {s["id"]: s for s in ir["scales"]}

        def mm(pt):
            return tuple(
                frame[i + 2] * fraction(pt[i], scales[layer[d + "_scale"]])
                for i, d in enumerate("xy")
            )

        cursor = 0
        for j, a in enumerate(rows):
            b = (
                tuple(
                    a[i] + data["d" + dim][j] * layer["vector_scale"] for i, dim in enumerate("xy")
                )
                if "dx" in data
                else (data["x_end"][j], data["y_end"][j])
            )
            if vertices(cursor) != [a] or vertices(cursor, "Pos2") != [b]:
                raise ValueError("Native segment differs from original endpoints.")
            cursor += 1
            if mark.get("paired") and a == b:
                continue
            for end, tip, tail in (("start", a, b), ("end", b, a)):
                if mark.get("arrow") not in (end, "both"):
                    continue
                t, p, q = vertices(cursor)
                u, v = mm(p), mm(q)
                center = tuple((x + y) / 2 for x, y in zip(u, v, strict=True))
                length = mark.get("head_length_mm", 1.8)
                if t != tip or not all(
                    math.isclose(actual, expected, abs_tol=1e-8)
                    for actual, expected in (
                        (math.dist(u, v), mark.get("head_width_mm", 1.2)),
                        (math.dist(center, mm(t)), length),
                        (math.dist(center, mm(tail)), math.dist(mm(tip), mm(tail)) - length),
                        (math.dist(mm(t), u), math.dist(mm(t), v)),
                    )
                ):
                    raise ValueError("Arrow differs from the declared physical dimensions.")
                cursor += 1
        return
    groups = {}
    for i in range(len(rows)):
        group = data["group_id"][i] if "group_id" in data else 0
        if data.keys() & {"cycle_id", "branch_id"}:
            if i == 0 or any(
                data[k][i] != data[k][i - 1] for k in ("cycle_id", "branch_id") if k in data
            ):
                start = i
            group = start
        ring = data["ring_id"][i] if "ring_id" in data else 0
        groups.setdefault(group, {}).setdefault(ring, []).append(i)
    cursor = 0
    for i, group in enumerate(groups.values()):
        expected = []
        for indices in group.values():
            if "order" in data:
                indices.sort(key=data["order"].__getitem__)
            ring = [rows[k] for k in indices]
            if mark["type"] == "line":
                run = []
                for p in [*ring, (None, None)]:
                    if None not in p:
                        run.append(p)
                    else:
                        if len(run) > 1:
                            if vertices(cursor, "Data") != run:
                                raise ValueError("Line run differs from bound rows.")
                            cursor += 1
                        run = []
                continue
            if ring[-1] == ring[0]:
                ring.pop()
            if "ring_id" in data and mark["style"]["border_width_pt"]:
                if vertices(len(groups) + cursor, "Data") != ring + ring[:1]:
                    raise ValueError("Ring stroke differs from bound vertices.")
                cursor += 1
            expected.extend(ring if len(group) == 1 else ring + ring[:1] + expected[:1])
        if mark["type"] == "polygon" and vertices(i) != expected:
            raise ValueError("Polygon differs from source group or ring order.")
