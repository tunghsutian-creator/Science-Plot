"""Bind measured groups once. External summaries are optional evidence."""

from itertools import pairwise

from sciplot_core.rendering_contract.registry import unified

from sciplot_core.rendering_contract.quantities import (
    canonical_unit,
    header,
    normalize_label,
    unit_suffix,
)
from .contracts import resolve_axis, rule_for
from .observations import box_method, box_summary, matches, moments
from .tables import ScopedSource, snapshot, index_for, number
from .prepare import only_keys, binding_object, STAT_FIELDS, view_hint

KEYS = ("sample_id", "condition", "component", "quantity")


def _rows(options, fields, unit, cache):
    only_keys(
        options,
        {"source", "sheet", "unit", "sha256", *KEYS, *fields},
        hint=f"Column roles: {', '.join((*KEYS, *fields))}.",
    )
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


def _summary(record):
    values = record["values"]
    n = record["n"]
    if (
        type(n) is not int
        or n < 2
        or n != len(values)
        or len(set(record["specimens"])) != n
        or len(record["specimens"]) != n
    ):
        raise ValueError("Require n distinct specimen IDs and at least two observations per group.")
    return moments(values)


def _computed(record, stats, definition):
    return dict(
        sd=stats["sd"],
        sem=stats["sem"],
        box=box_summary(record["values"], stats["mean"], definition),
        method="Arithmetic mean, sample SD (n-1), SEM = SD / sqrt(n), " + box_method(definition),
    )


def check_stats(record, definition="iqr"):
    if record.get("summary_only"):
        if record["values"] or record["rows"] or record["specimens"]:
            raise ValueError("A supplied summary has no measured rows.")
        if record.get("n") is not None and record["n"] < 1:
            raise ValueError("Sample size must be positive.")
        if "low" in record and not record["low"] <= record["mean"] <= record["high"]:
            raise ValueError("The interval must enclose its mean.")
        if not record.keys() & {"sd", "sem"}:
            return
        stats = record
    else:
        stats = _summary(record)
    roles = record.keys() & {"sd", "sem"}
    if len(roles) != 1:
        raise ValueError("Declare exactly one of sd or sem.")
    spread = roles.pop()
    if record[spread] < 0:
        raise ValueError("Sample SD or SEM cannot be negative.")
    if "computed" in record and record["computed"] != _computed(record, stats, definition):
        raise ValueError("Computed statistics differ from the frozen observations.")
    for role in ("mean", spread):
        if not matches(record[role], stats[role]):
            raise ValueError(
                f"{record['sample_id']} {role} does not match the replicates. Expected {stats[role]}, found {record[role]}."
            )
    for end, sign in (("low", -1), ("high", 1)):
        if not matches(record[end], record["mean"] + sign * record[spread]):
            raise ValueError(f"Expected mean ± {spread.upper()} endpoint {end}.")


def check_box(record, summary):
    required = ("whisker_low", "q1", "median", "q3", "whisker_high")
    if not isinstance(summary, dict) or not set(required) <= summary.keys():
        raise ValueError("Boxes require quartiles and whiskers for each sample.")
    values = record["values"]
    positions = [summary[k] for k in required]
    if values:
        positions = [min(values), *positions, max(values)]
    if not matches(summary.get("mean", record["mean"]), record["mean"]) or any(
        not a <= b for a, b in pairwise(positions)
    ):
        raise ValueError("External box differs from the bound specimens.")


def bound_box(record, binding, condition):
    from .categories import boxes_for

    if "boxes" in binding:
        summary = boxes_for(binding["boxes"], record["sample_id"], condition)
        check_box(record, summary)
        if record.get("external_box", summary) != summary:
            raise ValueError("External box differs from the supplied summary.")
        return summary
    if "computed" in record:
        return record["computed"]["box"]
    return box_summary(record["values"], record["mean"], binding.get("whisker_definition", "iqr"))


def _long_columns(table, *, summary=False):
    roles = (
        (*KEYS, "mean", "sd", "sem", "low", "high", "n")
        if summary
        else ("sample_id", "specimen_id", "value", "condition")
    )
    for i, name in enumerate(table.headers):
        key = header(name)[0].casefold()
        if key in ("sample", "specimen"):
            key += "_id"
        if key in roles:
            yield key, i


def repeated_values(req, cache):
    """Leave ordinary category rows and explicitly bound alternate columns alone."""
    table = snapshot(req["source"], req.get("sheet"), cache)
    cols = dict(_long_columns(table))
    if len(cols) != len(table.headers) or not {"sample_id", "value"} <= cols.keys():
        return False
    for field, role in (("x", "sample_id"), ("y", "value"), ("condition", "condition")):
        if field in req and index_for(table.headers, req[field]) != cols.get(role):
            return False
    return repeated_groups(table, cols)


