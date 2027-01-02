"""Bind conditional observations and two-endpoint comparisons before projection."""

from sciplot_core.rendering_contract.registry import ink, unified
from math import isfinite

from sciplot_core.plot_grammar.authoring import single_view_figure
from sciplot_core.rendering_contract.quantities import header, unit_suffix
from .contracts import (
    AXIS_INPUTS,
    AXIS_OPTIONS,
    axis_settings,
    category_axis,
    measurement_unit,
    resolve_axis,
    rule_for,
)
from .panel import set_presentation
from .prepare import only_keys, _metadata, view_hint
from .tables import snapshot, index_for, number
from .statistical_binding import source

GROUPS = {
    "grouped_bars": "bar",
    "grouped_boxes": "box",
    "grouped_points": "point",
}
PAIRS = {"span_bar", "dumbbell"}
ALIASES = {**{k: k for k in (*GROUPS, *PAIRS, "lollipop")}, "paired_dumbbell": "dumbbell"}


def record_columns(view):
    """Flatten explicit categorical record roles without overwriting another selector."""
    raw = view.pop("records")
    if not isinstance(raw, dict):
        raise ValueError("Map records to a prepared table and its columns.")
    for role, value in raw.items():
        key = {"sample_id": "x", "value": "y"}.get(role, role)
        if view.setdefault(key, value) != value:
            raise ValueError(f"Conflicting {role} and {key} for records.")


def normalize(req):
    """Map shortcuts onto ordinary categorical views, leaving stack semantics intact."""
    for view in [req, *req.get("views", [])] if isinstance(req.get("views", []), list) else [req]:
        if not isinstance(view, dict):
            continue
        name = view.get("rule_id")
        if isinstance(name, str) and name in ALIASES:
            view.update(rule_id="categorical", marks=ALIASES[name])
        if view.get("rule_id") != "categorical" or view.get("stack_bars"):
            continue
        if not isinstance(view.get("marks", "bar"), str):
            continue
        if "records" in view:
            record_columns(view)
        if "condition" in view:
            if "x" not in view and "sample_id" in view:
                view["x"] = view.pop("sample_id")
            view.setdefault("binding_id", "records")
        if isinstance(view.get("y"), list):
            if "series" in view or len(view["y"]) < 2:
                raise ValueError("Use two or more grouped y columns or series.")
            view["series"] = [dict(y=y) for y in view.pop("y")]
        if view.get("marks") == "dumbbell":
            for role, keys in [("low", ("y0", "before")), ("high", ("y1", "after"))]:
                for k in keys:
                    if k in view:
                        if role in view:
                            raise ValueError("Declare each endpoint once.")
                        view[role] = view.pop(k)
        if (
            view.get("marks") in (None, "bar")
            and "low" in view
            and "high" in view
            and "y" not in view
        ):
            view["marks"] = "span_bar"
        if (
            view.get("marks") in GROUPS
            or view.get("marks") == "dumbbell"
            or "condition" in view
            or len(view.get("series", view.get("bindings", []))) > 1
        ):
            view.setdefault("legend", True)
    return req


def registered(req, tables):
    """Keep the registered table ID when mapping a raw records or wide binding."""
    if (
        "table" not in req
        or "order" in req
        or req["table"] not in tables
        or not (
            req.get("rule_id") in ALIASES
            or req.get("rule_id") == "categorical"
            and (
                req.get("marks") in (*GROUPS, *PAIRS, "lollipop")
                or "condition" in req
                or isinstance(req.get("y"), list)
            )
            and not req.get("stack_bars")
        )
    ):
        return req
    from copy import deepcopy

    req = normalize(deepcopy(req))
    name = req.pop("table")
    if tables[name].get("layout") == "records":
        req.setdefault("x", "Sample")
        if req.get("marks") in GROUPS:
            req.setdefault("condition", "Condition")
            req.setdefault("binding_id", "records")
    req["series"] = [dict(item, table=name) for item in req.get("series", [{}])]
    return req


