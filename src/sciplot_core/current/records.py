"""Select declared sample/condition rows without inferring experiments or filling gaps."""

from collections import defaultdict
from statistics import mean
from dataclasses import replace

from sciplot_core.rendering_contract.quantities import catalog, header, canonical_unit
from .contracts import quantity, unit_unreported
from .observations import matches, validate_statistics
from .tables import normal, number


def _field(names, key, *, required=False):
    matches = [i for i, name in enumerate(names) if normal(header(name)[0]) == normal(key)]
    if not matches and not required:
        return None
    if len(matches) != 1 or header(names[matches[0]])[1]:
        raise ValueError(f"Expected one unqualified {key} field.")
    return matches[0]


def _index(table, normalize_ids):
    from .samples import identity

    names = table.headers
    sample = _field(names, "Sample", required=True)
    condition = _field(names, "Condition")
    component = _field(names, "Component")
    if component is not None:
        if condition is not None:
            raise ValueError("Use Component separately from Condition.")
        condition = component
    rows = defaultdict(list)
    for n, row in enumerate(table.rows[1:], 1):
        sid = identity(row[sample]) if normalize_ids else row[sample]
        group = row[condition] if condition is not None else None
        if not isinstance(sid, str) or not sid.strip() or sid.strip() != sid:
            raise ValueError(f"{table.name} row {n + 1}: a Sample ID is required.")
        if component is not None and not group:
            raise ValueError(f"{table.name} row {n + 1}: missing Component.")
        if group not in (None, "") and (not isinstance(group, str) or group != group.strip()):
            raise ValueError(f"{table.name} row {n + 1}: supply a text Condition.")
        rows[(sid, group or None)].append(n)
    return rows


def index(table, cache):
    """Share the exact validated row groups with sample discovery and selection."""
    key = ("records", table.sha256, table.sheet)
    if key not in cache:
        cache[key] = _index(table, cache.get("normalize_sample_ids", False))
    return key


def _channel(table, rule, link, role):
    key = link[role]
    policy = catalog()["rules"][rule]
    custom = policy.get(role) == "custom" or (role == "z" and rule == "heatmap")
    if key not in catalog()["axes"] and not custom:
        raise ValueError(f"Select a controlled quantity, received {key!r}.")
    indices = [
        i
        for i, name in enumerate(table.headers)
        if name == link.get("headings", {}).get(role, name) and quantity(rule, *header(name)) == key
    ]
    if key == "offset_heat_flow" and len(indices) > 1:
        indices = [
            i for i in indices if quantity("dsc_curve", header(table.headers[i])[0]) != "heat_flow"
        ]
    if len(indices) != 1:
        raise ValueError(f"{table.name}: expected one {key} column, found {len(indices)}.")
    i = indices[0]
    unit = header(table.headers[i])[1]
    if (
        unit is None
        and role + "_unit" not in link.get("units", {})
        and not unit_unreported(link, role)
    ):
        raise ValueError(
            f"{table.name}: give {key} a unit in its header. "
            f'Use (1) or {role}_unit="1" for dimensionless data.'
        )
    return i


def _summary(table, rows, col, sid, link, kind):
    names = table.headers
    # Preserve the declared unit even when a custom channel has a bare heading.
    observed = header(names[col])[1]
    unit = canonical_unit(link.get("units", {}).get("y_unit", observed))
    condition = link["condition"]
    parts = {}
    stats = {}
    values, observations = [], []
    stat = _field(names, "Statistic", required=True)
    for n in rows:
        label = table.rows[n][stat]
        val = number(table.rows[n][col], n, col)
        if label == "value":
            values.append(val)
            observations.append(n)
        elif label in parts:
            raise ValueError(f"{table.name}/{sid}: duplicate statistic {label}.")
        else:
            parts[label] = n
            stats[label] = val
    detail = {"statistic_rows": {**parts, "value": observations}}
    if kind == "box":
        keys = ("whisker_low", "q1", "median", "q3", "whisker_high")
        if set(stats) != {*keys, "mean"} or len(values) < 2:
            raise ValueError(
                f"{sid}: supply measured values, external whiskers, quartiles, median and mean."
            )
        order = [min(values), *(stats[k] for k in keys), max(values)]
        if sorted(order) != order or not matches(stats["mean"], mean(values)):
            raise ValueError(
                f"{sid}: box order, range or supplied mean differs from the measurements."
            )
        detail["boxes"] = {sid: stats}
        if link.get("review_panel"):
            detail["box_review"] = {sid: dict(sample_id=sid, condition=condition, values=values)}
        return observations, detail, {}
    if set(stats) != {"mean", "sd"}:
        raise ValueError(f"{sid}: use mean, sd and repeated value rows for a summary bar.")
    record = dict(values=values, unit=unit, sample_id=sid, condition=condition, **stats)
    validate_statistics(record)
    detail["statistics"] = {sid: record}
    detail["interval"] = "mean ± sample SD"
    return (
        [parts["mean"]],
        detail,
        {"low": stats["mean"] - stats["sd"], "high": stats["mean"] + stats["sd"]},
    )