def repeated_groups(table, cols):
    """Repeated group keys alone never establish specimen independence."""
    keys = [cols[k] for k in ("sample_id", "condition") if k in cols]
    return len({tuple(row[j] for j in keys) for row in table.rows[1:]}) < len(table.rows) - 1


def _long_table(options, cache, *, summary=False):
    """Only the declared long-table vocabulary has implicit selectors."""
    table = snapshot(options["source"], options.get("sheet"), cache)
    selectors = dict(options)
    for key, index in _long_columns(table, summary=summary):
        if key in options:
            continue
        if key in selectors:
            raise ValueError(f"Choose one {key} column.")
        selectors[key] = index
    return selectors


def statistical_axis(binding, cache):
    title, inline = header(binding["quantity"])
    observed = [inline]
    for kind, fields in (
        ("summary", ("mean", "sd", "sem", "low", "high")),
        ("replicates", ("value",)),
    ):
        if kind not in binding:
            continue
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


def join(binding, cache):
    groups, wide, repeats, _ = _join(binding, cache)
    return groups, wide, repeats


def _join(binding, cache):
    binding_object(binding)
    only_keys(
        binding,
        STAT_FIELDS,
        hint=f"Binding fields: {', '.join(sorted(STAT_FIELDS))}. Put projection on the view.",
    )
    summary = binding.get("summary")
    replicates = binding.get("replicates")
    definition = binding.get("whisker_definition", "iqr")
    if "whisker_definition" in binding and (
        definition not in ("iqr", "minmax") or "boxes" in binding or replicates is None
    ):
        from .contracts import invalid_field

        raise invalid_field(
            "whisker_definition",
            "Use whisker_definition iqr or minmax only for native boxes from replicates.",
            definition,
            ["iqr", "minmax"] if replicates and "boxes" not in binding else "omit",
        )
    if summary is None:
        if replicates is None:
            raise ValueError("Bind replicates or a summary table.")
        replicates = _long_table(replicates, cache)
    elif not summary.keys() & {"mean", "sample_id"}:
        summary = _long_table(summary, cache, summary=True)
        binding = dict(binding, summary=summary)
    if "quantity" not in binding:
        source = replicates or summary
        table = snapshot(source["source"], source.get("sheet"), cache)
        column = source.get("value" if replicates else "mean", "Value" if replicates else "Mean")
        binding = dict(binding, quantity=header(table.headers[index_for(table.headers, column)])[0])
    if not isinstance(binding["quantity"], str) or not binding["quantity"].strip():
        raise ValueError("Name the measured quantity.")
    if replicates is not None and not {"sample_id", "value"} <= replicates.keys():
        raise ValueError(
            "Map sample_id and value or use Sample and Value headers. "
            'Example {"replicates":{"source":"prepared/raw.csv","sample_id":0,"specimen_id":1,"value":2}}'
        )
    if summary is not None:
        if not {"sample_id", "mean"} <= summary.keys() or len(summary.keys() & {"sd", "sem"}) > 1:
            raise ValueError("Bind sample_id, mean and at most one of sd or sem.")
        if ("low" in summary) != ("high" in summary) or (
            replicates is not None and summary.keys() & set(KEYS) != replicates.keys() & set(KEYS)
        ):
            raise ValueError("Map identical group keys and paired endpoints.")
    error = binding.get("error_definition", "SEM" if summary and "sem" in summary else "SD")
    if (
        error not in ("SD", "SEM")
        or summary
        and error.lower() not in summary
        and (replicates or "error_definition" in binding)
    ):
        raise ValueError("Use SD or SEM matching the bound uncertainty.")
    axis = statistical_axis(dict(binding, replicates=replicates) if replicates else binding, cache)
    unit = axis["unit"]

    def key(row):
        if row.get("quantity", binding["quantity"]) != binding["quantity"]:
            raise ValueError("Mismatched response quantity.")
        return tuple(row.get(k) for k in KEYS)

    def group(row):
        return dict(
            **{k: row[k] for k in KEYS if k in row and k != "quantity"},
            quantity=binding["quantity"],
            unit=unit,
            values=[],
            specimens=[],
            rows=[],
        )

    groups = {}
    wide = repeats = None
    if summary is not None:
        for table, cols, n, row in _rows(
            summary, ("mean", "sd", "sem", "n", "low", "high"), unit, cache
        ):
            k = key(row)
            if k in groups:
                raise ValueError("Duplicate summary group.")
            groups[k] = {**group(row), **row, "summary_row": n}
            wide = table, cols
    measured = (
        _rows(replicates, ("specimen_id", "value"), unit, cache) if replicates is not None else ()
    )
    for table, cols, n, row in measured:
        k = key(row)
        if k not in groups:
            if summary is not None:
                raise ValueError("Replicate group has no matching summary.")
            groups[k] = group(row)
        record = groups[k]
        record["values"].append(row["value"])
        record["rows"].append(n)
        record["specimens"].append(row.get("specimen_id", str(len(record["rows"]))))
        if "specimen_id" not in row:
            record["observation_ids"] = "group_row_order"
        repeats = table, cols
    if not groups:
        raise ValueError("Empty statistics binding.")
    for record in groups.values():
        count = record.get("n", binding.get("n"))
        if replicates is None:
            record["summary_only"] = True
        elif count is None:
            count = len(record["values"])
        if count is not None and (
            type(count) not in (int, float)
            or count != int(count)
            or binding.get("n", count) != count
        ):
            raise ValueError("Declare an integer sample size n or a summary n column.")
        record["n"] = int(count) if count is not None else None
        if summary is None:
            stats = _summary(record)
            record.update(mean=stats["mean"], computed=_computed(record, stats, definition))
            record[error.lower()] = stats[error.lower()]
        if error.lower() in record:
            spread = record[error.lower()]
            record.setdefault("low", record["mean"] - spread)
            record.setdefault("high", record["mean"] + spread)
        if summary is not None:
            check_stats(record)
    result = list(groups.values())
    grouped = len({r.get("condition") for r in result}) > 1
    if "boxes" in binding and (summary is None or replicates is None):
        for record in result:
            record["external_box"] = bound_box(
                record, binding, record.get("condition") if grouped else None
            )
    sequence = [r["sample_id"] for r in result]
    if "order" in binding:
        order = binding["order"]
        if summary is None and len(order) == len(set(sequence)) and set(order) == set(sequence):
            positions = {sid: i for i, sid in enumerate(order)}
            conditions = cache.get("paper_conditions")
            if grouped and conditions:
                from sciplot_core.rendering_contract.palettes import condition_order

                condition_order((r["condition"] for r in result), conditions)
                result.sort(key=lambda r: conditions.index(r["condition"]))
            result.sort(key=lambda r: positions[r["sample_id"]])
        elif order not in (sequence, list(dict.fromkeys(sequence))):
            raise ValueError("Summary group order differs from the sample contract.")
    return result, wide, repeats, axis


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
    if "condition" in record:
        src["condition"] = record["condition"]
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


