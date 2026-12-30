"""Joint evidence from measured replicates and a separately prepared summary."""

from sciplot_core.rendering_contract.registry import unified
from itertools import pairwise
from math import isclose, sqrt
from statistics import mean, stdev

from sciplot_core.rendering_contract.quantities import (
    canonical_unit,
    header,
    normalize_label,
    unit_suffix,
)
from .contracts import resolve_axis, rule_for
from .tables import ScopedSource, snapshot, index_for, number
from .prepare import only_keys, binding_object

KEYS = ("sample_id", "condition", "component", "quantity")


def _rows(options, fields, unit, cache):
    only_keys(options, {"source", "sheet", "unit", "sha256", *KEYS, *fields})
    table = snapshot(options["source"], options.get("sheet"), cache)
    if "sha256" in options and table.sha256 != options["sha256"]:
        raise ValueError("Statistics source digest differs.")
    cols = {k: index_for(table.headers, options[k]) for k in (*KEYS, *fields) if k in options}
    if len(set(cols.values())) != len(cols):
        raise ValueError("Map each statistical role to a distinct column.")
    if "unit" in options and canonical_unit(options["unit"]) != unit:
        raise ValueError("Statistical table units differ.")
    for role, idx in cols.items():
        if role not in (*KEYS, "specimen_id", "n"):
            observed = header(table.headers[idx])[1]
            if observed is not None and canonical_unit(observed) != unit:
                raise ValueError(f"Conflicting units for {role}.")
    for n, row in enumerate(table.rows[1:], 1):
        values = {}
        for field, j in cols.items():
            if field in (*KEYS, "specimen_id"):
                if row[j] is None or not str(row[j]).strip():
                    raise ValueError(f"Missing {field} in row {n + 1}.")
                values[field] = str(row[j]).strip()
                if field == "sample_id" and cache.get("normalize_sample_ids"):
                    from .samples import identity

                    values[field] = identity(values[field])
            else:
                values[field] = number(row[j], n, j)
        yield table, cols, n, values


def check_stats(record, *, rel_tol=1e-12):
    values = record["values"]
    n = record["n"]
    roles = record.keys() & {"sd", "sem"}
    if len(roles) != 1:
        raise ValueError("Declare exactly one of sd or sem.")
    spread = roles.pop()
    if record[spread] < 0:
        raise ValueError("Sample SD or SEM cannot be negative.")
    if (
        type(n) is not int
        or n < 2
        or n != len(values)
        or len(set(record["specimens"])) != n
        or len(record["specimens"]) != n
    ):
        raise ValueError("Require n distinct specimen IDs and at least two observations per group.")
    for role, actual in (
        ("mean", mean(values)),
        (spread, stdev(values) / (sqrt(n) if spread == "sem" else 1)),
    ):
        if not isclose(record[role], actual, rel_tol=rel_tol, abs_tol=1e-14):
            raise ValueError(
                f"{record['sample_id']} {role} does not match the full precision replicates. Expected {actual}, found {record[role]}."
            )
    for end, sign in (("low", -1), ("high", 1)):
        if record[end] != record["mean"] + sign * record[spread]:
            raise ValueError(f"Expected full precision mean ± {spread.upper()} endpoint {end}.")


def check_box(record, summary):
    """Boxes are external evidence. Never infer quartiles while rebinding a table."""
    required = ("whisker_low", "q1", "median", "q3", "whisker_high")
    if not isinstance(summary, dict) or not {"mean", *required} <= summary.keys():
        raise ValueError("Boxes require external quartiles and whiskers for each sample.")
    values = record["values"]
    positions = [min(values), *(summary[k] for k in required), max(values)]
    if not isclose(summary["mean"], record["mean"], rel_tol=1e-12, abs_tol=1e-14) or any(
        not a <= b for a, b in pairwise(positions)
    ):
        raise ValueError("External box differs from the bound specimens.")


def statistical_axis(binding, cache):
    title, inline = header(binding["quantity"])
    observed = [inline]
    for kind, fields in (
        ("summary", ("mean", "sd", "sem", "low", "high")),
        ("replicates", ("value",)),
    ):
        options = binding[kind]
        table = snapshot(options["source"], options.get("sheet"), cache)
        observed.append(options.get("unit"))
        for field in fields:
            if field in options:
                observed.append(header(table.headers[index_for(table.headers, options[field])])[1])
    return resolve_axis(
        "categorical",
        rule_for("categorical")[1],
        "y",
        title,
        binding.get("unit"),
        observed,
        binding,
    )


def join(binding, cache, *, rel_tol=1e-12):
    groups, wide, repeats, _ = _join(binding, cache, rel_tol)
    return groups, wide, repeats