def comparison(options, bindings):
    if options.get("rule_id") != "categorical" or "links" in options or "stack_bars" in options:
        return False
    keys = options["bindings"]
    return (
        "connect" in options
        or len(keys) > 1
        or options.get("marks") in (*GROUPS, *PAIRS, "lollipop", "point", "point_line", "line")
        or any(
            "condition" in bindings[k] or ("low" in bindings[k] and "y" not in bindings[k])
            for k in keys
        )
    )


def inherit_samples(part, profiles, *, legend=False):
    """Bind matching categories to paper identities while keeping their absolute slots."""
    from .samples import identity

    if part["rule_id"] != "categorical":
        return
    spec = part["spec"]
    view = spec["views"][0]
    if "stack_bars" in view or not part["sources"]:
        return
    src = part["sources"][0]
    cats = src.get("categories", [])
    if not cats or src.keys() & {"link", "sample_id", "specimens", "statistic_id"}:
        return
    grouped = "condition" in src
    if not grouped and len(part["sources"]) != 1:
        return
    if not any(identity(c) in profiles for c in cats) and not any(
        layer.get("connected") for layer in view["layers"]
    ):
        if not grouped:
            layer = view["layers"][0]
            if any(m["type"] == "bar" and not m.get("span") for m in layer["marks"]):
                layer["local_color"] = "#526f85"
        return
    if any(m["type"] == "line" for layer in view["layers"] for m in layer["marks"]):
        # A connected series spans several samples. Keep the original row-to-sample map.
        for src in part["sources"]:
            src["category_ids"] = {
                c: identity(c) for c in src["categories"] if identity(c) in profiles
            }
        return
    parts, sources, layers = {}, [], []
    for src, layer in zip(part["sources"], view["layers"], strict=True):
        kinds = {m["type"] for m in layer["marks"]}
        if kinds - {"point", "bar", "errorbar", "boxplot"}:
            return
        for sub, ds, entry in _split(src, part["datasets"][src["binding_id"]], layer):
            sid = identity(sub["categories"][0])
            if sid in profiles:
                sub.update(sample_id=sid, category_ids={sub["categories"][0]: sid})
            elif not grouped:
                entry["local_color"] = "#526f85"
            if grouped:
                entry["label"] = f"{sub['categories'][0]} ({sub['condition']})"
            else:
                entry["label"] = sub["categories"][0]
                entry["legend"] = dict(visible=legend, label=entry["label"])
            sources.append(sub)
            layers.append(entry)
            parts[ds["id"]] = ds
    view["layers"] = layers
    part.update(datasets=parts, sources=sources)
    if not legend and not grouped:
        spec["guides"] = []


def _split(src, ds, layer):
    """A category owns its rows, but retains its absolute x position in the view."""
    from copy import deepcopy

    cats = src["categories"]
    key = src["binding_id"]
    cols = ds["columns"]
    origin = ds["provenance"]["sources"][0]
    slots = [[] for _ in cats]
    for i, x in enumerate(cols["x"]["values"]):
        slots[int(x) - 1].append(i)
    for slot, (category, indices) in enumerate(zip(cats, slots, strict=True), 1):
        if not indices:
            continue
        binding = f"{key}:category{slot}"
        sub = dict(
            src, dataset_id=binding, binding_id=binding, categories=[category], category_slot=slot
        )
        rows = [origin["rows"][i] for i in indices]
        provenance = dict(ds["provenance"], sources=[dict(origin, rows=rows)])
        columns = {k: dict(c, values=[c["values"][i] for i in indices]) for k, c in cols.items()}
        entry = deepcopy(layer)
        entry.update(dataset_id=binding, binding_id=binding)
        entry["marks"] = [m for m in entry["marks"] if m.get("position", slot) == slot]
        if "boxes" in src:
            sub["boxes"] = {category: src["boxes"][category]}
        yield sub, dict(ds, id=binding, columns=columns, provenance=provenance), entry