def _projection(options, contract, grouped, repeats, interval, external_boxes):
    """Resolve the existing defaults once, independently of observation and trial IDs."""
    from .categories import GROUPS

    if "marks" in options and options["marks"] not in (*GROUPS, "bar", "box", "point"):
        raise ValueError(
            "Choose bar, box, point, grouped_bars, grouped_boxes or grouped_points. "
            "For ordered means use marks=grouped_points and connect=true on the view."
        )
    choice = options.get("marks", "bar")
    if choice in GROUPS and not grouped:
        raise ValueError("Grouped statistics require multiple conditions.")
    main = GROUPS.get(choice, choice)
    supplied = options.get("projection", {})
    if not isinstance(supplied, dict):
        raise ValueError("projection must be a JSON object of statistical marks.")
    if supplied.keys() & {"connect", "connect_means", "mean_line"}:
        raise ValueError("Move connect=true out of projection onto the categorical view or figure.")
    connected = options.get("connect", False)
    if type(connected) is not bool and connected not in ("mean", "median"):
        raise ValueError("Use connect=true for ordered means. Specimen pairing is not supported.")
    box = main == "box" or unified(contract) and supplied.get("box", False)
    bars = main == "bar" and not box
    projection = {
        "bar": bars,
        "errorbar": (bars or connected and not box) and interval,
        "points": main == "point"
        and (not connected or repeats)
        or bool(unified(contract) and box and repeats),
        "box": box,
        **supplied,
    }
    if connected is True and projection["box"]:
        raise ValueError('Choose connect="mean" or "median" for a box plot.')
    if connected == "median" and not projection["box"]:
        raise ValueError("A median guide needs a visible box with a bound median.")
    if connected and projection["box"] and (not repeats or projection["bar"]):
        raise ValueError("Use a box with replicates and no bar for a center guide.")
    if not repeats and (projection["points"] or projection["box"] and not external_boxes):
        raise ValueError(
            "A summary has no measured points. Supply external boxes or bind replicates."
        )
    if projection["errorbar"] and not interval:
        raise ValueError("The summary does not report an interval.")
    only_keys(
        projection,
        {"bar", "errorbar", "points", "box", "error_color"},
    )
    if any(type(v) is not bool for k, v in projection.items() if k != "error_color") or not (
        connected or any(projection[k] for k in ("bar", "errorbar", "points", "box"))
    ):
        raise ValueError("Select one or more statistical marks.")
    return projection, ("replicates" if connected == "median" else "summary" if connected else None)