def _matrix(table, rule, link, index):
    """Project named rows onto an existing scalar grid. Never interpolate or repeat cells."""
    names = table.headers
    x = _channel(table, rule, link, "x")
    z = _channel(table, rule, link, "z")
    y = _field(names, "Sample", required=True)
    if _field(names, "Statistic") is not None:
        raise ValueError("A map takes one measurement per coordinate.")
    if rule == "heatmap":
        title, observed = header(names[z])
        unit = canonical_unit(link.get("units", {}).get("z_unit", observed))
        if observed is not None and canonical_unit(observed) != unit:
            raise ValueError("The map unit differs from the supplied colour scale.")
        label = title
    else:
        label, unit = catalog()["axes"][link["z"]][:2]
        if canonical_unit(header(names[z])[1]) != unit:
            raise ValueError("The map unit differs from the controlled colour scale.")
    slots = {}
    for i, sample in enumerate(link["row_samples"], 1):
        rows = index.get((sample, link["condition"]))
        if not rows:
            raise ValueError(f"{table.name}: missing heatmap sample {sample}.")
        slots.update(dict.fromkeys(rows, i))
    ordered = sorted(slots)
    raw = [[names[x], "Sample", f"{label} ({unit or 1})"]]
    raw.extend([table.rows[n][x], slots[n], table.rows[n][z]] for n in ordered)
    trace = dict(
        rows=ordered,
        columns=dict(x=x, y=y, z=z),
        start=ordered[0],
        end=ordered[-1] + 1,
        details={},
    )
    return dict(source=replace(table, rows=raw, selection=trace), unit_row=None, x=0, y=1, z=2)


def _masked_rows(table, key, mask, rows, cache):
    """Membership comes from prepared data, never from axis limits or display rounding."""
    name = "Mask:" + mask
    ident = ("mask", key, mask)
    if ident not in cache:
        if table.headers.count(name) != 1:
            raise ValueError(f"{table.name}: expected one {name} column.")
        col = table.headers.index(name)
        keep = set()
        for n, row in enumerate(table.rows[1:], 1):
            flag = row[col]
            if isinstance(flag, bool) or flag not in ("0", "1", 0, 1):
                raise ValueError(f"{table.name} row {n + 1}: {name} must be 0 or 1.")
            if flag in ("1", 1):
                keep.add(n)
        cache[ident] = keep
    return [n for n in rows if n in cache[ident]]


