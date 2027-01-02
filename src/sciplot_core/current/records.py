"""Select declared sample/condition rows without inferring experiments or filling gaps."""

from collections import defaultdict
from statistics import mean
from dataclasses import replace

from sciplot_core.rendering_contract.quantities import catalog, header, canonical_unit
from .contracts import quantity, unit_unreported
from .observations import matches, validate_statistics
from .tables import ScopedSource, Table, normal, number, snapshot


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


def ordered_comparison(table, drawing, groups):
    """Only a confirmed ordering of single observations can use the linked shorthand."""
    from .tables import index_for

    for role, name in (("x", "Sample"), ("condition", "Condition")):
        if index_for(table.headers, drawing.get(role, name)) != _field(
            table.headers, name, required=True
        ):
            raise ValueError(f"Select the {name} column for {role}.")
    order = drawing.pop("order", drawing.get("samples"))
    if order is not None and drawing.setdefault("samples", order) != order:
        raise ValueError("Conflicting order and samples.")
    drawing.pop("condition", None)
    for key, field in (("samples", "sample_id"), ("conditions", "condition")):
        observed = list(dict.fromkeys(g[field] for g in groups))
        values = drawing.setdefault(key, observed)
        if (
            not isinstance(values, list)
            or not all(isinstance(s, str) and s for s in values)
            or sorted(values) != sorted(observed)
        ):
            raise ValueError(f"Confirm the complete {key} order for this comparison.")
    if not groups or any(g["rows"] != 1 for g in groups):
        raise ValueError(
            "Require one value per sample and condition. Confirm replicates for means."
        )


def record_groups(table, cache):
    return [
        dict(sample_id=sid, condition=condition, rows=len(indices))
        for (sid, condition), indices in cache[index(table, cache)].items()
    ]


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


def _used(table, key, name, cache):
    """Both linked series and named views contribute to the same coverage report."""
    if name is None:
        return set()
    data_key, selected, _ = cache.setdefault(("selected", name), (key, set(), table))
    if data_key != key:
        raise ValueError("All panels consuming one named table require the same input snapshot.")
    return selected


def _select_rows(
    table, name, cache, sid, condition, *, mask=None, component=False, context="", frozen=False
):
    """Intersect the declared keys before masking. An omitted key must be unambiguous."""
    from .samples import identity

    if component != (_field(table.headers, "Component") is not None):
        raise ValueError(f"{table.name}: match components to an explicit Component column.")
    if cache.get("normalize_sample_ids"):
        sid = identity(sid)
    key = index(table, cache)
    groups = cache[key]
    if sid is not None and (condition is not None or frozen):
        matches = [(sid, condition)] if (sid, condition) in groups else []
    else:
        matches = [
            (s, c)
            for s, c in groups
            if (sid is None or s == sid) and (condition is None or c == condition)
        ]
    if len(matches) != 1:
        available = ", ".join(
            f"{s}/{c or '(no condition)'} ({len(rows)} rows)" for (s, c), rows in groups.items()
        )
        problem = "missing" if not matches else "ambiguous"
        raise ValueError(
            f"{context}{name or table.name}: {problem} {sid or '*'} / {condition or '*'}. "
            f"Available groups: {available}. Select sample_id and condition, use table/groups "
            "to expand series, or all_records=true for an intentional full-table binding."
        )
    sid, condition = matches[0]
    rows = groups[sid, condition]
    if mask is not None:
        rows = _masked_rows(table, key, mask, rows, cache)
    if not rows:
        raise ValueError(
            f"{context}{table.name}: missing {sid} / {condition or '(no condition)'} after row selection."
        )
    _used(table, key, name, cache).update(rows)
    return sid, condition, rows


def _check_specimen(table, rows, context, specimen=None):
    """An identity on a curve cannot replace a selection of actual specimens."""
    observed = None
    for field in ("Specimen", "Specimen ID"):
        col = _field(table.headers, field)
        if col is not None:
            specimens = {
                str(table.rows[n][col]).strip() if table.rows[n][col] is not None else ""
                for n in rows
            }
            if len(specimens) != 1 or any(
                key is not None and key not in specimens for key in (specimen, observed)
            ):
                raise ValueError(
                    context
                    + "A specimen_id is not a row selector. Bind a single measured trajectory."
                )
            (observed,) = specimens
    return observed or None


