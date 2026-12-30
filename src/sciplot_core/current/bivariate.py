"""One visible summary per group, backed by four independently frozen sources."""

from sciplot_core.plot_grammar.authoring import single_view_figure
from sciplot_core.rendering_contract.quantities import canonical_unit, header, normalize_label

from .intervals import ROLES
from .panel import set_presentation
from .prepare import only_keys
from .statistical_binding import check_stats, join, source
from .tables import index_for, number

GROUP = ("sample_id", "condition", "component")


def _key(row):
    return tuple(row.get(k) for k in GROUP)


def _dimension(raw, dim, cache):
    quantity = raw[dim + "_quantity"]
    if not isinstance(quantity, str) or not quantity.strip():
        raise ValueError("Name both physical quantities.")
    records, wide, repeats = join(
        dict(
            unit=raw.get(dim + "_unit"),
            unit_unreported=raw.get(dim + "_unit_unreported", False),
            quantity=quantity,
            summary=raw[dim + "_summary"],
            replicates=raw[dim + "_replicates"],
        ),
        cache,
        rel_tol=1e-6,
    )
    groups = {_key(r): r for r in records}
    if len(groups) != len(records):
        raise ValueError("Use unique sample, condition and component groups.")
    definition = raw.get(dim + "_error_definition")
    if definition is not None and any(definition != _spread(r).upper() for r in records):
        raise ValueError("Error definition conflicts with the verified summary.")
    return groups, wide, repeats


def _spread(r):
    return "sem" if "sem" in r else "sd"


def _column(r, values, field=None):
    return dict(
        label=normalize_label(field or r["quantity"], unit=r["unit"]), unit=r["unit"], values=values
    )


def _summary(dims):
    cols = {d: _column(dims[d], [dims[d]["mean"]]) for d in "xy"}
    for d, r in dims.items():
        for side in ("low", "high"):
            cols[d + "_" + side] = _column(r, [r[side]], d.upper() + " " + side)
    return cols


def _evidence(group, raw, dims, tables, cols):
    files = {}
    for role in ROLES:
        d = role[0]
        r = dims[d]
        summary = role.endswith("summary")
        table, indices = tables[d][1 if summary else 2]
        rows = [r["summary_row"]] if summary else r["rows"]
        if role == "x_summary":
            indices = dict(indices)
            for field in ("color", "size"):
                if field not in raw:
                    continue
                j = index_for(table.headers, raw[field])
                if j in indices.values():
                    raise ValueError("Bind distinct color and size columns in the X summary.")
                indices[field] = j
                name = table.headers[j]
                cols[field] = dict(
                    label=name,
                    unit=canonical_unit(header(name)[1] or ""),
                    values=[number(table.rows[rows[0]][j], rows[0], j)],
                )
            data = cols
        else:
            # Each unplotted dataset has just its own dimension. Never generate
            # fictional X/Y trial pairs for independent measurement populations.
            data = {d: _column(r, [r["mean"]] if summary else r["values"])}
        ds, src = source(
            table, indices, rows, group + ":" + role, data, r, r["quantity"], raw[role], group, role
        )
        src["source_group"] = files.setdefault(table.path, group + ":" + role)
        if role == "x_summary":
            src["y_quantity"] = dims["y"]["quantity"]
        yield ds, src