def select(table, rule, sid, link, cache):
    """Return an internal Table view. Its provenance always refers to the input bytes."""
    key = index(table, cache)
    ident = ("selected", link["table"])
    if ident not in cache:
        cache[ident] = (key, set(), table)
    data_key, selected, _ = cache[ident]
    if data_key != key:
        raise ValueError("All panels consuming one named table require the same input snapshot.")
    if "row_samples" in link:
        view = _matrix(table, rule, link, cache[key])
        selected.update(view["source"].selection["rows"])
        return view
    condition = link.get("component", link["condition"])
    if ("component" in link) != (_field(table.headers, "Component") is not None):
        raise ValueError(f"{table.name}: match components to an explicit Component column.")
    rows = cache[key].get((sid, condition), [])
    if "row_mask" in link:
        rows = _masked_rows(table, key, link["row_mask"], rows, cache)
    if not rows:
        raise ValueError(
            f"{table.name}: missing {sid} / {condition or '(no condition)'} after row selection."
        )
    selected.update(rows)
    names = table.headers
    if "axes" in link:
        from .radar import select_radar

        return select_radar(table, sid, link, rows)
    if field := link.get("segment_column"):
        col = _field(names, field, required=True)
        parts = [str(table.rows[n][col]).strip().lower() for n in rows]
        if set(parts) - {"model", "extension"} or parts.count("model") < 2:
            raise ValueError("Use model and extension with at least two model observations.")
        start = parts.index("model")
        stop = start + parts.count("model")
        if "extension" in parts[start:stop]:
            raise ValueError("Supply a contiguous model segment.")
        link["model_span"] = [start, stop]
    details = {}
    start, end = rows[0], rows[-1] + 1
    columns = {"y": _channel(table, rule, link, "y")}
    opts = {"unit_row": None}
    if link["x"] == "category":
        columns["x"] = _field(names, "Sample", required=True)
        col = columns["y"]
        bounds = {}
        if _field(names, "Statistic") is not None:
            rows, details, bounds = _summary(table, rows, col, sid, link, link["form"])
        elif len(rows) != 1 or link["form"] == "box":
            raise ValueError(f"{sid}: supply one value or an explicit Statistic column.")
        if "bounds" in link:
            if bounds or len(rows) != 1:
                raise ValueError("Absolute bounds require a single measurement without SD.")
            for k, name in zip(("low", "high"), link["bounds"], strict=True):
                matches = [i for i, h in enumerate(names) if header(h)[0] == name]
                if len(matches) != 1 or canonical_unit(
                    header(names[matches[0]])[1]
                ) != canonical_unit(header(names[col])[1]):
                    raise ValueError(f"Check interval column and unit: {name}.")
                columns["y_" + k] = matches[0]
                bounds[k] = number(table.rows[rows[0]][matches[0]], rows[0], matches[0])
            details["interval"] = "absolute bounds"
        details["category_ids"] = {sid: sid}
        raw = [
            ["Sample", names[col], *bounds],
            *[[sid, table.rows[n][col], *bounds.values()] for n in rows],
        ]
        opts.update(x=0, y=1)
        if bounds:
            opts.update(low=2, high=3)
            columns.setdefault("y_low", col)
            columns.setdefault("y_high", col)
    else:
        bounds = {}
        if link.get("statistic") == "mean":
            rows, evidence, bounds = _summary(table, rows, columns["y"], sid, link, "bar")
            details.update(
                statistic_rows=evidence["statistic_rows"],
                mean_evidence=evidence["statistics"][sid],
                interval=evidence["interval"],
            )
        elif _field(names, "Statistic") is not None:
            raise ValueError(
                "Use a measurements table or explicitly select statistic=mean for summary points."
            )
        columns["x"] = _channel(table, rule, link, "x")
        if "z" in link:
            columns["z"] = _channel(table, rule, link, "z")
        opts.update(columns)
        if link["y"] == "offset_heat_flow":
            measured = [
                i
                for i, h in enumerate(names)
                if i != columns["y"] and quantity("dsc_curve", header(h)[0]) == "heat_flow"
            ]
            if len(measured) == 1:
                opts["raw_y"] = measured[0]
        raw = [names, *(table.rows[n] for n in rows)]
        if bounds:
            raw = [[*names, *bounds], *[[*row, *bounds.values()] for row in raw[1:]]]
            opts.update(low=len(names), high=len(names) + 1)
            columns.update(y_low=columns["y"], y_high=columns["y"])
    trace = dict(rows=rows, columns=columns, start=start, end=end, details=details)
    return dict(source=replace(table, rows=raw, selection=trace), **opts)


def _format_groups(groups):
    return ", ".join(
        f"{sid}/{cond} ({len(rows)} rows)" if cond is not None else f"{sid} ({len(rows)} rows)"
        for (sid, cond), rows in groups.items()
    )


