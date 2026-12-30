"""Read-only preflight from a single prepared source. No study transaction or renderer."""

from hashlib import sha256
from pathlib import Path

from sciplot_core.current import contracts, curve_review, prepare, tables
from sciplot_core.current.perceptual_review import constant_runs
from sciplot_core.rendering_contract.quantities import canonical_unit, catalog, header


def _profile(table, index, rows, sample_row, unit_row, *, grouped=False):
    cell = table.rows[0][index]
    raw = "" if cell is None else str(cell)
    title, inline = header(raw.strip())
    row_unit = table.rows[unit_row][index] if unit_row else None
    unit = inline if inline is not None else str(row_unit or "").strip()
    numbers = blanks = invalid = turns = 0
    lo = hi = previous = None
    direction = 0
    strict = True
    first = last = None
    for i in rows:
        value = table.rows[i][index]
        if value is None or not str(value).strip():
            blanks += 1
            direction, previous = 0, None
            continue
        try:
            value = tables.number(value, i, index)
        except ValueError:
            invalid += 1
            direction, previous = 0, None
            continue
        lo = value if lo is None else min(lo, value)
        hi = value if hi is None else max(hi, value)
        if not numbers:
            first = value
        last = value
        numbers += 1
        if previous is not None:
            step = (value > previous) - (value < previous)
            if not step:
                strict = False
            elif direction and direction != step:
                turns += 1
            direction = step or direction
        previous = value
    complete = not blanks and not invalid
    order = "non_monotonic"
    if numbers > 1 and complete and strict and not turns:
        order = "strictly_increasing" if direction > 0 else "strictly_decreasing"
    if grouped:
        return dict(
            index=index,
            numeric_count=numbers,
            first=first,
            last=last,
            range=[lo, hi] if numbers else None,
            monotonicity=order,
            turns=turns,
        )
    return dict(
        index=index,
        raw_header=raw,
        title=title,
        unit=unit,
        canonical_unit=canonical_unit(unit),
        sample=str(table.rows[sample_row][index] or "") if sample_row else None,
        numeric_count=numbers,
        blank_count=blanks,
        invalid_count=invalid,
        range=[lo, hi] if numbers else None,
        all_positive=bool(complete and numbers and lo > 0),
        monotonicity=order,
        turns=turns,
    )


_SELECT_HINT = (
    "Pass x/y to table_inspect to test a pair, or bind x/y directly in study_propose "
    "(use quantity ID or header name for paper.tables records)."
)


def _select(name, rule, names, issues, selectors, group):
    if name == "composite_plot":
        issues.append(
            dict(code="layer_bindings_required", message="Select a measurement rule per layer.")
        )
        return {}
    roles = ("x", "y", "z") if rule.get("marks") == "grid" else ("x", "y")
    if "z" in selectors and "z" not in roles:
        raise ValueError("Use z only for a grid rule.")
    keys = [contracts.quantity(name, *header(n)) for n in names]
    chosen = {r: tables.index_for(names, selectors[r]) for r in roles if r in selectors}
    if len(set(chosen.values())) != len(chosen) or group in chosen.values():
        raise ValueError("Choose distinct measurement and grouping columns.")
    missing = []
    for role in roles:
        if role in chosen:
            continue
        allowed = set(rule.get(role + "_options", [rule.get(role)])) | {role}
        candidates = [
            i
            for i, k in enumerate(keys)
            if k in allowed and i != group and i not in chosen.values()
        ]
        if len(candidates) > 1:
            issues.append(
                dict(
                    code="ambiguous_column",
                    axis=role,
                    candidates=candidates,
                    message=_SELECT_HINT,
                )
            )
        elif candidates:
            chosen[role] = candidates[0]
        else:
            missing.append(role)
    remaining = [i for i in range(len(names)) if i != group and i not in chosen.values()]
    if len(remaining) == len(missing) and len({keys[i] for i in remaining}) != len(remaining):
        issues.append(
            dict(
                code="ambiguous_column",
                candidates=remaining,
                message="Repeated headings require explicit column indices. " + _SELECT_HINT,
            )
        )
    if (
        not issues
        and len(remaining) == len(missing)
        and (
            len(missing) == 1
            or all(rule.get(r, "custom") == "custom" for r in missing)
            or all(keys[i] in catalog()["axes"] for i in remaining)
        )
    ):
        chosen.update(zip(missing, remaining, strict=True))
    else:
        for role in missing:
            issues.append(
                dict(
                    code="missing_column",
                    axis=role,
                    candidates=remaining,
                    message=f"Select {role} for {name} from {names}.",
                )
            )
    return chosen


