"""Bind external square interactions. Only the positions and labels are encoded here."""

from sciplot_core.rendering_contract.quantities import header, canonical_unit
from sciplot_core.plot_grammar.continuous import COLOR_OPTIONS
from .tables import index_for, number, snapshot
from .prepare import only_keys
from .statistical_binding import source

CHANNELS = dict(row_var="y", col_var="x", value="color", size_value="cell_size", text="cell_text")


def normalize(req, cache):
    if "views" not in req:
        panel = {"name", "panel_size", "min_width_mm", "script", "bindings", "samples"}
        req["views"] = [dict(id="main", **{k: req.pop(k) for k in list(req) if k not in panel})]
    if "min_width_mm" not in req:
        req.setdefault("panel_size", "90x85")
    bindings = req.setdefault("bindings", {})
    for view in req["views"]:
        if view.get("rule_id") != "matrix_plot":
            continue
        key = view["id"]
        if "source" not in view or key in bindings:
            raise ValueError("Supply a distinct prepared source per matrix view.")
        raw = {
            k: view.pop(k) for k in ("source", "sheet", "sha256", "derived", "label") if k in view
        }
        table = snapshot(raw["source"], raw.get("sheet"), cache)
        if "size" in view:
            if "size_value" in view:
                raise ValueError("Choose one matrix size channel.")
            view["size_value"] = view.pop("size")
        mapping = {v: view.pop(k) for k, v in CHANNELS.items() if k in view}
        if not mapping and {"row_var", "col_var", "value"} <= set(table.headers):
            mapping = {v: k for k, v in CHANNELS.items() if k in table.headers}
        if mapping and not {"x", "y", "color"} <= mapping.keys():
            raise ValueError("For long matrices supply row_var, col_var and value.")
        raw.update(
            columns=mapping,
            matrix_plot=dict(wide=not mapping, value_label=view.pop("value_label", "Value")),
        )
        bindings[key] = raw
        config = dict(
            triangle=view.pop("triangle", "split"),
            diagonal=view.pop("diagonal", "labels"),
            decimals=view.pop("decimals", 2),
        )
        only_keys(view, {"id", "rule_id", "placement", "panel_label"} | COLOR_OPTIONS)
        view.setdefault("field_palette", "coolwarm")
        view.update(
            rule_id="geometry",
            matrix_plot=config,
            legend=False,
            aspect="equal",
            y_direction="descending",
            layers=[dict(binding_id=key, marks=["point"])],
        )


def _name(value):
    if value is None or not str(value).strip():
        raise ValueError("A matrix needs nonempty variable names and text.")
    return str(value).strip()


def bind(table, key, raw, mapping):
    rows = list(range(1, len(table.rows)))
    headers = table.headers
    cfg = raw["matrix_plot"]
    dictionaries = {}
    if cfg["wide"]:
        variables = headers[1:]
        order = [_name(table.rows[i][0]) for i in rows]
        if len(variables) != len(rows) or set(variables) != set(order) or headers[0] in variables:
            raise ValueError("Use a square matrix with the same variables on both axes.")
        ids = {"y": 0, **{f"value{j}": j for j in range(1, len(headers))}}
        positions = {var: j for j, var in enumerate(variables, 1)}
        label = _name(cfg["value_label"])
        cols = dict(
            x=dict(label="Column", unit="", values=list(positions.values()) * len(rows)),
            y=dict(
                label=headers[0] or "Variable",
                unit="",
                values=[positions[v] for v in order for _ in variables],
            ),
            color=dict(
                label=label,
                unit=canonical_unit(header(label)[1] or ""),
                values=[
                    number(table.rows[i][j], i, j) for i in rows for j in range(1, len(headers))
                ],
            ),
        )
    else:
        ids = {k: index_for(headers, v) for k, v in mapping.items()}
        if len(set(ids.values())) != len(ids) or len({headers[j] for j in ids.values()}) != len(
            ids
        ):
            raise ValueError("Use distinct named matrix columns.")
        variables = list(dict.fromkeys(_name(table.rows[i][ids["y"]]) for i in rows))
        positions = {var: j for j, var in enumerate(variables, 1)}
        cols = {}
        for k, j in ids.items():
            label = _name(headers[j])
            unit = ""
            if k in ("x", "y"):
                values = [positions.get(_name(table.rows[i][j])) for i in rows]
                if None in values:
                    raise ValueError("The matrix variable sets must match.")
            elif k == "cell_text":
                labels = [_name(table.rows[i][j]) for i in rows]
                codes = {v: p for p, v in enumerate(dict.fromkeys(labels))}
                dictionaries[k] = list(codes)
                values = [codes[v] for v in labels]
            else:
                values = [number(table.rows[i][j], i, j) for i in rows]
                unit = canonical_unit(header(label)[1] or "")
            cols[k] = dict(label=label, unit=unit, values=values)
    from sciplot_core.plot_grammar.matrix_plot import cells

    info = dict(variables=variables, **dictionaries)
    cells(info, cols)
    ds, src = source(
        table,
        ids,
        rows,
        key,
        cols,
        dict(sample_id=raw.get("label", key)),
        header(cols["y"]["label"])[0],
        raw,
        None,
        None,
    )
    for prop in ("statistic_id", "statistic_role", "sample_id"):
        del src[prop]
    src.update(matrix_plot=info, dictionaries=dictionaries, space="data")
    if cfg["wide"]:
        src["matrix_columns"] = list(range(1, len(headers)))
    return ds, src


def setup(spec, options, src):
    (view,) = spec["views"]
    info = src["matrix_plot"]
    view["matrix_plot"] = {**options, **info}
    view["container"]["frame_sides"] = dict.fromkeys(("top", "bottom", "left", "right"), False)
    for axis in view["axes"]:
        axis.update(
            visible=False, label_visible=False, ticks_visible=False, tick_labels_visible=False
        )
    for scale in spec["scales"]:
        hi = len(info["variables"]) + 0.5
        scale.update(
            domain=[0.5, hi],
            domain_rule={
                "minimum": dict(mode="fixed", value=0.5),
                "maximum": dict(mode="fixed", value=hi),
            },
        )


def fields(cols, src):
    """Recover physical row order, including the half not selected for display."""
    names = src["matrix_plot"]["variables"]

    def decode(k):
        return [names[int(v) - 1] for v in cols[k]["values"]]

    if "matrix_columns" in src:
        n = len(names)
        return {
            cols["y"]["label"]: decode("y")[::n],
            **{name: cols["color"]["values"][i::n] for i, name in enumerate(names)},
        }
    return {col["label"]: decode(k) if k in "xy" else col["values"] for k, col in cols.items()}