def select(table, rule, sid, link, cache, *, resolving=False):
    """Return an internal Table view. Its provenance always refers to the input bytes."""
    if "row_samples" in link:
        key = index(table, cache)
        view = _matrix(table, rule, link, cache[key])
        _used(table, key, link["table"], cache).update(view["source"].selection["rows"])
        return view
    sid, condition, rows = _select_rows(
        table,
        link["table"],
        cache,
        sid,
        link.get("component", link["condition"]),
        mask=link.get("row_mask"),
        component="component" in link,
        frozen=not resolving,
    )
    if "component" not in link and condition != link["condition"]:
        if not resolving or link["x"] == "category" or "axes" in link:
            raise ValueError(f"{table.name}: explicitly select condition {condition!r}.")
        link["condition"] = condition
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
        if not bounds and (specimen := _check_specimen(table, rows, f"{table.name} / {sid}: ")):
            details["specimen_id"] = specimen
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


def select_direct_binding(options, cache, *, table_name, binding_id, replay=False):
    """Project a single measured trajectory, keeping the original row and column space."""
    from .link_options import validate_mask

    opts = dict(options)
    context = f"Binding {binding_id!r}: "
    if "where" in opts:
        where = opts.pop("where")
        if not isinstance(where, dict) or not where:
            raise ValueError(context + "Select sample_id and optionally condition.")
        for key, value in where.items():
            field = {"sample": "sample_id", "sample_id": "sample_id", "condition": "condition"}.get(
                normal(key)
            )
            if not field or field in opts and opts[field] != value:
                raise ValueError(
                    context
                    + f"Unsupported or conflicting where.{key}. Use sample_id and condition."
                )
            opts[field] = value
    for field in ("sample_id", "condition"):
        if field in opts and (not isinstance(opts[field], str) or not opts[field].strip()):
            raise ValueError(context + f"Supply a nonempty {field}.")
    whole = opts.pop("all_records", False)
    if (
        type(whole) is not bool
        or whole
        and opts.keys() & {"sample_id", "condition", "specimen_id", "row_mask"}
    ):
        raise ValueError(context + "all_records=true excludes individual identities and row_mask.")
    original = opts["source"]
    table = (
        original if isinstance(original, Table) else snapshot(original, opts.get("sheet"), cache)
    )
    if opts.get("sha256", table.sha256) != table.sha256:
        raise ValueError(context + "The prepared input differs from its requested digest.")
    if _field(table.headers, "Sample") is None:
        if replay or options.keys() & {"where", "row_mask"}:
            raise ValueError(context + "Row selection requires a Sample column.")
        return opts
    if opts.get("sample_row") is not None or opts.get("unit_row") is not None:
        raise ValueError(context + "Use measured records with units in the headers.")
    details = {"record_selection": True}
    if whole:
        rows = list(range(1, len(table.rows)))
        if not rows:
            raise ValueError(context + "No measured rows in the supplied table.")
        _used(table, index(table, cache), table_name, cache).update(rows)
    else:
        if _field(table.headers, "Statistic") is not None:
            raise ValueError(context + "Use an explicit statistics binding for Statistic records.")
        if "row_mask" in opts:
            validate_mask(opts["row_mask"])
        sid, condition, rows = _select_rows(
            table,
            table_name,
            cache,
            opts.get("sample_id"),
            opts.get("condition"),
            mask=opts.pop("row_mask", None),
            context=context,
        )
        if specimen := _check_specimen(table, rows, context, opts.get("specimen_id")):
            details["specimen_id"] = specimen
        opts["sample_id"] = sid
        if condition is not None:
            opts["condition"] = condition
    if isinstance(original, ScopedSource):
        details["relative_path"] = original.path.relative_to(original.root).as_posix()
    trace = dict(rows=rows, start=rows[0], end=rows[-1] + 1, details=details, category_slot=False)
    opts.update(
        source=replace(
            table, rows=[table.headers, *(table.rows[n] for n in rows)], selection=trace
        ),
        unit_row=None,
    )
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