def _validate(table, name, rule, selected, columns, unit_row, issues, request):
    axes = {}
    for role, idx in selected.items():
        col = columns[idx]
        title, inline = header(col["raw_header"].strip())
        observed = [inline]
        if unit_row:
            cell = str(table.rows[unit_row][idx] or "")
            if cell.strip():
                observed.append(cell)

        def issue(code, message, axis=role, index=idx):
            issues.append(dict(code=code, axis=axis, index=index, message=message))

        try:
            if role == "z" and (not rule.get("z") or rule["y"] == "category"):
                axis = dict(unit=contracts.measurement_unit(name, title, None, observed))
            else:
                axis = prepare.bound_axis({}, name, rule, request, role, title, observed)
                if role + "_label" in request:
                    contracts._check_axis(
                        name,
                        dict(axis, dimension=role),
                        dict(id="axis:" + role, label=axis["label"]),
                    )
        except ValueError as exc:
            issue("unit_conflict" if "unit" in str(exc).lower() else "quantity_conflict", str(exc))
            continue
        axes[role] = axis
        if axis.get("quantity") == "category":
            continue
        if col["blank_count"] or col["invalid_count"] or not col["numeric_count"]:
            issue("incomplete_column", f"Column {idx} needs finite measurements throughout.")
        elif axis.get("scale") == "log" and not col["all_positive"]:
            issue("log_nonpositive", f"Column {idx} contains a nonpositive value on a log axis.")
        elif (
            role + "_quantity" not in request
            and len(rule.get(role + "_options", [])) > 1
            and contracts.quantity(name, title, col["canonical_unit"]) not in catalog()["axes"]
        ):
            issue("quantity_ambiguous", f"Declare {role}_quantity from {rule[role + '_options']}.")
    return axes


def _groups(result, table, group, explicit, rows, sr, ur, x):
    if group is None:
        return {None: rows}
    groups = {}
    for i in rows:
        cell = table.rows[i][group]
        key = "" if cell is None else str(cell).strip()
        if not key:
            result["diagnostics"].append(
                dict(code="missing_group", index=group, row=i, message=f"Missing group at row {i}.")
            )
            return {}
        groups.setdefault(key, []).append(i)
    if not groups or not explicit and len(groups) == len(rows):
        return groups
    # Preserve indices, but do not label identifiers and text status fields
    # as non-monotonic measurement series in every group.
    measured = {c["index"] for c in result["columns"] if c["numeric_count"] and c["index"] != group}
    result.update(
        grouped_by=table.headers[group],
        row_counts={k: len(v) for k, v in groups.items()},
        groups={
            key: dict(
                row_count=len(indices),
                columns=[
                    _profile(table, c, indices, sr, ur, grouped=True) if c in measured else None
                    for c in range(len(table.headers))
                ],
            )
            for key, indices in groups.items()
        },
    )
    for c in result["columns"]:
        if c["index"] not in measured:
            continue
        c["per_group_max_turns"] = max(
            g["columns"][c["index"]]["turns"] for g in result["groups"].values()
        )
    if x in measured:
        result["per_group_max_turns"] = result["columns"][x]["per_group_max_turns"]
    return groups


def _review(result, table, groups, x, y):
    def read(i, j):
        try:
            return tables.number(table.rows[i][j], i, j)
        except ValueError:
            return None

    def quantity(role, j):
        if role in result.get("axes", {}):
            return result["axes"][role]["quantity"]
        col = result["columns"][j]
        return contracts.quantity("ordinary_xy", col["title"], col["canonical_unit"])

    mode = curve_review.kind(result.get("rule_id"), quantity("x", x), quantity("y", y))
    if mode == "relaxation":
        result.setdefault("advice", []).append(curve_review.relaxation())
        mode = None
    traces = []
    for sample, rows in groups.items():
        if not mode and len(rows) < 20:
            continue
        xs, ys = ([read(i, j) for i in rows] for j in (x, y))
        identity = dict(sample_id=sample, index=y, column=table.headers[y])
        for warning in constant_runs(xs, ys):
            result.setdefault("warnings", []).append(dict(warning, **identity))
        if mode:
            traces.append((xs, ys, rows, identity))
    result["diagnostics"].extend(curve_review.windows(mode, traces))


def inspect_table(study, request):
    name = request.get("rule_id")
    generic = (
        name in ("ordinary_xy", "categorical") or not name and ("x" in request or "y" in request)
    )
    if not generic and (not name or name in catalog()["rules"]):
        return _inspect(study, request)
    from sciplot_core.current import project
    from sciplot_core.rendering_contract import domains

    doc = project.read(study.file)[0] if study.file.is_file() else {}
    with domains.using(doc, local=generic) as data:
        if generic or name in data["rules"]:
            return _inspect(study, request)
    with domains.using(doc, local=True):
        return _inspect(study, request)


