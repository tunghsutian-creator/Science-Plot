"""Bind arbitrary ordered mark families to the standard source and figure model."""

from sciplot_core.rendering_contract.projection import validate_polygon_opacity
from sciplot_core.plot_grammar.views import layers as all_layers
from copy import deepcopy
from uuid import uuid4
from sciplot_core.plot_grammar.authoring import single_view_figure, view_legend
from .prepare import COLUMNS, only_keys, measurements, archive_script
from .figure import _figure_axes, _series_layers, _finish_figure, marks

BINDINGS = COLUMNS - {"series_role", "z", "z_unit"}
DATA = {"polygon", "contour", "line", "scatter", "errorbar", "band", "bar", "box", "fit"}
DECORATIONS = {
    "bracket": {"x1", "x2", "text", "y", "tip_mm", "derived"},
    "region": {"axis", "range"},
    "rule": {"axis", "value"},
    "annotation": {"text", "at", "arrow_to"},
}


def build_composite(req, doc, cache, contract, rule):
    mode = req.get("coordinate", "cartesian")
    if mode not in ("cartesian", "ternary", "polar"):
        raise ValueError("Unknown coordinate system.")
    dims = {"cartesian": (), "polar": ("theta", "r"), "ternary": ("a", "b", "c")}[mode]
    layouts = {"stack", "inset", "axis_break", "waterfall"} & req.keys()
    only_keys(
        req,
        BINDINGS
        | {
            "coordinate",
            *dims,
            *({"polar"} if mode == "polar" else set()),
            *({"labels", "label_orientation"} if mode == "ternary" else set()),
            "rule_id",
            "name",
            "layers",
            "script",
            "legend",
            "legend_columns",
            "panel_size",
            "container",
            "axis_layout",
            "x_scale",
            "y_scale",
            "x_label",
            "y_label",
        }
        | layouts,
    )
    if len(layouts) > 1:
        raise ValueError(
            "Give each layout an explicit owner in views. Use stack on the figure, axis_break on a view, and placement.parent_view on each inset."
        )
    plan = {k: deepcopy(req[k]) for k in layouts}
    if "axis_break" in plan and plan["axis_break"]["axis"] not in {"x", "y"}:
        raise ValueError("Choose x or y.")
    if dims:
        if layouts or any(req.get(k, "linear") != "linear" for k in ("x_scale", "y_scale")):
            raise ValueError("Polar and ternary coordinates require a single linear frame.")
        plan["coordinate"] = mode
        if mode == "polar":
            options = req.get("polar", {})
            only_keys(options, {"unit", "radius", "origin_deg", "clockwise"})
            if (
                options.get("unit", "deg") not in ("deg", "rad")
                or type(options.get("clockwise", False)) is not bool
            ):
                raise ValueError("Use deg/rad and a boolean clockwise flag.")
            plan["polar"] = options
    plan["decorations"] = []
    inputs = []
    bindings = {}
    definitions = []
    for layer in req["layers"]:
        kind = layer["type"]
        if (
            dims
            and kind not in ("line", "scatter", "polygon")
            and not (mode == "ternary" and kind == "contour")
        ):
            raise ValueError(f"{mode} does not support {kind}.")
        if kind in DECORATIONS:
            only_keys(layer, DECORATIONS[kind] | {"type"})
            plan["decorations"].append(deepcopy(layer))
            continue
        if kind not in DATA:
            raise ValueError(f"Unknown layer type: {kind}")
        extras = {
            "box": {"boxes"},
            "polygon": {"group", "opacity"},
            "contour": {"z", "levels", "z_label", "triangles", "color_range"},
        }
        if kind == "line" and dims:
            extras["line"] = {"closed"}
        only_keys(layer, BINDINGS | {"type", "derived", *dims} | extras.get(kind, set()))
        sid = layer.get("binding_id", f"source:{len(inputs)}")
        if not isinstance(sid, str) or not sid or sid in bindings:
            raise ValueError("Use a distinct binding_id on each input layer.")
        channels = {k: layer[k] for k in ("z", "group") if k in layer}
        if mode == "ternary":
            if kind == "contour" and not layer.get("triangles"):
                raise ValueError("Declare ternary contour triangles explicitly.")
            channels["c"] = layer.get("c", req.get("c"))
        if layer.get("closed"):
            plan.setdefault("closed", []).append(sid)
        if kind in ("polygon", "contour"):
            path = {"type": kind}
            if kind == "contour":
                if "z" not in layer or "field" in plan or layouts:
                    raise ValueError("Use a single z field in a single view.")
                plan["field"] = sid
                path.update(
                    {
                        k: layer[k]
                        for k in ("levels", "z_label", "triangles", "color_range")
                        if k in layer
                    }
                )
            else:
                if "opacity" in layer:
                    validate_polygon_opacity(layer["opacity"], contract)
                    path["opacity"] = layer["opacity"]
                if ("low" in layer or "high" in layer) and not ("y" in layer or "y" in req):
                    if not {"low", "high"} <= layer.keys():
                        raise ValueError("Specify both envelope limits.")
                    path["envelope"] = True
                    channels["upper"] = layer["high"]
            plan.setdefault("paths", {})[sid] = path
        row = {k: v for k, v in layer.items() if k in BINDINGS}
        if dims:
            if any(k in req or k in layer for k in ("x", "y", "low", "high")) or any(
                layer.get(d, req.get(d)) is None for d in dims
            ):
                raise ValueError(f"Bind {dims} directly.")
            row.update(
                {
                    role: layer.get(dim, req.get(dim))
                    for role, dim in zip("xy", dims[:2], strict=True)
                }
            )
        if "upper" in channels:
            row["y"] = row.pop("low")
            row.pop("high")
        row["binding_id"] = sid
        bindings[sid] = (kind, channels)
        if kind == "fit":
            row["series_role"] = "fit"
        inputs.append(row)
        definitions.append(dict(layer, binding_id=sid))
    if not inputs:
        raise ValueError("A composite needs data layers.")
    query = {
        k: v
        for k, v in req.items()
        if k
        not in layouts | {"layers", "coordinate", "polar", "labels", "label_orientation", *dims}
    }
    query.update(series=inputs, x_quantity="abscissa", y_quantity="ordinate")
    name = "composite_plot"
    stack = plan.get("stack")
    independent = {"x": "y", "y": "x"}[stack["share"]] if stack else None
    data, records, coords, _ = measurements(
        query, name, rule, cache, independent=independent, layers=bindings
    )
    if stack:
        from .contracts import _check_axis
        from sciplot_core.rendering_contract.quantities import unit_suffix

        facets = stack["facets"]
        for facet in facets:
            facet["layers"] = _binding_ids(facet["layers"], definitions)
        if len(facets) < 2 or sorted(j for f in facets for j in f["layers"]) != sorted(bindings):
            raise ValueError("Partition all data bindings into disjoint facets.")
        for facet in facets:
            cols = [data[j]["columns"][independent] for j in facet["layers"]]
            if len({col["unit"] for col in cols}) != 1:
                raise ValueError("A facet requires consistent units.")
            unit = cols[0]["unit"]
            label = facet.get("label", query.get(independent + "_label", cols[0]["label"]))
            from sciplot_core.rendering_contract.quantities import header

            if not header(label)[1]:
                label += unit_suffix(unit)
            _check_axis(
                name,
                dict(unit=unit, quantity=coords[independent]["quantity"], dimension=independent),
                dict(id=independent, label=label),
            )
            facet.update(label=label, unit=unit)
        # The parent frame has no common scientific unit along the partition.
        coords[independent].update(unit="", label=independent.upper(), label_runs=None)
    dependencies(plan, definitions, data)
    columns = [
        {k: c for k, c in ds["columns"].items() if k not in {"z", "group", "upper", "c"}}
        for ds in data.values()
    ]
    categories = []
    for d in definitions:
        if d["type"] == "box":
            coords["x"].update(quantity="category", label=req.get("x_label", "Sample"))
            labels = [str(i) for i in range(1, len(d["boxes"]) + 1)]
            if set(labels) != d["boxes"].keys() or categories and labels != categories:
                raise ValueError("Use the same consecutive box positions starting at 1.")
            categories = labels
    scales, axes = _figure_axes(query, name, coords, columns, rule, categories, {}, None)
    if dims:
        if mode == "ternary":
            names = req.get(
                "labels",
                [
                    data[definitions[0]["binding_id"]]["columns"][k]["label"]
                    for k in ("x", "y", "c")
                ],
            )
            if len(names) != 3 or not all(isinstance(n, str) and n.strip() for n in names):
                raise ValueError("Supply three component headings.")
            plan["labels"] = names
            if "label_orientation" in req:
                if req["label_orientation"] not in ("parallel", "horizontal"):
                    raise ValueError("Choose parallel or horizontal ternary titles.")
                plan["label_orientation"] = req["label_orientation"]
        if mode == "polar":
            plan["radial_title"] = axes[1]["label"]
        for scale, axis in zip(scales, axes, strict=True):
            lo = -1 if mode == "polar" else 0
            scale.update(
                domain=[lo, 1],
                domain_rule=dict(
                    minimum=dict(mode="fixed", value=lo), maximum=dict(mode="fixed", value=1)
                ),
            )
            axis.update(visible=False, label_visible=False)
    if "waterfall" in plan:
        only_keys(plan["waterfall"], {"labels", "offset_fraction", "reverse"})
        if (
            any(d["type"] != "line" for d in definitions)
            or len(data) < 2
            or plan["waterfall"].get("labels", "inline") not in ("inline", "right")
            or coords["y"]["scale"] != "linear"
        ):
            raise ValueError("Waterfall needs two or more lines on one linear intensity scale.")
        axes[1].update(ticks=[], ticks_mode="fixed", style={"minor_ticks_visible": False})
    if any(d["type"] == "bracket" for d in plan["decorations"]) and layouts:
        raise ValueError("A bracket needs a single continuous Cartesian frame.")
    layers = _series_layers(query, records, columns, coords, [], {}, "line", None, contract)
    by_binding = {item["binding_id"]: item for item in definitions}
    for layer in layers:
        d = by_binding[layer["binding_id"]]
        col = data[layer["dataset_id"]]["columns"]
        kind = d["type"]
        if kind == "polygon" and "y_low" in col:
            plan["paths"][layer["dataset_id"]]["envelope"] = True
            layer["mappings"] = {"x": "x", "y": "y"}
            layer["marks"] = [m for m in layer["marks"] if m["type"] == "line"]
        elif ("y_low" in col) != (kind in {"band", "errorbar"}):
            raise ValueError("Only band and errorbar require low and high columns.")
        if kind in ("polygon", "contour"):
            if "group" in col:
                layer["mappings"]["group_id"] = "group"
            style = {"fill_opacity": d["opacity"]} if "opacity" in d else {}
            if kind == "contour":
                style.update(border_width_pt=0)
            layer["marks"] = [dict(id=layer["id"] + ":polygon", type="polygon", style=style)]
            if kind == "contour":
                layer["marks"].append(
                    dict(
                        id=layer["id"] + ":line",
                        type="line",
                        style=dict(line_color="#25252b", line_width_pt=0.4, line_style="solid"),
                    )
                )
        elif kind in ("band", "errorbar"):
            layer["marks"] = [
                m
                for m in marks(
                    layer["id"], {"interval_style": kind}, "line", col, {}, contract=contract
                )
                if m["type"] == kind
            ]
        elif kind in ("bar", "scatter", "box"):
            if kind == "box" and set(col["x"]["values"]) != set(range(1, len(d["boxes"]) + 1)):
                raise ValueError("Supply measured box positions starting at 1.")
            options = (
                {"boxes": {key: d["boxes"][key] for key in categories}} if kind == "box" else {}
            )
            layer["marks"] = marks(
                layer["id"],
                options,
                "point" if kind == "scatter" else kind,
                col,
                {},
                contract=contract,
            )
    guide = view_legend(
        visible=req.get(
            "legend",
            len(inputs) > 1
            and not dims
            and not layouts
            and "paths" not in plan
            and not any(d["type"] == "bracket" for d in plan["decorations"]),
        ),
        columns=req.get("legend_columns", 1),
    )
    spec = single_view_figure(
        scales=scales, axes=axes, layers=layers, guides=[guide], binding=contract
    )
    spec.update(publication_spacing=True, axis_layout_policy="decorated_secondary_sides_v1")
    fig = dict(
        plot_id="plot:" + uuid4().hex[:24],
        revision=0,
        rule_id=name,
        name=req.get("name", name),
        spec=spec,
        composition=plan,
        sources=records,
        datasets=data,
        script=archive_script(doc, req.get("script"), cache),
        min_width=60.0,
        height_mm=55.0,
    )
    size = "120x110" if "stack" in plan and plan["stack"]["share"] == "x" else "120x55"
    return _finish_figure(fig, {"panel_size": size, **req}, doc, None, None)


