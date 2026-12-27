"""Partition a single verified table without changing row identity or measurements."""

from dataclasses import replace
from itertools import product

from sciplot_core.rendering_contract.quantities import header
from .prepare import _metadata, only_keys
from .tables import ScopedSource, Table, index_for, snapshot


def _text(value):
    label = str(value).strip() if value is not None else ""
    if not label:
        raise ValueError("Missing facet level.")
    return label


def _groups(table, factors, raw, cache):
    x, y = (index_for(table.headers, raw[k]) for k in ("x", "y"))
    indices = tuple(index_for(table.headers, f) for f in factors)
    if len(set((x, y, *indices))) != len(indices) + 2:
        raise ValueError("Use distinct facet and measurement columns.")
    start = _metadata(table, {"x": x, "y": y}, raw)[0]
    token = ("facet", table.path, table.sha256, table.sheet, indices, start)
    if token not in cache:
        groups = {}
        for i in range(start, len(table.rows)):
            level = tuple(_text(table.rows[i][j]) for j in indices)
            groups.setdefault(level, []).append(i)
        if not 1 <= len(groups) <= 64:
            raise ValueError("Specify 1–64 nonempty facets.")
        cache[token] = groups
    return start, cache[token]


def _ordered(groups, i, order):
    levels = list(dict.fromkeys(k[i] for k in groups))
    if order is None:
        return levels
    if not isinstance(order, list) or sorted(map(_text, order)) != sorted(levels):
        raise ValueError("Facet order must include each level exactly once.")
    return list(map(_text, order))


def _caption(factor, value):
    quantity, unit = header(factor)
    return f"{quantity} = {value} {unit}" if unit else value