def _inspect(study, request):
    prepare.only_keys(
        request,
        {
            "op",
            "source",
            "sheet",
            "rule_id",
            "unit_row",
            "sample_row",
            "x",
            "y",
            "z",
            "group_by",
            "endotherm",
            "exotherm",
            *contracts.AXIS_INPUTS,
            *contracts.AXIS_DISPLAY,
        },
    )
    source = request.get("source")
    if not isinstance(source, str) or Path(source).is_absolute():
        raise ValueError("Supply a relative prepared/ source.")
    path = study.path(source, "prepared")
    raw = path.read_bytes()
    rows = tables.workbook_rows(path, raw)
    sheet = request.get("sheet")
    result = dict(
        source=source,
        sha256=sha256(raw).hexdigest(),
        sheets=list(rows),
        sheet_rows=rows,
        selection_required=bool(len(rows) > 1 and sheet is None),
        mapping={},
        diagnostics=[],
    )
    if result["selection_required"]:
        return result
    sheet, cells = tables.read_rows(path, sheet, raw)
    if not cells or not cells[0]:
        raise ValueError("A prepared table needs a header.")
    expected = len(cells[0])
    unequal = [i for i, row in enumerate(cells) if len(row) != expected]
    if unequal:
        result["diagnostics"].append(
            dict(
                code="row_width_mismatch",
                rows=unequal,
                message=f"Expected {expected} cells per row. Correct the source before binding.",
            )
        )
        for i in unequal:
            cells[i].extend([None] * max(0, expected - len(cells[i])))
    table = tables.Table(path, result["sha256"], sheet, cells)
    selected = {}
    selectors = {k: request[k] for k in ("x", "y", "z") if k in request}
    group = None
    headers = table.headers
    if "group_by" in request or "Sample" in headers:
        group = tables.index_for(headers, request.get("group_by", "Sample"))
    rule = None
    if str(request.get("rule_id")).endswith("_3d"):
        from sciplot_core.current.spatial import RULES

        if request["rule_id"] not in RULES:
            raise ValueError("Unknown spatial rule.")
        # These are user-defined physical quantities. Profile every column, never infer XYZ.
        result["rule_id"] = request["rule_id"]
    elif request.get("rule_id") in (
        "energy_pathway",
        "matrix_plot",
        "alluvial",
        "alluvial_flow",
        "parallel_coordinates",
        "orientation_rose",
        "polar_bar",
        "rose_sector",
    ):
        result["rule_id"] = request["rule_id"]
    elif "rule_id" in request or selectors or request.keys() & contracts.AXIS_INPUTS:
        name, rule = contracts.rule_for(request.get("rule_id", "ordinary_xy"))
        result["rule_id"] = name
        if rule["x"] == "category" and "group_by" not in request:
            group = None
        selected = _select(name, rule, headers, result["diagnostics"], selectors, group)
    if selectors and rule is None:
        raise ValueError("Test x/y with a measurement rule or x/y/z with a grid rule.")
    indices = selected or dict(enumerate(range(len(table.headers))))
    options = request if len(cells) > 1 else {"unit_row": None}
    category = selected.get("x") if rule and rule["x"] == "category" else group
    start, sr, ur = prepare._metadata(table, indices, options, category=category)
    if len(cells) <= start:
        result["diagnostics"].append(dict(code="no_measurements", message="No measurement rows."))
    rows = range(start, len(cells))
    columns = [_profile(table, i, rows, sr, ur) for i in range(len(headers))]
    if "rule_id" not in result or result["rule_id"] in contracts.GENERAL_RULES:
        for col in columns:
            if col["numeric_count"] and not col["unit"] and col["index"] != group:
                candidates = contracts.unit_candidates("ordinary_xy", col["title"])
                if candidates:
                    col["unit_candidates"] = candidates
    result.update(
        sheet=table.sheet,
        total_rows=len(table.rows),
        row_count=len(table.rows) - start,
        data_start_row=start,
        unit_row=ur,
        sample_row=sr,
        columns=columns,
    )
    from sciplot_core.current.display_gaps import diagnostics

    if status := list(diagnostics(table, rows)):
        result["instrument_status"] = status
    series = [c["index"] for c in columns if c["index"] != group and c["numeric_count"]]
    pair = selected
    if "rule_id" not in result and len(series) == 2:
        pair = dict(x=series[0], y=series[1])
    groups = _groups(result, table, group, "group_by" in request, rows, sr, ur, pair.get("x"))
    if selected:
        result["axes"] = _validate(
            table, name, rule, selected, columns, ur, result["diagnostics"], request
        )
        if not result["diagnostics"]:
            result["mapping"] = selected
            if "y" in selected and columns[selected["y"]]["range"]:
                from sciplot_core.current import authoring

                extent = columns[selected["y"]]["range"]
                authoring.display(name, result["axes"], [{"y": {"values": extent}}], request)
    if (
        pair.keys() == {"x", "y"}
        and (rule is None or rule.get("marks", "line") in {"line", "point", "point_line"})
        and not any(a.get("quantity") == "category" for a in result.get("axes", {}).values())
    ):
        from sciplot_core.current import thermal

        thermal.inspect(result, request, table, groups, **pair)
        _review(result, table, groups, **pair)
    return result