def facet_axis(fig):
    stack = fig.get("composition", {}).get("stack")
    if stack:
        return "y" if stack["share"] == "x" else "x"


def project_positions(data, dim):
    """Layout uses positional coordinates. Source units stay on the archived columns and facets."""
    return {
        k: dict(
            ds,
            columns={
                name: dict(col, unit="") if name.startswith(dim) else col
                for name, col in ds["columns"].items()
            },
        )
        for k, ds in data.items()
    }


def _binding_ids(refs, layers):
    """Normalize numbered shorthand at the request boundary only."""
    order = {i: item["binding_id"] for i, item in enumerate(layers, 1)}
    return [order.get(k, k) if type(k) is int else k for k in refs]


def dependencies(plan, layers, datasets):
    from .project import digest

    for i, item in enumerate(layers + plan["decorations"]):
        info = item.get("derived")
        if info is None and item["type"] not in {"bracket", "box", "fit"}:
            continue
        if info is None:
            info = {
                "method": item["type"],
                "inputs": [i + 1]
                if item["type"] == "box"
                else [
                    n for n, d in enumerate(layers, 1) if d["type"] != "fit" and "derived" not in d
                ],
            }
        only_keys(info, {"method", "inputs", "params"})
        refs = _binding_ids(info["inputs"], layers)
        if (
            not info["method"]
            or not set(refs) <= datasets.keys()
            or (not refs and "derived" in item)
        ):
            raise ValueError("Give the method and existing input binding IDs.")
        if not refs:
            continue
        key = item["binding_id"] if i < len(layers) else f"decoration:{i - len(layers)}"
        plan.setdefault("dependencies", {})[key] = dict(
            method=info["method"],
            params=info.get("params", {}),
            inputs={k: digest(datasets[k]["columns"]) for k in refs},
            observed=item["type"] == "box",
        )
        if i >= len(layers):
            item.pop("derived", None)