def component(key, raw, options, contract, cache, profiles):
    from .figure import axis_pair, marks

    required = {*ROLES, "x_quantity", "y_quantity"}
    units = {"x_unit", "y_unit", "x_unit_unreported", "y_unit_unreported"}
    only_keys(
        raw,
        required | units | {"order", "x_error_definition", "y_error_definition", "color", "size"},
    )
    if (
        not required <= raw.keys()
        or not all(isinstance(raw[k], dict) for k in ROLES)
        or any(d + "_unit" not in raw and raw.get(d + "_unit_unreported") is not True for d in "xy")
    ):
        raise ValueError("Bind X and Y summaries, replicates, quantities and units together.")
    only_keys(
        options,
        {
            "id",
            "bindings",
            "rule_id",
            "marks",
            "x_label",
            "y_label",
            "x_direction",
            "y_direction",
            "x_scale",
            "y_scale",
            "legend",
            "legend_columns",
            "axis_break",
            "placement",
            "panel_label",
            "limits",
            "ticks",
            "axis_layout",
            "container",
        },
    )
    if options.get("marks", "point") != "point":
        raise ValueError("Use point marks for paired statistical summaries.")
    tables = {d: _dimension(raw, d, cache) for d in "xy"}
    for idx, role in ((1, "mean"), (2, "value")):
        (x, xc), (y, yc) = (tables[d][idx] for d in "xy")
        if x.path == y.path and x.sheet == y.sheet and xc[role] == yc[role]:
            raise ValueError("Bind distinct measured X and Y quantities.")
    groups = tables["x"][0]
    if groups.keys() != tables["y"][0].keys():
        raise ValueError(
            "Both measurements require identical sample, condition and component groups."
        )
    if "order" in raw and raw["order"] != list(dict.fromkeys(k[0] for k in groups)):
        raise ValueError("X summary order differs from the requested sample order.")
    data, sources, records, layers, visible = {}, [], {}, [], []
    for i, identity in enumerate(groups, 1):
        dims = {d: tables[d][0][identity] for d in "xy"}
        sid = identity[0]
        group = f"{key}:g{i}"
        records[group] = dict(sample_id=sid, dimensions=dims)
        cols = _summary(dims)
        for ds, src in _evidence(group, raw, dims, tables, cols):
            data[ds["id"]] = ds
            sources.append(src)
        owner = group + ":x_summary"
        # The visible means draw on both separately hashed summary regions.
        data[owner]["provenance"]["sources"].extend(
            data[group + ":y_summary"]["provenance"]["sources"]
        )
        visible.append(cols)
        label = " ".join(
            [
                profiles.get(sid, {}).get("legend_label", sid),
                *[part for part in identity[1:] if part],
            ]
        )
        ident = "layer:" + owner
        layers.append(
            dict(
                id=ident,
                binding_id=owner,
                dataset_id=owner,
                sample_id=sid,
                x_scale="scale:x",
                y_scale="scale:y",
                mapping_semantics={d: r["quantity"] for d, r in dims.items()},
                mappings={k: k for k in cols},
                marks=marks(ident, options, "point", cols, {}, contract=contract),
                style={},
                z_order=i - 1,
                visible=True,
                role="measurement",
                label=label,
                legend=dict(visible=True, label=label),
            )
        )
    axes = []
    for d in "xy":
        q, unit = raw[d + "_quantity"], visible[0][d]["unit"]
        coord = dict(
            quantity=q,
            unit=unit,
            label=options.get(d + "_label", normalize_label(q, unit=unit)),
            scale=options.get(d + "_scale", "linear"),
            direction=options.get(d + "_direction", "ascending"),
        )
        axes.append(axis_pair(d, coord, visible, {}, [], {}))
    spec = single_view_figure(
        scales=[s for s, _ in axes],
        axes=[a for _, a in axes],
        layers=layers,
        guides=[],
        binding=contract,
    )
    set_presentation(spec["views"][0], options)
    return dict(
        spec=spec, datasets=data, sources=sources, statistics=records, rule_id="ordinary_xy"
    )


def validate(fig, group, record, owners):
    dims = record["dimensions"]
    if (
        dims.keys() != {"x", "y"}
        or _key(dims["x"]) != _key(dims["y"])
        or record["sample_id"] != dims["x"]["sample_id"]
    ):
        raise ValueError("Detached X/Y statistical group.")
    for r in dims.values():
        check_stats(r, rel_tol=1e-6)
    for role in ROLES:
        key = group + ":" + role
        src = owners[key]
        if (src["statistic_id"], src["statistic_role"], src["sample_id"], src["binding_id"]) != (
            group,
            role,
            record["sample_id"],
            key,
        ):
            raise ValueError("Detached bivariate evidence.")
        dataset = fig["datasets"][key]
        d = role[0]
        r = dims[d]
        summary = role.endswith("summary")
        expected = (
            _summary(dims)
            if role == "x_summary"
            else {d: _column(r, [r["mean"]] if summary else r["values"])}
        )
        refs = dataset["provenance"]["sources"]
        if (
            any(dataset["columns"].get(k) != v for k, v in expected.items())
            or refs[0]["rows"] != ([r["summary_row"]] if summary else r["rows"])
            or refs[0]["source_id"] != key
        ):
            raise ValueError("Statistical projection differs from jointly bound evidence.")
        if (
            role == "x_summary"
            and refs[1:] != fig["datasets"][group + ":y_summary"]["provenance"]["sources"]
        ):
            raise ValueError("Detached Y summary reference.")


def paired(fig, group):
    dims = fig["statistics"][group]["dimensions"]
    x, y = (
        fig["datasets"][group + ":" + d + "_replicates"]["provenance"]["sources"][0] for d in "xy"
    )
    origins = {
        s["statistic_role"]: s["source_group"]
        for s in fig["sources"]
        if s.get("statistic_id") == group
    }
    return (
        origins["x_replicates"] == origins["y_replicates"]
        and x["sha256"] == y["sha256"]
        and x["table_selection"]["sheet"] == y["table_selection"]["sheet"]
        and x["rows"] == y["rows"]
        and x["column_indices"]["specimen_id"] == y["column_indices"]["specimen_id"]
        and dims["x"]["specimens"] == dims["y"]["specimens"]
    )
