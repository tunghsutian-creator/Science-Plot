"""Freeze a rectangular table once. Physical projections never replace measured cells."""

from sciplot_core.plot_grammar.continuous import COLOR_OPTIONS
from sciplot_core.rendering_contract.quantities import header, canonical_unit
from .prepare import only_keys
from .tables import number
from .statistical_binding import source
from . import alluvial, parallel

RULES = {"alluvial_flow": alluvial, "alluvial": alluvial, "parallel_coordinates": parallel}


def normalize(req):
    if "views" not in req:
        panel = {"name", "panel_size", "min_width_mm", "script", "bindings", "samples"}
        req["views"] = [dict(id="main", **{k: req.pop(k) for k in list(req) if k not in panel})]
    if "min_width_mm" not in req:
        req.setdefault("panel_size", "180x100")
    bindings = req.setdefault("bindings", {})
    for view in req["views"]:
        rule = view.get("rule_id")
        if rule not in RULES:
            continue
        key = view["id"]
        if "records" in view:
            records = view.pop("records")
            if records is True:
                records = {}
            if isinstance(records, str):
                records = dict(table=records)
            only_keys(records, {"table", "sheet", "source", "sha256", "sample_id"})
            if records.keys() & view.keys():
                raise ValueError("Declare the records source only once.")
            view.update(records)
        if ("table" in view) == ("source" in view) or key in bindings:
            raise ValueError("Use a distinct source or named record table per view.")
        raw = {
            k: view.pop(k)
            for k in ("source", "sheet", "table", "sha256", "derived", "label")
            if k in view
        }
        mapping, options = RULES[rule].settings(view)
        bindings[key] = dict(raw, columns=mapping, record_plot=options)
        allowed = {"id", "placement", "rule_id", "panel_label"}
        only_keys(view, allowed | (COLOR_OPTIONS if "color" in mapping else set()))
        view.update(
            rule_id="geometry",
            record_plot=True,
            legend=False,
            layers=[dict(binding_id=key, marks=["point"])],
        )


def bind(table, key, raw, mapping):
    options = raw["record_plot"]
    headers = table.headers
    ids, text, info = RULES[options["kind"]].columns(headers, mapping, options)
    if not all(headers) or len(set(headers)) != len(headers):
        raise ValueError("Use distinct nonempty record headers.")
    if (
        len({v for k, v in ids.items() if k != "color"}) != len(ids.keys() - {"color"})
        or ids.get("color") == ids["x"]
    ):
        raise ValueError("Bind distinct columns for samples, axes and flow roles.")
    rows = list(range(1, len(table.rows)))
    # Also retain unplotted columns, including a target not used as an axis.
    for j in range(len(headers)):
        if j not in ids.values():
            ids[f"extra{j}"] = j
    units = {a["column"]: a["unit"] for a in info.get("axes", [])}
    cols = {}
    dictionaries = {}
    for k, j in ids.items():
        title = headers[j]
        unit = units.get(k, canonical_unit(header(title)[1] or ""))
        if k not in text:
            try:
                values = [number(table.rows[i][j], i, j) for i in rows]
            except ValueError:
                if not k.startswith("extra"):
                    raise
                text.add(k)
        if k in text:
            labels = [table.rows[i][j] for i in rows]
            if not k.startswith("extra") and any(v is None or not str(v).strip() for v in labels):
                raise ValueError(f"Missing {title} in the record table.")
            labels = ["" if v is None else str(v).strip() for v in labels]
            codes = {name: i for i, name in enumerate(dict.fromkeys(labels))}
            dictionaries[k] = list(codes)
            values = [codes[s] for s in labels]
            unit = ""
        cols[k] = dict(label=title, unit=unit, values=values)
    if "color" in ids:
        for k, j in ids.items():
            if k != "color" and j == ids["color"]:
                info["color_column"] = k
                cols["color"]["unit"] = cols[k]["unit"]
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
    info["dictionaries"] = dictionaries
    src.update(record_plot=info, dictionaries=dictionaries, space="data")
    from sciplot_core.plot_grammar.record_plot import records

    records(info, cols)
    return ds, src


def setup(view, src):
    view["record_plot"] = src["record_plot"]
    view["container"]["frame_sides"] = dict.fromkeys(("top", "bottom", "left", "right"), False)
    for axis in view["axes"]:
        axis.update(
            visible=False, label_visible=False, ticks_visible=False, tick_labels_visible=False
        )
    (layer,) = view["layers"]
    layer["mappings"] = {k: k for k in layer["mappings"] if k in ("x", "y", "color")}
