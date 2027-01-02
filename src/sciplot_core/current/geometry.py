"""Prepared row-level primitives and evidence dependencies. No chart-name dispatcher."""

from sciplot_core.rendering_contract.registry import ink
from sciplot_core.plot_grammar.authoring import single_view_figure
from sciplot_core.rendering_contract.projection import validate_polygon_opacity
from sciplot_core.rendering_contract.quantities import canonical_unit, header, unit_suffix
from .tables import Table, snapshot, index_for, number, sample_value
from . import intervals
from .contracts import AXIS_INPUTS, AXIS_OPTIONS, axis_settings, unit_unreported
from .prepare import only_keys, _metadata
from .statistical_binding import source
from .panel import set_presentation
from .project import digest


def bind(key, raw, mapping, cache, slots=None, *, trace=False):
    if isinstance(raw, dict) and raw.keys() & {"x", "y"}:
        raise ValueError(
            f"Move x/y from geometry binding {key} to the layer's mappings. "
            "Keep the source and specimen metadata in the binding."
        )
    only_keys(
        raw,
        {
            "source",
            "sheet",
            "sample_id",
            "specimen_id",
            "condition",
            "quality_flag",
            "sample_row",
            "unit_row",
            "derived",
            "sha256",
            "label",
            "columns",
            *AXIS_INPUTS,
            "raw_y",
            "space",
            "series_role",
            "reference",
            "text",
            "point_labels",
            "label_offsets",
            "marker",
            "z_unit",
            "y_value",
            "factor_labels",
            "bin_centers",
            "zero_y",
            "matrix",
            "record_plot",
            "matrix_plot",
            "pathway",
            *intervals.DEFINITIONS,
        },
    )
    table = raw["source"]
    if not isinstance(table, Table):
        table = snapshot(table, raw.get("sheet"), cache)
    if raw.get("sha256", table.sha256) != table.sha256:
        from .project import Conflict

        raise Conflict(f"Source digest differs for {key}.")
    if "pathway" in raw:
        from .pathway import bind as bind_pathway

        return bind_pathway(table, key, raw, mapping)
    if "record_plot" in raw:
        from .record_plot import bind as bind_records

        return bind_records(table, key, raw, mapping)
    if "matrix_plot" in raw:
        from .matrix_plot import bind as bind_cells

        return bind_cells(table, key, raw, mapping)
    if "matrix" in raw:
        from .surface import bind_matrix

        return bind_matrix(table, key, raw)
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
    mapping = {**{k: raw[k] for k in ("reference", "text") if k in raw}, **mapping}
    if "reference" in mapping and raw.get("series_role") != "literature":
        raise ValueError("Use reference only with series_role=literature.")
    indices = {alias.get(k, k): index_for(table.headers, v) for k, v in mapping.items()}
    if (
        len(mapping) != len(indices)
        or len(set(indices.values())) != len(indices)
        or not ({"x", "z"} if "y_value" in raw else {"x", "y"}) <= indices.keys()
        or "y_value" in raw
        and "y" in indices
        or "factor_labels" in raw
        and "z" not in indices
    ):
        raise ValueError("Declare distinct coordinate columns.")
    only_keys(
        indices,
        {
            "x",
            "y",
            "parameter",
            "dx",
            "dy",
            "color",
            "size",
            "x_end",
            "y_end",
            "theta_high",
            "sector_width",
            "group_id",
            "cycle_id",
            "branch_id",
            "ring_id",
            "order",
            "text",
            "reference",
            "c",
            "z",
            "upper",
            *intervals.CHANNELS,
        },
    )
    start, sample_row, unit_row = _metadata(table, indices, raw)
    sample = sample_value(table, sample_row, indices.values()) if sample_row is not None else None
    columns = {}
    labels = {}
    for role, j in indices.items():
        name = table.headers[j]
        unit = canonical_unit(header(name)[1] or "")
        if unit_row is not None:
            cell = canonical_unit(str(table.rows[unit_row][j] or "").strip())
            if cell and unit and cell != unit:
                raise ValueError("Unit row differs from the column header.")
            unit = cell or unit
        if (declared := raw.get(role + "_unit")) is not None:
            if unit and unit != canonical_unit(declared):
                raise ValueError("Unit differs from the selected column.")
            unit = canonical_unit(declared)
        if role in ("x", "y") and unit_unreported(raw, role) and unit:
            raise ValueError("unit_unreported conflicts with a supplied or measured unit.")
        if raw.get("space") == "layout" and unit:
            raise ValueError("Layout coordinates must be dimensionless.")
        if role in raw.get("factor_labels", {}):
            from .spatial_factors import encode

            values = encode([row[j] for row in table.rows[start:]], role, raw, labels, unit)
        elif role == "x" and slots is not None:
            items = [
                str(row[j]).strip() if row[j] is not None else "" for row in table.rows[start:]
            ]
            if not all(items):
                raise ValueError("Supply each category.")
            if not slots:
                slots.extend(dict.fromkeys(items))
            if set(items) != set(slots):
                raise ValueError("Use matching categories in interval layers.")
            values = [slots.index(v) + 1 for v in items]
        elif role in ("group_id", "ring_id", "text", "reference", "cycle_id", "branch_id"):
            items = [
                str(row[j]).strip() if row[j] is not None else "" for row in table.rows[start:]
            ]
            if not all(items):
                raise ValueError(f"Missing {role} in {key}.")
            codes = {v: i for i, v in enumerate(dict.fromkeys(items))}
            labels[role] = list(codes)
            values = [codes[s] for s in items]
        else:
            values = [
                number(row[j], i, j) if row[j] not in ("", None) else None
                for i, row in enumerate(table.rows[start:], start)
            ]
        columns[role] = dict(label=name, unit=unit, values=values)
    if "y_value" in raw:
        from .spatial_factors import encode

        unit = canonical_unit(raw.get("y_unit", ""))
        columns["y"] = dict(
            label=raw["y_quantity"] + unit_suffix(unit),
            unit=unit,
            values=encode([raw["y_value"]], "y", raw, labels, unit) * len(columns["z"]["values"]),
        )
    definitions = intervals.bind(columns, raw)
    rows = table.selection["rows"] if table.selection else list(range(start, len(table.rows)))
    if not rows:
        raise ValueError("Missing vertex rows.")
    sid = raw.get("sample_id", raw.get("label", sample or key))
    quantity = raw.get("y_quantity", header(columns["y"]["label"])[0])
    ds, src = source(
        table, indices, rows, key, columns, {"sample_id": sid}, quantity, raw, None, None
    )
    selection = ds["provenance"]["sources"][0]["table_selection"]
    selection.update(sample_row=sample_row, unit_row=unit_row)
    if sample is not None:
        selection["sample_value"] = sample
    for field in ("statistic_id", "statistic_role", "sample_id"):
        del src[field]
    if table.selection:
        src.update(table.selection["details"])
    if "condition" in raw and (
        not isinstance(raw["condition"], str) or not raw["condition"].strip()
    ):
        raise ValueError("Supply a nonempty condition name.")
    if trace or "quality_flag" in raw or table.selection:
        from .display_gaps import quality

        if flags := quality(table, raw, range(start, len(table.rows))):
            src["quality_flag"] = flags
    for field in ("sample_id", "specimen_id", "series_role", "condition"):
        if field in raw:
            src[field] = raw[field]
    if "raw_y" in raw:
        from .prepare import raw_heat_flow

        src.update(raw_heat_flow(table, raw["raw_y"], start, columns, indices, quantity))
    if slots is not None:
        src["categories"] = slots
    if raw.get("bin_centers"):
        from itertools import pairwise

        centers = columns["x"]["values"]
        if (
            len(centers) < 2
            or None in centers
            or len(set(centers)) != len(centers)
            or any(v is None or v < 0 for v in columns["y"]["values"])
        ):
            raise ValueError(
                "Supply distinct numeric bin centers and nonnegative measured heights."
            )
        src["bin_width"] = 0.9 * min(b - a for a, b in pairwise(sorted(centers)))
    src.update(definitions)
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
        if kind == "stick":
            from sciplot_core.plot_grammar.sticks import stick

            result.append(stick(mark))
            continue
        if kind == "contour":
            only_keys(
                mark, {"type", "levels", "color_range", "triangles", "z_label", "field_palette"}
            )
            if "z" not in columns or any(v is None for v in columns["z"]["values"]):
                raise ValueError("Bind the measured z field for each contour vertex.")
            result.extend(
                [
                    dict(type="polygon", style=dict(border_width_pt=0)),
                    dict(
                        type="line",
                        style=dict(
                            line_color="#25252b",
                            line_width_pt=ink(contract, "guide.line_width_pt", 0.4),
                            line_style="solid",
                        ),
                    ),
                ]
            )
            continue
        if kind == "span_bar":
            from .figure import marks as series_marks

            only_keys(mark, {"type", "endpoint_labels"})
            if mark.get("endpoint_labels", "none") not in ("none", "auto"):
                raise ValueError("Use endpoint_labels none or auto.")
            if (
                "y_end" not in columns
                or columns["y"]["unit"] != columns["y_end"]["unit"]
                or any(
                    lo is None or hi is None or lo >= hi
                    for lo, hi in zip(
                        columns["y"]["values"], columns["y_end"]["values"], strict=True
                    )
                )
            ):
                raise ValueError("Use increasing measured endpoints in identical units.")
            bar = series_marks(
                "layer:" + entry["binding_id"], mark, "bar", columns, {}, contract=contract
            )[0]
            result.append(dict(bar, span=True))
            continue
        if kind in {"bar", "box", "band", "errorbar"}:
            from .figure import marks as series_marks

            only_keys(mark, {"type", "boxes"} if kind == "box" else {"type"})
            if kind in {"band", "errorbar"}:
                if not columns.keys() & {"y_low", "x_low"} or "x_low" in columns and kind == "band":
                    raise ValueError(
                        "Specify absolute intervals or nonnegative half-widths for error bars."
                    )
                result.append(
                    dict(type=kind, style=dict(border_width_pt=0) if kind == "band" else {})
                )
            else:
                if kind == "box":
                    n = len(mark["boxes"])
                    if set(columns["x"]["values"]) != set(range(1, n + 1)) or set(
                        mark["boxes"]
                    ) != {str(i + 1) for i in range(n)}:
                        raise ValueError("Use consecutive box positions starting at 1.")
                    mark["boxes"] = {str(i + 1): mark["boxes"][str(i + 1)] for i in range(n)}
                result.extend(
                    series_marks(
                        "layer:" + entry["binding_id"], mark, kind, columns, {}, contract=contract
                    )
                )
            continue
        only_keys(
            mark,
            {"type", "style"}
            | {
                "line": {"interpolation", "area_fill"},
                "segment": {"arrow", "head_length_mm", "head_width_mm"},
                "text": {"text"},
            }.get(kind, set()),
        )
        if kind not in {"line", "point", "polygon", "segment", "text"}:
            raise ValueError("Use a declared 2D primitive.")
        if kind == "text" and "text" in columns:
            mark["labels"] = [src["dictionaries"]["text"][i] for i in columns["text"]["values"]]
            mark["text"] = mark["labels"][0]
        style = mark.setdefault("style", {})
        if kind == "line":
            from sciplot_core.plot_grammar.line_display import configure

            options = {}
            for key in ("interpolation", "area_fill"):
                if key in mark or key in style:
                    options[key] = mark.pop(key) if key in mark else style.pop(key)
            configure(mark, options, contract)
        if kind == "polygon" and "fill_opacity" in style:
            validate_polygon_opacity(style["fill_opacity"], contract)
        result.append(mark)
    if "bin_width" in src:
        for mark in result:
            if mark["type"] == "bar":
                mark.pop("width_policy", None)
                mark["width_data"] = src["bin_width"]
    if not result:
        raise ValueError("Supply at least one mark.")
    if "x_low" in columns:
        if not any(m["type"] == "point" for m in result):
            result.append(dict(type="point", style={}))
        result.sort(key=lambda m: m["type"] == "point")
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
            *AXIS_OPTIONS,
            "bindings",
            "layers",
            "axis_break",
            "coordinate",
            "field_palette",
            "pathway",
            "record_plot",
            "matrix_plot",
        },
    )
    spatial = options.get("coordinate", {}).get("kind") == "cartesian_3d"
    if spatial and "color_by" in options["coordinate"]:
        from .spatial_factors import prepare

        prepare(options, bindings, cache)
    data, sources, layers, coords = {}, [], [], {}
    field = None
    cats = []
    span = any(
        isinstance(mark, dict) and mark["type"] == "span_bar"
        for layer in options["layers"]
        for mark in layer["marks"]
    )
    for entry in options["layers"]:
        key = entry["binding_id"]
        raw = bindings[key]
        mapping = entry.get("mappings", raw.get("columns", {}))
        if mapping.keys() & {"theta_high", "sector_width"} and "radial_scaling" not in options.get(
            "coordinate", {}
        ):
            raise ValueError("Bind angular edges or widths on rose sectors.")
        trace = (
            not options.get("coordinate")
            and not raw.get("derived")
            and raw.get("space", "data") == "data"
            and {"x", "y"} <= mapping.keys()
            and all(
                (m["type"] if isinstance(m, dict) else m) in ("line", "point")
                for m in entry["marks"]
            )
        )
        ds, src = bind(key, raw, mapping, cache, cats if span else None, trace=trace)
        if "pathway" in options:
            if cats and cats != src["categories"]:
                raise ValueError("Use matching reaction steps in every pathway.")
            cats = src["categories"]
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
                **axis_settings(options, axis, q),
                label=options.get(
                    axis + "_label",
                    coords[axis]["label"]
                    if axis in coords
                    else (header(col["label"])[0] if q in ("abscissa", "ordinate") else q)
                    + unit_suffix(unit),
                ),
            )
            if coords.setdefault(axis, c) != c:
                raise ValueError("Geometry layers require matching quantities and units.")
        for opt in entry["marks"]:
            if isinstance(opt, dict) and opt["type"] == "contour":
                if field or (
                    options.get("coordinate", {}).get("kind") == "ternary"
                    and not opt.get("triangles")
                ):
                    raise ValueError(
                        "Use one contour per view and explicit triangles on ternary fields."
                    )
                field = dict(binding_id=key, **{k: v for k, v in opt.items() if k != "type"})
            elif isinstance(opt, dict) and opt["type"] == "box":
                cats = [str(i + 1) for i in range(len(opt["boxes"]))]
        label = raw.get("label", src["sample"])
        links = {}
        if any(isinstance(m, dict) and m.get("endpoint_labels") == "auto" for m in entry["marks"]):
            links["comparison_labels"] = "endpoints"
        if target := entry.get("overlay_of"):
            if not any(
                layer["binding_id"] == target
                and layer["visible"]
                and layer["z_order"] < entry.get("z_order", len(layers))
                for layer in layers
            ):
                raise ValueError("Declare an existing overlay target below this layer.")
            links["overlay_of"] = target
        primitives = marks(entry, src, cols, contract)
        if options.get("coordinate", {}).get("kind") == "radar":
            values = cols["y"]["values"]
            if all(v is None for v in values):
                raise ValueError("Each radar series needs at least one measured axis.")
            if {m["type"] for m in primitives} - {"line", "point", "polygon"}:
                raise ValueError("Use point, line or polygon on radar axes.")
            if None in values or len(values) != len(options["coordinate"]["axes"]):
                primitives = [m for m in primitives if m["type"] == "point"] or [
                    dict(type="point", style={})
                ]
        layers.append(
            dict(
                id="layer:" + key,
                binding_id=key,
                dataset_id=key,
                x_scale="scale:x",
                y_scale="scale:y",
                mapping_semantics={a: v["quantity"] for a, v in coords.items()},
                mappings={
                    a: a
                    for a in cols
                    if a
                    not in {
                        "text",
                        "reference",
                        "c",
                        "upper",
                        "z",
                        "x_err",
                        "y_err",
                        "state_kind",
                        "cell_size",
                        "cell_text",
                        "theta_high",
                        "sector_width",
                    }
                    or (spatial and a == "z")
                },
                marks=primitives,
                style={},
                z_order=entry.get("z_order", len(layers)),
                visible=entry.get("visible", True),
                role="geometry",
                label=label,
                legend=dict(visible=options.get("legend", False), label=label),
                **links,
            )
        )
    columns = [d["columns"] for d in data.values()]
    logs = {k for k, c in coords.items() if c["scale"] == "log"}
    if (
        logs
        and not options.get("coordinate")
        and all(m["type"] in ("line", "point") for layer in layers for m in layer["marks"])
    ):
        from .display_gaps import positive

        columns = [positive(cols, logs) for cols in columns]
    pairs = [
        axis_pair(
            k,
            c,
            columns,
            dict(zero_y=all(bindings[key].get("zero_y") for key in data)),
            cats,
            {},
        )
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
    if "pathway" in options:
        view["pathway"] = options["pathway"]
    if field:
        if "field_palette" in options or "field_palette" in field:
            from sciplot_core.policy.visual_identity import field_palette

            field["field_palette"] = field_palette(
                field.get("field_palette", options.get("field_palette"))
            )
        view["contour"] = field
    set_presentation(view, options)
    if "record_plot" in options:
        from .record_plot import setup as setup_records

        setup_records(view, sources[0])
    if "matrix_plot" in options:
        from .matrix_plot import setup as setup_matrix

        setup_matrix(spec, options["matrix_plot"], sources[0])
    coord = options.get("coordinate", {"kind": "cartesian"})
    if coord != {"kind": "cartesian"}:
        kind = coord["kind"]
        if kind not in ("ternary", "polar", "radar", "cartesian_3d") or any(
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
        if any(m["type"] in {"segment", "stick"} for layer in layers for m in layer["marks"]):
            raise ValueError(
                "A segment needs Cartesian endpoints. Project a bound line for this coordinate system."
            )
        coord = dict(coord)
        if spatial:
            from .spatial import setup

            if surface := coord.get("surface_binding"):
                from .figure import grid_values

                grid = data[surface]["columns"]
                if any(v is None for col in grid.values() for v in col["values"]):
                    raise ValueError("Supply complete finite surface measurements.")
                grid_values(grid)
                for layer in layers:
                    if layer["dataset_id"] == surface:
                        layer["mappings"]["color"] = "z"
            setup(coord, data)
            if (channel := coord.get("color_by")) == (
                "y" if coord.get("waterfall_curtain") else "z"
            ):
                for layer in layers:
                    layer["mappings"]["color"] = channel
        if kind == "ternary":
            coord.setdefault(
                "labels",
                [next(iter(data.values()))["columns"][k]["label"] for k in ("x", "y", "c")],
            )
        if kind == "polar":
            if "radial_scaling" in coord and "auto_radius" not in coord:
                raise ValueError("Declare a rose_sector or polar_bar mark.")
            coord.setdefault("unit", "rad" if coords["x"]["unit"] == "rad" else "deg")
            if "radial_scaling" in coord:
                from .rose import setup as setup_rose

                setup_rose(coord, layers, data)
        if kind == "polar" and "radial_scaling" not in coord:
            coord.setdefault(
                "radius",
                max(
                    v for ds in data.values() for v in ds["columns"]["y"]["values"] if v is not None
                ),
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


class StatisticsPending(ValueError):
    reason_code = "statistics_pending"

    def __init__(self, fig, key, meta, changed):
        self.issues = [
            dict(
                panel=fig["name"],
                name=fig["name"],
                plot_id=fig["plot_id"],
                binding_id=key,
                method=meta["method"],
                upstream_bindings=changed,
            )
        ]
        super().__init__(f"Stale derived geometry {key}. Review the result against {changed}.")


def dependencies(fig):
    for key, binding in fig["bindings"].items():
        if "derived" in binding["input"]:
            yield key, binding["input"], None
    for view in fig["spec"]["views"]:
        for item in view.get("decorations", []):
            if "derived" in item:
                yield f"decoration:{view['id'][5:]}:{item['id']}", item, view


def lineage(fig, freeze=None, *, reviews=None):
    """Bind results to inputs in dependency order. Recheck the closure on every read."""
    from .view_graph import binding_key

    bindings = fig["bindings"]
    groups = {key: [] for key in bindings}
    for src in fig["sources"]:
        key = binding_key(src["binding_id"])
        if key not in groups:
            raise ValueError("Missing graph source.")
        groups[key].append([fig["datasets"][src["dataset_id"]], src])
    pending = {key: (owner, view) for key, owner, view in dependencies(fig)}
    if reviews and reviews.keys() - pending.keys():
        raise ValueError("Identify an existing derived binding or decoration.")
    while pending:
        for key in sorted(pending):
            owner, view = pending[key]
            meta = owner["derived"]
            if reviews and key in reviews:
                update = reviews[key]
                only_keys(update, {"inputs", "method", "params"})
                if update.get("inputs", meta["inputs"]) != meta["inputs"] or not update:
                    raise ValueError("Confirm the same upstream binding IDs.")
                meta.update(update)
            only_keys(
                meta, {"inputs", "method", "params", "input_hashes", "result_hash", "script_sha256"}
            )
            ids = meta.get("inputs")
            if (
                not isinstance(ids, list)
                or not ids
                or len(ids) != len(set(ids))
                or not set(ids) <= bindings.keys()
                or not isinstance(meta.get("method"), str)
                or not meta["method"].strip()
                or not isinstance(meta.get("params", {}), dict)
            ):
                raise ValueError("Unknown or duplicate evidence, method or parameters.")
            if set(ids) & pending.keys():
                continue
            if not fig.get("script") and "script_sha256" in meta:
                raise ValueError("Archive the derived script before referencing it.")
            output = (
                groups[key] if view is None else {k: v for k, v in owner.items() if k != "derived"}
            )
            facts = dict(
                input_hashes={
                    k: digest([groups[k], bindings[k]["input"].get("derived")]) for k in ids
                },
                result_hash=digest(output),
            )
            if fig.get("script"):
                facts["script_sha256"] = fig["script"]
            if freeze is not None and (
                key in freeze
                or (view is not None and reviews is None)
                or reviews
                and key in reviews
            ):
                for field, value in facts.items():
                    if reviews is None:
                        meta.setdefault(field, value)
                    else:
                        meta[field] = value
            if any(meta.get(k) != v for k, v in facts.items()):
                changed = [
                    k
                    for k, v in facts["input_hashes"].items()
                    if meta.get("input_hashes", {}).get(k) != v
                ]
                raise StatisticsPending(fig, key, meta, changed)
            pending.pop(key)
            break
        else:
            raise ValueError("Cyclic derived evidence.")