def _join(binding, cache, rel_tol=1e-12):
    binding_object(binding, joint=True)
    only_keys(
        binding,
        {"summary", "replicates", "quantity", "unit", "unit_unreported", "n", "order", "boxes"},
    )
    axis = statistical_axis(binding, cache)
    unit = axis["unit"]
    summary, replicates = binding["summary"], binding["replicates"]
    if (
        not {"sample_id", "mean"} <= summary.keys()
        or len(summary.keys() & {"sd", "sem"}) != 1
        or not {"sample_id", "specimen_id", "value"} <= replicates.keys()
    ):
        raise ValueError("Bind sample_id, mean, sd or sem, specimen_id and value explicitly.")
    if set(summary) & set(KEYS) != set(replicates) & set(KEYS) or ("low" in summary) != (
        "high" in summary
    ):
        raise ValueError("Map identical group keys and paired endpoints.")

    def key(row):
        if row.get("quantity", binding["quantity"]) != binding["quantity"]:
            raise ValueError("Mismatched response quantity.")
        return tuple(row.get(k) for k in KEYS)

    groups = {}
    for table, cols, n, row in _rows(
        summary, ("mean", "sd", "sem", "n", "low", "high"), unit, cache
    ):
        k = key(row)
        if k in groups:
            raise ValueError("Duplicate summary group.")
        count = row.get("n", binding.get("n"))
        if (
            type(count) not in (int, float)
            or count != int(count)
            or binding.get("n", count) != count
        ):
            raise ValueError("Declare an integer sample size n or a summary n column.")
        row.update(
            quantity=binding["quantity"],
            n=int(count),
            unit=unit,
            values=[],
            specimens=[],
            rows=[],
            summary_row=n,
        )
        spread = row.get("sd", row.get("sem"))
        row.setdefault("low", row["mean"] - spread)
        row.setdefault("high", row["mean"] + spread)
        groups[k] = row
        wide = table, cols
    for table, cols, n, row in _rows(replicates, ("specimen_id", "value"), unit, cache):
        k = key(row)
        if k not in groups:
            raise ValueError("Replicate group has no matching summary.")
        group = groups[k]
        group["values"].append(row["value"])
        group["specimens"].append(row["specimen_id"])
        group["rows"].append(n)
        repeats = table, cols
    if not groups:
        raise ValueError("Empty statistics binding.")
    for group in groups.values():
        check_stats(group, rel_tol=rel_tol)
    sequence = [r["sample_id"] for r in groups.values()]
    if "order" in binding and binding["order"] not in (sequence, list(dict.fromkeys(sequence))):
        raise ValueError("Summary group order differs from the sample contract.")
    return list(groups.values()), wide, repeats, axis


def source(table, indices, rows, key, columns, record, quantity, options, group, role):
    ref = dict(
        source_id=key,
        sha256=table.sha256,
        rows=rows,
        column_indices=indices,
        table_selection=dict(
            sheet=table.sheet,
            header_rows=[0],
            data_start_row=min(rows),
            data_end_row=max(rows) + 1,
            unit_row=None,
            sample_row=None,
        ),
    )
    ds = dict(id=key, columns=columns, provenance=dict(sources=[ref], transforms=[]))
    src = dict(
        dataset_id=key,
        binding_id=key,
        sample_id=record["sample_id"],
        file=table.name,
        y_quantity=quantity,
        sample=record["sample_id"],
        statistic_id=group,
        statistic_role=role,
    )
    if role in ("summary", "replicates", "x_summary", "x_replicates", "y_summary", "y_replicates"):
        missing = {
            field: table.headers[idx]
            for field, idx in indices.items()
            if field in ("mean", "sd", "sem", "low", "high", "value")
            and not header(table.headers[idx])[1]
        }
        if missing:
            src["statistic_headers"] = missing
    if isinstance(options["source"], ScopedSource):
        path = options["source"]
        src["relative_path"] = path.path.relative_to(path.root).as_posix()
    return ds, src


