"""Prepared row-level primitives and evidence dependencies. No chart-name dispatcher."""

from sciplot_core.plot_grammar.authoring import single_view_figure
from sciplot_core.rendering_contract.projection import validate_polygon_opacity
from sciplot_core.rendering_contract.quantities import canonical_unit, header, unit_suffix
from .tables import snapshot, index_for, number
from .prepare import only_keys
from .statistical_binding import source
from .panel import set_presentation
from .project import digest


def bind(key, raw, mapping, cache):
    only_keys(
        raw,
        {
            "source",
            "sheet",
            "sample_id",
            "specimen_id",
            "derived",
            "sha256",
            "label",
            "columns",
            "x_quantity",
            "y_quantity",
            "space",
        },
    )
    table = snapshot(raw["source"], raw.get("sheet"), cache)
    if raw.get("sha256", table.sha256) != table.sha256:
        raise ValueError(f"Source digest differs for {key}.")
    alias = {
        "a": "x",
        "b": "y",
        "theta": "x",
        "r": "y",
        "spoke": "x",
        "value": "y",
        "x0": "x",
        "y0": "y",
        "x1": "x_end",
        "y1": "y_end",
    }
    indices = {alias.get(k, k): index_for(table.headers, v) for k, v in mapping.items()}
    if (
        len(mapping) != len(indices)
        or len(set(indices.values())) != len(indices)
        or not {"x", "y"} <= indices.keys()
    ):
        raise ValueError("Declare distinct coordinate columns.")
    only_keys(indices, {"x", "y", "x_end", "y_end", "group_id", "ring_id", "order", "text", "c"})
    columns = {}
    labels = {}
    for role, j in indices.items():
        name = table.headers[j]
        unit = canonical_unit(header(name)[1] or "")
        if raw.get("space") == "layout" and unit:
            raise ValueError("Layout coordinates must be dimensionless.")
        if role in ("group_id", "ring_id", "text"):
            items = [str(row[j]).strip() if row[j] is not None else "" for row in table.rows[1:]]
            if not all(items):
                raise ValueError(f"Missing {role} in {key}.")
            codes = {v: i for i, v in enumerate(dict.fromkeys(items))}
            labels[role] = list(codes)
            values = [codes[s] for s in items]
        else:
            values = [
                number(row[j], i, j) if row[j] not in ("", None) else None
                for i, row in enumerate(table.rows[1:], 1)
            ]
        columns[role] = dict(label=name, unit=unit, values=values)
    rows = list(range(1, len(table.rows)))
    if not rows:
        raise ValueError("Missing vertex rows.")
    sid = raw.get("sample_id", key)
    quantity = raw.get("y_quantity", header(columns["y"]["label"])[0])
    ds, src = source(
        table, indices, rows, key, columns, {"sample_id": sid}, quantity, raw, None, None
    )
    for field in ("statistic_id", "statistic_role", "sample_id"):
        del src[field]
    for field in ("sample_id", "specimen_id"):
        if field in raw:
            src[field] = raw[field]
    src["dictionaries"] = labels
    src["space"] = raw.get("space", "data")
    if src["space"] not in ("layout", "data"):
        raise ValueError("Expected data or layout space.")
    return ds, src


def marks(entry, src, columns, contract):
    result = []
    for opt in entry["marks"]:
        mark = dict(type=opt) if isinstance(opt, str) else dict(opt)
        kind = mark["type"]
        only_keys(
            mark,
            {"type", "style"}
            | {"segment": {"arrow", "head_length_mm", "head_width_mm"}, "text": {"text"}}.get(
                kind, set()
            ),
        )
        if kind not in {"line", "point", "polygon", "segment", "text"}:
            raise ValueError("Use a declared 2D primitive.")
        if kind == "text" and "text" in columns:
            mark["labels"] = [src["dictionaries"]["text"][i] for i in columns["text"]["values"]]
            mark["text"] = mark["labels"][0]
        style = mark.setdefault("style", {})
        if kind == "polygon" and "fill_opacity" in style:
            validate_polygon_opacity(style["fill_opacity"], contract)
        result.append(mark)
    if not result:
        raise ValueError("Supply at least one mark.")
    return result