def expand(req, cache):
    (field,) = [k for k in ("facet", "facet_wrap", "facet_grid") if k in req]
    config = req.pop(field)
    only_keys(
        config,
        {
            "by",
            "rows",
            "cols",
            "order",
            "ncol",
            "share_x",
            "share_y",
            "context_traces",
            "strip",
            "strip_style",
            "gap_mm",
        },
    )
    wrapped = "by" in config
    if (wrapped and (field == "facet_grid" or config.keys() & {"rows", "cols"})) or (
        not wrapped
        and (field == "facet_wrap" or "ncol" in config or not {"rows", "cols"} <= config.keys())
    ):
        raise ValueError("Use facet by with optional ncol, or rows and cols.")
    share = {d: config.get("share_" + d, True) for d in "xy"}
    context = config.get("context_traces", False)
    if (
        any(type(v) is not bool for v in (*share.values(), context))
        or context
        and not all(share.values())
    ):
        raise ValueError("Use boolean sharing options. Context traces require both shared axes.")
    strip = config.get("strip", config.get("strip_style", "minimal"))
    gap = config.get("gap_mm", 1.2)
    if strip not in ("bar", "minimal") or type(gap) not in (int, float) or not 0 <= gap <= 30:
        raise ValueError("Use minimal or bar strips and a finite gap_mm from 0 to 30.")
    rule = req.pop("rule_id", "ordinary_xy")
    if rule in ("facet_grid", "facet_wrap"):
        rule = "ordinary_xy"
    marks = req.pop("marks", "line")
    if marks not in ("line", "point", "point_line"):
        raise ValueError("Use lines or points with facet.")
    if not {"x", "y"} <= req.keys() or ("table" in req) == ("source" in req):
        raise ValueError("Declare facet x, y and either source or table.")
    raw = {
        k: req.pop(k)
        for k in (
            "source",
            "table",
            "sheet",
            "sha256",
            "unit_row",
            "x",
            "y",
            "x_quantity",
            "y_quantity",
            "x_unit",
            "y_unit",
        )
        if k in req
    }
    inp = raw
    if "table" in raw:
        named = cache.get("paper_tables", {}).get(raw["table"])
        if not named:
            raise ValueError("Declare the named facet table in paper.tables.")
        inp = named if isinstance(named, dict) else dict(source=named)
    table = snapshot(inp["source"], inp.get("sheet"), cache)
    keys = ["by"] if wrapped else ["rows", "cols"]
    factors = [table.headers[index_for(table.headers, config[k])] for k in keys]
    _, groups = _groups(table, factors, raw, cache)
    order = config.get("order")
    if (not wrapped and order is not None) or isinstance(order, dict):
        only_keys(order, {*keys, *factors})
        order = [order.get(key, order.get(f)) for key, f in zip(keys, factors, strict=True)]
    else:
        order = [order, None]
    levels = [_ordered(groups, i, order[i]) for i in range(len(keys))]
    if wrapped:
        ncol = config.get("ncol", 3)
        if type(ncol) is not int or ncol < 1:
            raise ValueError("Use a positive integer ncol.")
        ncol = min(len(groups), ncol)
    else:
        ncol = len(levels[1])
        if len(groups) != len(levels[0]) * ncol:
            raise ValueError("Supply all factor pairs for a complete facet grid.")
    options = {
        k: req.pop(k)
        for k in (
            "x_label",
            "y_label",
            "x_scale",
            "y_scale",
            "limits",
            "ticks",
            "line_width_pt",
            "marker_size_pt",
            "container",
        )
        if k in req
    }
    only_keys(req, {"name", "panel_size", "min_width_mm", "script", "samples"})
    if "min_width_mm" not in req:
        req.setdefault("panel_size", "180x112.5" if ncol > 3 else "150x112.5")
    views = req["views"] = []
    bindings = req["bindings"] = {}
    for i, values in enumerate(product(*levels)):
        row, col = divmod(i, ncol)
        key = f"facet{i + 1}"
        binding = dict(
            raw,
            label=" · ".join(values),
            facet_filter=dict(factors=factors, values=list(values), levels=levels),
        )
        for f, value in zip(factors, values, strict=True):
            if f.casefold() in {"sample", "sample_id"}:
                binding["sample_id"] = value
        bindings[key] = binding
        caption = dict(style=strip, context_traces=context)
        if wrapped or row == 0:
            caption["top"] = _caption(factors[-1], values[-1])
        if not wrapped and col == ncol - 1:
            caption["right"] = _caption(factors[0], values[0])
        axes = {
            d: dict(label_visible=False, tick_labels_visible=False, ticks_visible=False)
            for d, interior in (("x", i + ncol < len(groups)), ("y", col > 0))
            if share[d] and interior
        }
        views.append(
            dict(
                **options,
                id=key,
                rule_id=rule,
                bindings=[key],
                marks=marks,
                axes=axes,
                placement=dict(row=row, column=col),
                facet_strip=caption,
            )
        )
    req["grid"] = dict(weight_basis="plot", gap_x_mm=gap, gap_y_mm=gap)
    req["share_scales"] = [
        dict(axis=d, views=list(bindings)) for d in "xy" if share[d] and len(views) > 1
    ]


def selected(raw, cache):
    """Repeat the original selector on refresh, rejecting new or missing groups."""
    source = raw["source"]
    table = source if isinstance(source, Table) else snapshot(source, raw.get("sheet"), cache)
    if raw.get("sha256", table.sha256) != table.sha256:
        raise ValueError("The facet source digest has changed.")
    spec = raw["facet_filter"]
    start, groups = _groups(table, spec["factors"], raw, cache)
    key = tuple(spec["values"])
    if set(groups) != set(product(*spec["levels"])) or key not in groups:
        raise ValueError("Changed facet coverage requires a new declaration.")
    rows = groups[key]
    columns = {d: index_for(table.headers, raw[d]) for d in "xy"}
    if any(table.rows[i][c] in ("", None) for i in rows for c in columns.values()):
        raise ValueError("Missing facet measurement.")
    details = dict(factors=dict(zip(spec["factors"], key, strict=True)))
    if isinstance(source, ScopedSource):
        details["relative_path"] = source.path.relative_to(source.root).as_posix()
    subset = replace(
        table,
        rows=table.rows[:start] + [table.rows[i] for i in rows],
        selection=dict(
            rows=rows, columns=columns, start=rows[0], end=rows[-1] + 1, details=details
        ),
    )
    return dict({k: v for k, v in raw.items() if k != "facet_filter"}, source=subset)