def statistical_view(binding_id, binding, options, contract, cache, samples):
    from .figure import axis_pair, marks
    from sciplot_core.plot_grammar.authoring import single_view_figure
    from sciplot_core.rendering_contract.projection import specimen_style
    from .panel import set_presentation

    only_keys(
        options,
        {
            "id",
            "bindings",
            "rule_id",
            "limits",
            "ticks",
            "placement",
            "projection",
            "marks",
            "legend",
            "legend_columns",
            "container",
            "axis_layout",
            "panel_label",
            "axis_break",
            "y_label",
            "bar_panel_fraction",
        },
    )
    groups, wide, repeats, axis = _join(binding, cache)
    from .categories import GROUPS, boxes_for

    if "marks" in options and options["marks"] not in GROUPS:
        raise ValueError("Choose grouped_bars, grouped_boxes or grouped_points.")
    grouped = len({r.get("condition") for r in groups}) > 1
    if "marks" in options and not grouped:
        raise ValueError("Grouped statistics require multiple conditions.")
    quantity = binding["quantity"]
    unit = groups[0]["unit"]
    supplied = options.get("projection", {})
    if not isinstance(supplied, dict):
        raise ValueError("projection must be a JSON object of statistical marks.")
    is_box = options.get("marks") == "grouped_boxes" or (unified(contract) and supplied.get("box"))
    projection = {
        "bar": True,
        "errorbar": True,
        "points": False,
        "box": False,
        **({"box": True, "bar": False, "errorbar": False} if is_box else {}),
        **(
            {"points": True, "bar": False, "errorbar": False}
            if options.get("marks") == "grouped_points"
            else {}
        ),
        **({"points": True} if unified(contract) and is_box else {}),
        **supplied,
    }
    only_keys(projection, {"bar", "errorbar", "points", "box", "error_color"})
    if any(type(v) is not bool for k, v in projection.items() if k != "error_color") or not any(
        projection[k] for k in ("bar", "errorbar", "points", "box")
    ):
        raise ValueError("Select one or more statistical marks.")
    data, sources, layers, records = {}, [], [], {}
    categories = []
    colors = {}
    for index, r in enumerate(groups, 1):
        sample = r["sample_id"]
        profile = samples.get(sample, {})
        label = profile.get("legend_label", sample)
        category = profile.get("category_label", sample)
        if grouped:
            label = r["condition"]
        elif r.get("condition") or r.get("component"):
            suffix = " ".join(str(r[k]) for k in ("condition", "component") if k in r)
            category += " " + suffix
            label += " " + suffix
        if category not in categories:
            categories.append(category)
        slot = categories.index(category) + 1
        palette_slot = colors.setdefault(label if grouped else category, len(colors))
        group = f"{binding_id}:g{index}"
        records[group] = r
        for kind, (table, cols), rows, values in [
            ("summary", wide, [r["summary_row"]], [r["mean"]]),
            ("replicates", repeats, r["rows"], r["values"]),
        ]:
            key = group + ":" + kind
            columns = dict(
                x=dict(label="Sample", unit="", values=[slot] * len(rows)),
                y=dict(label=normalize_label(quantity, unit=unit), unit=unit, values=values),
            )
            if kind == "summary":
                for edge in ("low", "high"):
                    columns["y_" + edge] = dict(
                        label=edge + unit_suffix(unit), unit=unit, values=[r[edge]]
                    )
            ds, src = source(
                table, cols, rows, key, columns, r, quantity, binding[kind], group, kind
            )
            if grouped:
                src["condition"] = label
            data[key] = ds
            sources.append(src)
            ident = "layer:" + key
            if kind == "summary":
                symbols = marks(
                    ident, options, "bar", columns, {}, contract=contract, slots=len(groups)
                )
                if unified(contract):
                    for mark in symbols:
                        if mark["type"] == "errorbar":
                            mark["style"].pop("line_color", None)
                enabled = [m for m in symbols if projection[m["type"]]]
                if not enabled:
                    enabled = [symbols[0]]
                show = projection["bar"] or projection["errorbar"]
                if "error_color" in projection:
                    for mark in enabled:
                        if mark["type"] == "errorbar":
                            mark.pop("auto_contrast", None)
                            mark["style"]["line_color"] = projection["error_color"]
            else:
                enabled = []
                if projection["box"]:
                    summary = boxes_for(
                        binding.get("boxes", {}), sample, label if grouped else None
                    )
                    check_box(r, summary)
                    enabled = marks(
                        ident,
                        dict(boxes={sample: summary}),
                        "box",
                        columns,
                        {},
                        contract=contract,
                        position=slot,
                    )[1:]
                if projection["points"] or not enabled:
                    enabled.append(
                        dict(id=ident + ":points", type="point", style=specimen_style(contract))
                    )
                show = projection["points"] or projection["box"]
            mapping = dict(x="x", y="y")
            if any(m["type"] == "errorbar" for m in enabled):
                mapping.update(y_low="y_low", y_high="y_high")
            layers.append(
                dict(
                    id=ident,
                    binding_id=key,
                    dataset_id=key,
                    sample_id=sample,
                    **({"condition_name": label} if grouped else {}),
                    **({"palette_slot": palette_slot} if unified(contract) else {}),
                    x_scale="scale:x",
                    y_scale="scale:y",
                    mapping_semantics=dict(x="category", y=quantity),
                    mappings=mapping,
                    marks=enabled,
                    style={},
                    z_order=len(layers),
                    visible=show,
                    **(
                        {"specimens": True}
                        if kind == "replicates"
                        and (projection["points"] or unified(contract))
                        and not projection["box"]
                        else {}
                    ),
                    role="measurement",
                    label=label,
                    legend=dict(visible=False, label=label),
                )
            )
    coords = dict(
        x=dict(quantity="category", unit="", label="Sample", direction="ascending", scale="linear"),
        y=dict(
            quantity=quantity,
            unit=unit,
            label=options.get("y_label", axis["label"]),
            direction="ascending",
            scale="linear",
        ),
    )
    pairs = [
        axis_pair(
            role,
            coord,
            [d["columns"] for d in data.values()],
            dict(zero_y=projection["bar"]),
            categories,
            {},
        )
        for role, coord in coords.items()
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
    return dict(
        spec=spec, sources=sources, datasets=data, rule_id="categorical", statistics=records
    )