def component(options, bindings, contract, cache):
    from .figure import axis_pair

    only_keys(
        options,
        {
            "id",
            "rule_id",
            "placement",
            "axis_layout",
            "container",
            "legend",
            "legend_columns",
            "panel_label",
            "ticks",
            "limits",
            "bindings",
            "layers",
            "axis_break",
            "x_label",
            "y_label",
            "x_scale",
            "y_scale",
            "x_direction",
            "y_direction",
            "coordinate",
        },
    )
    data, sources, layers, coords = {}, [], [], {}
    for entry in options["layers"]:
        key = entry["binding_id"]
        raw = bindings[key]
        mapping = entry.get("mappings", raw.get("columns", {}))
        ds, src = bind(key, raw, mapping, cache)
        cols = ds["columns"]
        data[key] = ds
        sources.append(src)
        for axis in "xy":
            col = cols[axis]
            q = raw.get(axis + "_quantity", header(col["label"])[0])
            unit = col["unit"]
            c = dict(
                quantity=q,
                unit=unit,
                scale=options.get(axis + "_scale", "linear"),
                label=options.get(axis + "_label", q + unit_suffix(unit)),
                direction=options.get(axis + "_direction", "ascending"),
            )
            if coords.setdefault(axis, c) != c:
                raise ValueError("Geometry layers require matching quantities and units.")
        label = raw.get("label", src["sample"])
        links = {}
        if target := entry.get("overlay_of"):
            if not any(
                layer["binding_id"] == target
                and layer["visible"]
                and layer["z_order"] < entry.get("z_order", len(layers))
                for layer in layers
            ):
                raise ValueError("Declare an existing overlay target below this layer.")
            links["overlay_of"] = target
        layers.append(
            dict(
                id="layer:" + key,
                binding_id=key,
                dataset_id=key,
                x_scale="scale:x",
                y_scale="scale:y",
                mapping_semantics={a: v["quantity"] for a, v in coords.items()},
                mappings={a: a for a in cols if a not in {"text", "c"}},
                marks=marks(entry, src, cols, contract),
                style={},
                z_order=entry.get("z_order", len(layers)),
                visible=entry.get("visible", True),
                role="geometry",
                label=label,
                legend=dict(visible=options.get("legend", False), label=label),
                **links,
            )
        )
    pairs = [
        axis_pair(k, c, [d["columns"] for d in data.values()], {}, [], {})
        for k, c in coords.items()
    ]
    spec = single_view_figure(
        scales=[s for s, _ in pairs],
        axes=[a for _, a in pairs],
        layers=layers,
        guides=[],
        binding=contract,
    )
    (view,) = spec["views"]
    set_presentation(view, options)
    coord = options.get("coordinate", {"kind": "cartesian"})
    if coord != {"kind": "cartesian"}:
        kind = coord["kind"]
        if kind not in ("ternary", "polar", "radar") or any(
            k in options
            for k in (
                "limits",
                "ticks",
                "axis_break",
                "axis_layout",
                "x_scale",
                "y_scale",
                "x_direction",
                "y_direction",
            )
        ):
            raise ValueError("Declare bounds and transforms on the coordinate system.")
        if any(m["type"] == "segment" for layer in layers for m in layer["marks"]):
            raise ValueError(
                "A segment needs Cartesian endpoints. Project a bound line for this coordinate system."
            )
        view["coordinate"] = coord
        view["container"]["frame_sides"] = dict.fromkeys(("top", "bottom", "left", "right"), False)
        for axis in view["axes"]:
            axis.update(
                visible=False, label_visible=False, ticks_visible=False, tick_labels_visible=False
            )
        for s in spec["scales"]:
            lo = 0 if kind == "ternary" else -1
            s.update(
                domain=[lo, 1],
                domain_rule={
                    "minimum": dict(mode="fixed", value=lo),
                    "maximum": dict(mode="fixed", value=1),
                },
            )
    elif any("c" in ds["columns"] for ds in data.values()):
        raise ValueError("Use the ternary coordinate system for three components.")
    return dict(spec=spec, sources=sources, datasets=data, rule_id="geometry")


def lineage(fig, freeze=()):
    bindings = fig["bindings"]
    sources = {s["dataset_id"]: s for s in fig["sources"]}
    pending = {key for key, m in bindings.items() if "derived" in m["input"]}
    while pending:
        for key in sorted(pending):
            meta = bindings[key]["input"]["derived"]
            only_keys(
                meta, {"inputs", "method", "params", "input_hashes", "result_hash", "script_sha256"}
            )
            ids = meta["inputs"]
            if (
                not ids
                or len(ids) != len(set(ids))
                or not set(ids) <= bindings.keys()
                or not meta["method"].strip()
                or not isinstance(meta.get("params", {}), dict)
            ):
                raise ValueError("Unknown or duplicate evidence, method or parameters.")
            if set(ids) & pending:
                continue
            if not fig.get("script") and "script_sha256" in meta:
                raise ValueError("Archive the derived script before referencing it.")
            facts = dict(
                input_hashes={
                    k: digest([fig["datasets"][k], sources[k], bindings[k]["input"].get("derived")])
                    for k in ids
                },
                result_hash=digest([fig["datasets"][key], sources[key]]),
            )
            if fig.get("script"):
                facts["script_sha256"] = fig["script"]
            for field, val in facts.items():
                if key in freeze:
                    meta.setdefault(field, val)
                if meta.get(field) != val:
                    raise ValueError(f"Stale derived geometry {key}: {field} differs.")
            pending.remove(key)
            break
        else:
            raise ValueError("Cyclic derived evidence.")