def projection(spec, data, composition):
    """Only display coordinates are transformed. Keep the recorded observation columns intact."""
    plan = dict(composition)
    if br := plan.get("axis_break"):
        policy = next(s["domain_rule"] for s in spec["scales"] if s["dimension"] == br["axis"])
        plan["auto_bounds"] = [k for k in ("minimum", "maximum") if policy[k]["mode"] == "auto"]
    if any(item.get("envelope") for item in plan.get("paths", {}).values()):
        data = deepcopy(data)
        for sid, path in plan["paths"].items():
            if path.get("envelope"):
                cols = data[sid]["columns"]
                high = cols["upper" if "upper" in cols else "y_high"]
                low = cols["y" if "upper" in cols else "y_low"]
                if high["unit"] != low["unit"] or any(
                    a > b for a, b in zip(low["values"], high["values"], strict=True)
                ):
                    raise ValueError("Polygon envelope must have ordered bounds in the same unit.")
                for col in cols.values():
                    col["values"] = col["values"] + col["values"][::-1]
                cols["y"]["values"] = (
                    low["values"][: len(low["values"]) // 2]
                    + high["values"][len(high["values"]) // 2 :]
                )
    if "waterfall" in plan:
        wf = plan["waterfall"]
        ids = [layer["dataset_id"] for layer in all_layers(spec)]
        if wf.get("reverse"):
            ids.reverse()
        cols = [data[key]["columns"]["y"]["values"] for key in ids]
        low = min(map(min, cols))
        span = max(map(max, cols)) - low
        step = wf.get("offset_fraction", 0.85) * span
        if step <= 0:
            raise ValueError("Waterfall requires a positive intensity span and offset.")
        data = deepcopy(data)
        for i, key in enumerate(ids):
            data[key]["columns"]["y"]["values"] = [y + i * step for y in cols[i]]
    if "coordinate" in plan:
        from sciplot_core.plot_grammar.coordinates import projected

        data = projected(data, plan)
    return dict(spec, composite=plan), data