def boxes_for(boxes, sample, condition):
    if condition:
        return (
            boxes.get(sample, {}).get(condition)
            or boxes.get(condition, {}).get(sample)
            or boxes.get(sample + ":" + condition)
        )
    return boxes.get(sample)


def _series(raw, key, kind, cache):
    only_keys(
        raw,
        {
            "source",
            "sheet",
            "sha256",
            "x",
            "sample_id",
            "condition",
            "y",
            "value",
            "low",
            "high",
            "before",
            "after",
            "y0",
            "y1",
            *AXIS_INPUTS,
            "label",
            "unit_row",
            "specimen_id",
            "marker",
            "boxes",
        },
    )
    table = snapshot(raw["source"], raw.get("sheet"), cache)
    if raw.get("sha256", table.sha256) != table.sha256:
        raise ValueError("Prepared category table digest differs.")
    columns = {"x": raw.get("x", raw.get("sample_id", "Sample"))}
    if kind in PAIRS:
        if "y" in raw:
            raise ValueError("Two-endpoint marks take low and high without a central y.")
        columns.update(
            y=raw.get("low", raw.get("before", raw.get("y0"))),
            y_end=raw.get("high", raw.get("after", raw.get("y1"))),
        )
    else:
        columns.update(y=raw.get("y", raw.get("value")))
        if "low" in raw or "high" in raw:
            columns.update(y_low=raw.get("low"), y_high=raw.get("high"))
    if "condition" in raw:
        columns["condition"] = raw["condition"]
    if any(c is None for c in columns.values()):
        raise ValueError("Supply both low and high or a measured y column.")
    ids = {role: index_for(table.headers, col) for role, col in columns.items()}
    if len(set(ids.values())) != len(ids):
        raise ValueError("Bind distinct sample, condition and response columns.")
    start, _, ur = _metadata(table, ids, raw, category=ids["x"])
    units = {}
    for role, j in ids.items():
        if role.startswith("y"):
            title, u = header(table.headers[j])
            cell = table.rows[ur][j] if ur else None
            observed = [u, cell if str(cell or "").strip() else None]
            if role == "y":
                axis = resolve_axis(
                    "categorical",
                    rule_for("categorical")[1],
                    "y",
                    title,
                    raw.get("y_unit"),
                    observed,
                    raw,
                )
                units[role] = axis["unit"]
            else:
                units[role] = measurement_unit("categorical", title, units["y"], observed)
    if len(set(units.values())) != 1:
        raise ValueError("Both endpoints and errors require matching units.")
    groups = {}
    for i, row in enumerate(table.rows[start:], start):

        def text(role, row=row):
            v = row[ids[role]]
            if v is None or not str(v).strip():
                raise ValueError(f"Missing {role} in category table.")
            return str(v).strip()

        name = (
            text("condition")
            if "condition" in ids
            else raw.get("label", header(table.headers[ids["y"]])[0])
        )
        groups.setdefault(name, []).append((i, text("x")))
    for index, (label, rows) in enumerate(groups.items()):
        rid = key + ":c" + str(index) if "condition" in ids else key
        values = {
            role: dict(
                label=table.headers[ids[role]],
                unit=unit,
                values=[number(table.rows[i][ids[role]], i, ids[role]) for i, _ in rows],
            )
            for role, unit in units.items()
        }
        if "y_low" in values and any(
            not a <= b <= c
            for a, b, c in zip(
                *(values[k]["values"] for k in ("y_low", "y", "y_high")), strict=True
            )
        ):
            raise ValueError("Intervals must enclose each observation.")
        if kind == "span_bar" and any(
            a >= b for a, b in zip(values["y"]["values"], values["y_end"]["values"], strict=True)
        ):
            raise ValueError("span_bar requires low < high for each category.")
        yield rid, label, rows, values, ids, table, axis, ur