def select_direct_binding(table, options, cache, *, table_name, binding_id):
    """Filter a records table binding by sample_id/condition/where or reject ambiguity."""
    from .samples import identity
    from .tables import Table, snapshot

    opts = dict(options)
    where = opts.pop("where", None)
    all_records = opts.pop("all_records", False)
    if type(all_records) is not bool:
        raise ValueError(f"Binding {binding_id!r}: all_records must be a boolean.")
    if where is not None:
        if not isinstance(where, dict) or not where:
            raise ValueError(
                f"Binding {binding_id!r}: where must be a nonempty object, e.g. "
                '{"Sample":"E0"} or {"Sample":"E0","Condition":"33%"}.'
            )
        for raw_key, value in where.items():
            key_norm = normal(str(raw_key))
            if key_norm in ("sample", "sample_id"):
                if "sample_id" in opts and opts["sample_id"] != value:
                    raise ValueError(
                        f"Binding {binding_id!r}: conflicting sample_id and where.{raw_key}."
                    )
                opts["sample_id"] = value
            elif key_norm in ("condition", "component"):
                if "condition" in opts and opts["condition"] != value:
                    raise ValueError(
                        f"Binding {binding_id!r}: conflicting condition and where.{raw_key}."
                    )
                opts["condition"] = value
            else:
                raise ValueError(
                    f"Binding {binding_id!r}: unsupported where key {raw_key!r}. "
                    "Use Sample (or sample_id) and optional Condition (or Component)."
                )
    if isinstance(table, Table) and table.selection:
        return opts
    resolved = table if isinstance(table, Table) else snapshot(table, opts.get("sheet"), cache)
    if _field(resolved.headers, "Sample") is None:
        if where is not None:
            raise ValueError(
                f"Binding {binding_id!r}: table {table_name!r} has no Sample column for where filtering."
            )
        return opts
    key = index(resolved, cache)
    groups = cache[key]
    if not groups:
        raise ValueError(f"Binding {binding_id!r}: records table {table_name!r} has no data rows.")
    if all_records:
        if "sample_id" in opts or "condition" in opts:
            raise ValueError(
                f"Binding {binding_id!r}: omit sample_id/condition when all_records=true."
            )
        return opts
    sid = opts.get("sample_id")
    cond = opts.get("condition")
    if sid is None:
        if len(groups) == 1:
            (only_sid, only_cond), matched_rows = next(iter(groups.items()))
            if cond is not None and cond != only_cond:
                raise ValueError(
                    f"Binding {binding_id!r} references records table {table_name!r}, but no rows "
                    f"match condition={cond!r}. Available groups: {_format_groups(groups)}."
                )
            trace = dict(
                rows=matched_rows,
                columns=None,
                start=matched_rows[0],
                end=matched_rows[-1] + 1,
                details={},
                category_slot=False,
            )
            opts["source"] = replace(
                resolved,
                rows=[resolved.headers, *(resolved.rows[n] for n in matched_rows)],
                selection=trace,
            )
            return opts
        raise ValueError(
            f"Binding {binding_id!r} references multi-group records table {table_name!r} "
            f"({len(groups)} groups, {sum(len(r) for r in groups.values())} rows: "
            f"{_format_groups(groups)}) without selecting a sample. "
            "Specify sample_id (and condition if needed) on the binding, use top-level "
            "table/groups to expand all groups, or set all_records=true for an intentional full-table plot."
        )
    if not isinstance(sid, str) or not sid.strip():
        raise ValueError(f"Binding {binding_id!r}: sample_id must be a nonempty string.")
    lookup_sid = identity(sid) if cache.get("normalize_sample_ids") else sid
    matches = [
        (group_key, rows)
        for group_key, rows in groups.items()
        if group_key[0] == lookup_sid and (cond is None or group_key[1] == cond)
    ]
    if not matches:
        cond_text = f", condition={cond!r}" if cond is not None else ""
        raise ValueError(
            f"Binding {binding_id!r} references records table {table_name!r}, but no rows match "
            f"sample_id={sid!r}{cond_text}. Available groups: {_format_groups(groups)}."
        )
    if len(matches) > 1:
        matched_map = dict(matches)
        raise ValueError(
            f"Binding {binding_id!r} references records table {table_name!r} with multiple "
            f"conditions for sample_id={sid!r}: {_format_groups(matched_map)}. "
            "Specify condition on the binding (or use top-level table/groups)."
        )
    (_, matched_cond), matched_rows = matches[0]
    trace = dict(
        rows=matched_rows,
        columns=None,
        start=matched_rows[0],
        end=matched_rows[-1] + 1,
        details={},
        category_slot=False,
    )
    opts["source"] = replace(
        resolved,
        rows=[resolved.headers, *(resolved.rows[n] for n in matched_rows)],
        selection=trace,
    )
    if matched_cond is not None:
        opts["condition"] = matched_cond
    return opts


def coverage(cache, profiles):
    """A typo on a single record must not silently drop an observation."""
    excluded = []
    for key, item in cache.items():
        if key[0] != "selected":
            continue
        source, used, key_table = item
        for (sid, condition), rows in cache[source].items():
            unused = sum(n not in used for n in rows)
            if not unused:
                continue
            if (
                sid not in profiles
                or condition is not None
                and _field(key_table.headers, "Component") is None
                and condition
                not in (cache.get("paper_conditions") or profiles[sid].get("conditions", {}))
            ):
                raise ValueError(
                    f"{key[1]} row {rows[0] + 1}: undeclared sample or condition {sid} / {condition}."
                )
            excluded.append(dict(table=key[1], sample_id=sid, condition=condition, rows=unused))
    return excluded