def statistical_view(
    binding_id, binding, options, contract, cache, samples, *, prior=None, joined=None
):
    from sciplot_core.rendering_contract.projection import specimen_style
    from .categories import VIEW_FIELDS, categorical_spec
    from .figure import marks

    from sciplot_core.plot_document.errors import DocumentError, at

    only_keys(
        options,
        VIEW_FIELDS,
        hint=view_hint(options)
        or "Put quantity, unit and summary or replicates on one binding and projection on the categorical view.",
    )
    try:
        if joined is None:
            joined = {}
        if binding_id not in joined:
            joined[binding_id] = _join(binding, cache)
        groups, wide, repeats, axis = joined[binding_id]
    except DocumentError as exc:
        for issue in exc.issues:
            field = issue.get("field")
            if field:
                role = next(
                    (k for k in ("replicates", "summary") if field in binding.get(k, {})), None
                )
                issue["field"] = at(role or "", field)
                issue["binding_id"] = binding_id
        raise
    if prior is not None:
        # A new row order cannot exchange the two conditions of a sample.
        def identity(record):
            return tuple(record.get(k) for k in KEYS)

        indexed = {identity(r): r for r in groups}
        try:
            groups = [
                indexed[identity(prior[f"{binding_id}:g{i}"])] for i in range(1, len(groups) + 1)
            ]
        except KeyError as exc:
            raise ValueError("Changing group keys requires a new declaration.") from exc
    grouped = len({r.get("condition") for r in groups}) > 1
    quantity, unit = groups[0]["quantity"], groups[0]["unit"]
    projection, center = _projection(
        options, contract, grouped, bool(repeats), "low" in groups[0], "boxes" in binding
    )
    data, sources, layers, records = {}, [], [], {}
    categories = []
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
        group = f"{binding_id}:g{index}"
        records[group] = r
        parts = [
            ("summary", wide or repeats, [r["summary_row"]] if wide else r["rows"], [r["mean"]])
        ]
        if repeats:
            parts.append(("replicates", repeats, r["rows"], r["values"]))
        for kind, (table, cols), rows, values in parts:
            key = group + ":" + kind
            columns = dict(
                x=dict(label="Sample", unit="", values=[slot] * len(values)),
                y=dict(label=normalize_label(quantity, unit=unit), unit=unit, values=values),
            )
            if kind == "summary" and "low" in r:
                for edge in ("low", "high"):
                    columns["y_" + edge] = dict(
                        label=edge + unit_suffix(unit), unit=unit, values=[r[edge]]
                    )
            ds, src = source(
                table,
                cols,
                rows,
                key,
                columns,
                r,
                quantity,
                binding[kind if wide else "replicates"],
                group,
                kind,
            )
            if kind == "summary" and not wide:
                src["input_role"] = "replicates"
            data[key] = ds
            sources.append(src)
            ident = "layer:" + key
            anchor = kind == center
            if kind == "summary" and (repeats or not projection["box"]):
                symbols = marks(
                    ident,
                    options,
                    "point" if anchor and not projection["bar"] else "bar",
                    columns,
                    {},
                    contract=contract,
                    slots=len(groups),
                )
                enabled = [
                    m for m in symbols if m["type"] == "point" or projection[m["type"]]
                ] or symbols[:1]
                show = anchor or projection["bar"] or projection["errorbar"]
                for mark in enabled:
                    if mark["type"] != "errorbar":
                        continue
                    if "error_color" in projection:
                        mark.pop("auto_contrast", None)
                        mark["style"]["line_color"] = projection["error_color"]
                    elif unified(contract):
                        mark["auto_contrast"] = True
                        mark["style"].pop("line_color", None)
            else:
                enabled = []
                if projection["box"]:
                    summary = bound_box(r, binding, label if grouped else None)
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
                    **({"palette_slot": slot - 1} if unified(contract) else {}),
                    x_scale="scale:x",
                    y_scale="scale:y",
                    mapping_semantics=dict(x="category", y=quantity),
                    mappings=mapping,
                    marks=enabled,
                    style={},
                    z_order=len(layers),
                    visible=show,
                    **({"connected": True} if anchor else {}),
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
    y = dict(quantity=quantity, unit=unit, label=options.get("y_label", axis["label"]))
    spec = categorical_spec(options, contract, layers, data, categories, y, bars=projection["bar"])
    return dict(
        spec=spec, sources=sources, datasets=data, rule_id="categorical", statistics=records
    )