VIEW_FIELDS = AXIS_OPTIONS | {
    "id",
    "rule_id",
    "marks",
    "bindings",
    "placement",
    "legend",
    "legend_columns",
    "axis_layout",
    "container",
    "bar_panel_fraction",
    "projection",
    "connect",
    "color_by",
    "panel_label",
    "axis_break",
}


def categorical_spec(options, contract, layers, data, categories, y, *, bars):
    from .figure import axis_pair

    coords = dict(x=category_axis(options), y=dict(y, **axis_settings(options, "y", y["quantity"])))
    # Hidden summaries stay in Source Data. Their unused mean ± SD must not
    # constrain the range of a box or a scatter plot of positive observations.
    columns = [
        data[layer["dataset_id"]]["columns"]
        for layer in layers
        if layer.get("visible", True) or not unified(contract)
    ]
    pairs = [axis_pair(d, c, columns, dict(zero_y=bars), categories, {}) for d, c in coords.items()]
    spec = single_view_figure(
        scales=[s for s, _ in pairs],
        axes=[a for _, a in pairs],
        layers=layers,
        guides=[],
        binding=contract,
    )
    set_presentation(spec["views"][0], options)
    return spec


def component(options, bindings, contract, cache):
    from .figure import marks

    only_keys(
        options,
        VIEW_FIELDS
        | {
            "implicit_series",
            "boxes",
            "base",
            "delta_labels",
            "endpoint_labels",
            "arrow",
        },
        hint=view_hint(options),
    )
    keys = options["bindings"]
    selected = options.get("marks", "box" if "boxes" in options else "bar")
    if selected == "bar" and "y" not in bindings[keys[0]] and "low" in bindings[keys[0]]:
        selected = "span_bar"
    kind = GROUPS.get(selected, selected)
    connect = options.get("connect", False)
    if type(connect) is not bool or connect and kind not in ("bar", "point", "point_line"):
        raise ValueError(
            "Use connect=true for one measured point or bar per category and condition."
        )
    if connect and kind == "point_line":
        kind = "point"
    if "projection" in options:
        only_keys(options["projection"], {"points"})
        if kind != "box" or type(options["projection"].get("points")) is not bool:
            raise ValueError("Use projection.points with grouped boxes.")
    if kind not in {
        "bar",
        "box",
        "point",
        "point_line",
        "line",
        "span_bar",
        "dumbbell",
        "lollipop",
    }:
        raise ValueError(
            "Use a categorical comparison mark (bar, box, point, point_line, line, "
            "grouped_bars, grouped_boxes, grouped_points, span_bar, dumbbell, lollipop)."
        )
    for label in ("endpoint_labels", "delta_labels"):
        if options.get(label, "none") not in ("none", "auto"):
            raise ValueError(f"Use {label} none or auto.")
    if type(options.get("arrow", False)) is not bool:
        raise ValueError("Use arrow true or false.")
    series = [(bindings[key], s) for key in keys for s in _series(bindings[key], key, kind, cache)]
    if not series or len(series) > 1 and kind in PAIRS:
        raise ValueError("Provide one nonempty pair table or grouped measurements.")
    grouped = len(series) > 1
    names = [s[1] for _, s in series]
    if len(set(names)) != len(names):
        raise ValueError("Provide distinct condition labels.")
    cats = list(
        dict.fromkeys(c for _, item in (series if connect else series[:1]) for _, c in item[2])
    )
    unit = series[0][1][3]["y"]["unit"]
    title = options.get("y_label") or (
        (
            header(series[0][1][6]["label"])[0]
            if not grouped or "condition" in series[0][0]
            else "Response"
        )
        + unit_suffix(unit)
    )
    if kind in PAIRS:
        title = options.get("y_label", "Response" + unit_suffix(unit))
    quantity = header(title)[0]
    if kind not in PAIRS and (not grouped or "condition" in series[0][0]):
        quantity = series[0][1][6]["quantity"]
    data, sources, layers = {}, [], []
    for i, (raw, (key, label, rows, values, ids, table, _axis, ur)) in enumerate(series):
        observed = [c for _, c in rows]
        if connect and len(set(observed)) != len(observed):
            raise ValueError(
                "Connect needs one value per category and condition. Bind replicates for means."
            )
        if not connect and (
            set(observed) != set(cats)
            or kind not in ("point", "box")
            and len(observed) != len(cats)
        ):
            raise ValueError("Use matching categories and one value per sample and condition.")
        if values["y"]["unit"] != unit:
            raise ValueError("Use matching units across conditions.")
        cols = dict(
            x=dict(
                label=table.headers[ids["x"]], unit="", values=[cats.index(c) + 1 for c in observed]
            ),
            **values,
        )
        ds, src = source(
            table,
            ids,
            [j for j, _ in rows],
            key,
            cols,
            dict(sample_id=label),
            quantity,
            raw,
            None,
            None,
        )
        for field in ("sample_id", "statistic_role", "statistic_id"):
            del src[field]
        if ur:
            ds["provenance"]["sources"][0]["table_selection"]["unit_row"] = ur
            if not str(table.rows[ur][ids["y"]] or "").strip():
                src["missing_unit_cells"] = ["y"]
        src.update(categories=cats)
        if grouped or "condition" in raw:
            src["condition"] = label
        data[key] = ds
        sources.append(src)
        ident = "layer:" + key
        mapping = {k: k for k in cols}
        extra = {"connected": True} if connect else {}
        if kind == "dumbbell":
            mapping["x_end"] = "x"
            symbols = [
                dict(
                    type="segment",
                    paired=True,
                    style=dict(
                        line_color="#777777",
                        line_width_pt=ink(contract, "guide.line_width_pt", 0.7),
                    ),
                    arrow="end" if options.get("arrow") else "none",
                )
            ]
            extra["paired_labels"] = [header(values[k]["label"])[0] for k in ("y", "y_end")]
        elif kind == "lollipop":
            base = options.get("base", 0)
            if type(base) not in (int, float) or not isfinite(base):
                raise ValueError("Supply a finite lollipop base.")
            symbols = [
                dict(type="stick", base=base, style={}),
                dict(type="point", style=dict(marker="circle")),
            ]
        else:
            style = dict(options)
            if kind == "box":
                boxes = raw.get("boxes", options.get("boxes", {}))
                style["boxes"] = {
                    c: boxes_for(boxes, c, label if grouped and "boxes" not in raw else None)
                    for c in cats
                }
                if not all(style["boxes"].values()):
                    raise ValueError("Supply external boxes for every sample and condition.")
                src["boxes"] = style["boxes"]
            symbols = marks(
                ident,
                style,
                "bar" if kind == "span_bar" else kind,
                cols,
                {},
                contract=contract,
                slots=len(cats),
            )
            if kind == "span_bar":
                symbols[0]["span"] = True
            if kind == "box" and not options.get("projection", {}).get("points", True):
                symbols = [m for m in symbols if m["type"] != "point"]
        if grouped:
            extra["condition_name"] = label
            if unified(contract):
                extra["palette_slot"] = i
                for symbol in symbols:
                    if kind == "point" and symbol["type"] == "errorbar":
                        symbol["auto_contrast"] = True
                    if symbol.get("auto_contrast"):
                        symbol["style"].pop("line_color", None)
        if options.get("endpoint_labels") == "auto" and kind == "span_bar":
            extra["comparison_labels"] = "endpoints"
        if options.get("delta_labels") == "auto" and kind == "dumbbell":
            extra["comparison_labels"] = "delta"
        layers.append(
            dict(
                id=ident,
                binding_id=key,
                dataset_id=key,
                x_scale="scale:x",
                y_scale="scale:y",
                mappings=mapping,
                mapping_semantics=dict(x="category", y=quantity),
                marks=symbols,
                style={},
                z_order=i,
                role="measurement",
                visible=True,
                label=label,
                legend=dict(visible=grouped, label=label),
                **extra,
            )
        )
    y = dict(quantity=quantity, unit=unit, label=title)
    spec = categorical_spec(options, contract, layers, data, cats, y, bars=kind == "bar")
    return dict(spec=spec, sources=sources, datasets=data, rule_id="categorical")


