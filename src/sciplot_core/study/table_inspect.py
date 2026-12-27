"""Read-only preflight from a single prepared source. No study transaction or renderer."""

from hashlib import sha256
from pathlib import Path

from sciplot_core.current import contracts, prepare, tables
from sciplot_core.rendering_contract.quantities import canonical_unit, catalog, header


def _profile(table, index, start, sample_row, unit_row):
    cell = table.rows[0][index]
    raw = "" if cell is None else str(cell)
    title, inline = header(raw.strip())
    row_unit = table.rows[unit_row][index] if unit_row else None
    unit = inline if inline is not None else str(row_unit or "").strip()
    numbers = blanks = invalid = turns = 0
    lo = hi = previous = None
    direction = 0
    strict = True
    for i in range(start, len(table.rows)):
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


def _select(name, rule, names, issues):
    if name == "composite_plot":
        issues.append(
            dict(code="layer_bindings_required", message="Select a measurement rule per layer.")
        )
        return {}
    roles = ("x", "y", "z") if rule.get("marks") == "grid" else ("x", "y")
    keys = [contracts.quantity(name, header(n)[0]) for n in names]
    chosen, missing = {}, []
    for role in roles:
        allowed = set(rule.get(role + "_options", [rule.get(role)])) | {role}
        candidates = [i for i, k in enumerate(keys) if k in allowed]
        if len(candidates) > 1:
            issues.append(
                dict(
                    code="ambiguous_column",
                    axis=role,
                    candidates=candidates,
                    message=f"Select one {role} column explicitly.",
                )
            )
        elif candidates:
            chosen[role] = candidates[0]
        else:
            missing.append(role)
    remaining = [i for i in range(len(names)) if i not in chosen.values()]
    if len(remaining) == len(missing) and len({keys[i] for i in remaining}) != len(remaining):
        issues.append(
            dict(
                code="ambiguous_column",
                candidates=remaining,
                message="Repeated headings require explicit column indices.",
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


def _validate(table, name, rule, selected, columns, unit_row, issues):
    axes = {}
    for role, idx in selected.items():
        col = columns[idx]
        title, inline = header(col["raw_header"].strip())
        observed = [inline]
        if unit_row:
            cell = str(table.rows[unit_row][idx] or "")
            if cell.strip() or rule.get(role) != "custom":
                observed.append(cell)

        def issue(code, message, axis=role, index=idx):
            issues.append(dict(code=code, axis=axis, index=index, message=message))

        try:
            if role == "z" and (not rule.get("z") or rule["y"] == "category"):
                axis = dict(unit=contracts.measurement_unit(name, title, None, observed))
            else:
                axis = prepare.bound_axis({}, name, rule, {}, role, title, observed)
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
            len(rule.get(role + "_options", [])) > 1
            and contracts.quantity(name, title) not in catalog()["axes"]
        ):
            issue("quantity_ambiguous", f"Declare {role}_quantity from {rule[role + '_options']}.")
    return axes


def inspect_table(study, request):
    name = request.get("rule_id")
    if not name or name in catalog()["rules"]:
        return _inspect(study, request)
    from sciplot_core.current import project
    from sciplot_core.rendering_contract import domains

    doc = project.read(study.file)[0] if study.file.is_file() else {}
    with domains.using(doc) as data:
        if name in data["rules"]:
            return _inspect(study, request)
    with domains.using(doc, local=True):
        return _inspect(study, request)


def _inspect(study, request):
    prepare.only_keys(request, {"op", "source", "sheet", "rule_id", "unit_row", "sample_row"})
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
    elif "rule_id" in request:
        name, rule = contracts.rule_for(request["rule_id"])
        result["rule_id"] = name
        selected = _select(name, rule, table.headers, result["diagnostics"])
    indices = selected or dict(enumerate(range(len(table.headers))))
    options = request if len(cells) > 1 else {"unit_row": None}
    start, sr, ur = prepare._metadata(table, indices, options)
    if len(cells) <= start:
        result["diagnostics"].append(dict(code="no_measurements", message="No measurement rows."))
    columns = [_profile(table, i, start, sr, ur) for i in range(len(table.headers))]
    result.update(
        sheet=table.sheet,
        total_rows=len(table.rows),
        row_count=len(table.rows) - start,
        data_start_row=start,
        unit_row=ur,
        sample_row=sr,
        columns=columns,
    )
    if selected:
        result["axes"] = _validate(table, name, rule, selected, columns, ur, result["diagnostics"])
        if not result["diagnostics"]:
            result["mapping"] = selected
    return result