def cluster_width(count):
    width = (0.72 - 0.04 * (count - 1)) / count
    if width <= 0:
        raise ValueError("Too many conditions for the category slot.")
    return width


def cluster(view, order=None):
    names = {}
    for layer in view["layers"]:
        if "condition_name" in layer:
            names.setdefault(layer["condition_name"], len(names))
    if len(names) < 2:
        return names
    if order:
        from sciplot_core.rendering_contract.palettes import condition_order

        ordered = [name for name in condition_order(names, order) if name in names]
        names = {name: i for i, name in enumerate(ordered)}
    width = cluster_width(len(names))
    used = set()
    for layer in view["layers"]:
        name = layer["condition_name"]
        index = names[name]
        if layer.get("connected"):
            layer["palette_slot"] = index
        offset = (index - (len(names) - 1) / 2) * (width + 0.04)
        layer.update(category_offset=offset, slot_width=width)
        for mark in layer["marks"]:
            if mark["type"] in ("bar", "boxplot"):
                mark["width_data"] = width
            if mark["type"] == "boxplot":
                mark["category_offset"] = offset
        visible = layer.get("visible", True) and name not in used
        layer["legend"].update(visible=visible, label=name)
        if visible:
            if {"point", "errorbar"} <= {m["type"] for m in layer["marks"]}:
                layer["group_point_legend"] = True
            used.add(name)
    return names


def bracket_positions(view, profiles):
    labels = next((a["tick_labels"] for a in view["axes"] if "tick_labels" in a), [])
    offsets = {
        layer["condition_name"]: layer["category_offset"]
        for layer in view["layers"]
        if "category_offset" in layer
    }
    for d in view.get("decorations", []):
        if d["type"] != "bracket":
            continue
        for key in ("x1", "x2"):
            if key not in d:
                raise ValueError(
                    f"Missing bracket {key}. Use x1, x2, y and text, with category or [sample,condition] endpoints."
                )
            address = d[key]
            if type(address) in (int, float):
                continue
            if isinstance(address, str):
                address = [address] if address in labels else address.split(":", 1)
            if not isinstance(address, list) or len(address) not in (1, 2):
                raise ValueError("Use category or [sample,condition] for a bracket.")
            category = profiles.get(address[0], {}).get("category_label", address[0])
            if category not in labels or len(address) == 2 and address[1] not in offsets:
                raise ValueError("Unknown category or condition for bracket.")
            d[key] = labels.index(category) + 1 + (offsets[address[1]] if len(address) == 2 else 0)


def paired_points(spec):
    """Two native point layers reference the same measured table as the shaft."""
    from sciplot_core.rendering_contract import contract_value

    palette = contract_value("palette.colors", spec["rendering_contract"])
    for view in spec["views"]:
        for layer in list(view["layers"]):
            for i, label in enumerate(layer.get("paired_labels", ())):
                ident = f"aux:{layer['id']}:endpoint{i}"
                mapping = {d: layer["mappings"][d + ("_end" if i else "")] for d in "xy"}
                glyph = dict(
                    id=ident + ":mark",
                    type="point",
                    style=dict(
                        marker=["circle", "square"][i],
                        marker_color=palette[i % len(palette)],
                        **({} if unified(spec["rendering_contract"]) else {"marker_size_pt": 3.3}),
                    ),
                )
                endpoint = dict(
                    layer,
                    id=ident,
                    marks=[glyph],
                    role="guide",
                    mappings=mapping,
                    z_order=layer["z_order"] + 1 + i,
                    label=label,
                    legend=dict(visible=True, label=label),
                )
                endpoint.pop("paired_labels")
                endpoint.pop("comparison_labels", None)
                view["layers"].append(endpoint)
