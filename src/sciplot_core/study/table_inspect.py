"""Read-only preflight from a single prepared source. No study transaction or renderer."""

from hashlib import sha256
from pathlib import Path
import re
from urllib.parse import quote

from sciplot_core.current import contracts, curve_review, prepare, records, tables
from sciplot_core.rendering_contract.archetypes import records_example
from sciplot_core.current.perceptual_review import constant_runs
from sciplot_core.rendering_contract.quantities import canonical_unit, catalog, header


def _profile(table, index, rows, sample_row, unit_row, *, grouped=False):
    cell = table.rows[0][index]
    raw = "" if cell is None else str(cell)
    title, inline = header(raw.strip())
    row_unit = table.rows[unit_row][index] if unit_row else None
    unit = inline if inline is not None else str(row_unit or "").strip()
    numbers = blanks = invalid = turns = 0
    examples = []
    lo = hi = previous = None
    direction = 0
    strict = True
    first = last = None
    for i in rows:
        value = table.rows[i][index]
        if value is None or not str(value).strip():
            blanks += 1
            if len(examples) < 3:
                examples.append(dict(row=i, value=""))
            direction, previous = 0, None
            continue
        try:
            value = tables.number(value, i, index)
        except ValueError:
            invalid += 1
            if len(examples) < 3:
                examples.append(dict(row=i, value=str(value)))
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
    evidence = {}
    if numbers and examples:
        from .raw_inspect import excerpt

        for item in examples:
            item["value"] = excerpt(item, item["value"])
        evidence["examples"] = examples
        if blanks + invalid > len(examples):
            evidence["examples_truncated"] = True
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
        **evidence,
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
        return {}, []
    roles = ("x", "y", "z") if rule.get("marks") == "grid" else ("x", "y")
    if "z" in selectors and "z" not in roles:
        raise ValueError("Use z only for a grid rule.")
    keys = [contracts.quantity(name, *header(n)) for n in names]
    chosen, errors = {}, []
    for role, column in selectors.items():
        try:
            chosen[role] = tables.index_for(names, column)
        except ValueError as exc:
            errors.append(f"{role}: {exc}")
    if errors:
        raise ValueError(" ".join(errors))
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
    # Keep the legacy positional trial in mapping, never promote an arbitrary order.
    return chosen, missing if len(missing) > 1 else []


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
                    prepare.check_bound_label(axis, {}, name, rule, request, role, title, observed)
        except ValueError as exc:
            from .proposal_review import details

            exc = prepare.heading_error(exc, col["raw_header"], rule, role)
            for item in details(None, exc, field=role):
                code = "unit_conflict" if "unit" in str(exc).lower() else "quantity_conflict"
                if item.get("field") == role + "_label" or item["code"] == "quantity_conflict":
                    code = item["code"]
                issues.append(dict(item, axis=role, index=idx, code=code))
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


def _special(name):
    """Take role names and example headings from the catalog, never its example positions."""
    from sciplot_core.current import record_plot, rose, spatial
    from sciplot_core.rendering_contract import archetypes

    if name in spatial.RULES:
        recipe = archetypes.match(name) or "scatter_3d"
    elif name in (*record_plot.RULES, *rose.RULES, "matrix_plot", "energy_pathway"):
        recipe = archetypes.match(name)
    else:
        return {}
    selectors, columns = archetypes.table_example(recipe)
    roles = {}
    for key, index in selectors.items():
        if name in spatial.RULES or key == "axes":
            roles[key] = key
        else:
            roles[key] = "Energy" if key == "y" else header(columns[index])[0]
    return roles


def selector_hint(name):
    roles = _special(name) if isinstance(name, str) else {}
    if not roles:
        return "Test x/y by header or zero-based index, plus z only for grids."
    from sciplot_core.current.spatial import RULES

    if name in RULES:
        return f"For {name}, supply x/y/z together by header or zero-based index. For a matrix omit x/y/z and set matrix=true in figures[] at preflight."
    detail = {
        "matrix_plot": " For a square matrix omit selectors and give value_label with units.",
        "energy_pathway": " Use x for steps, y for energy column(s), optional kind_column, records=true for long paths.",
        "parallel_coordinates": " Choose 4–12 ordered axes with a column each.",
    }.get(name, "")
    return (
        f"For {name}, omit x/y/z from table_inspect. Pass source and rule_id. "
        f"Put {', '.join(roles)} in figures[] at preflight.{detail}"
    )


def _special_columns(name, names, table, spec, missing):
    roles = _special(name)
    if (
        name == "matrix_plot"
        and len(table.rows) == len(names)
        and {str(row[0]).strip() for row in table.rows[1:]} == set(table.headers[1:])
    ):
        # A wide square matrix has no field for the unit in the measured cells.
        missing.append("value_label")
        return {i: i for i in range(1, len(names))}
    if name == "energy_pathway" and ("pathway" in names or "sample" in names):
        spec["records"] = True
        if "pathway" in names and "sample" in names:
            missing.append("pathway")
    for field, example in roles.items():
        if field in spec:
            continue
        # Physical axes need a deliberate choice of order. Spatial axes have
        # no prescribed quantities, so never assign Time, Load, etc. by analogy.
        if field == "axes":
            missing.append(field)
            continue
        allowed = {tables.normal(example)}
        if name != "energy_pathway":
            allowed.add(field)
        found = [i for i, title in enumerate(names) if title in allowed]
        if len(found) == 1:
            spec[field] = found[0]
        elif found or field != "kind_column":
            missing.append(field)
    if "axes" in roles:
        return {i: i for i in range(len(names)) if i != spec.get("sample_id")}
    text = {"row_var", "col_var", "source_node", "target_node", "sample_id", "kind_column"}
    if name == "energy_pathway":
        text.add("x")
    return {k: spec[k] for k in roles.keys() - text if k in spec}


def _suggest(result, table, names, source, spec, series, missing):
    """Without a requested rule, offer compatible shapes but never choose a method."""
    from sciplot_core.current.guide import guide
    from sciplot_core.current.statistical_binding import _long_columns, repeated_groups

    series = [
        i for i in series if names[i] not in {"sample", "sample_id", "specimen", "specimen_id", "n"}
    ]
    for kind, value in (("summary", "mean"), ("replicates", "value")):
        fields = list(_long_columns(table, summary=kind == "summary"))
        keys = dict(fields)
        if "sample_id" not in keys:
            continue
        # A named measurement beside specimen IDs needs an explicit value selector.
        if (
            kind == "replicates"
            and len(fields) == len(keys)
            and len(series) == 1
            and not result["unit_row"]
            and not result["sample_row"]
            and repeated_groups(table, keys)
        ):
            if "value" not in keys and "specimen_id" in keys and len(keys) == len(names) - 1:
                j = series[0]
                if j not in keys.values():
                    spec["replicates"] = dict(source, value=j)
                    result["applicable_rules"] = ["categorical"]
                    missing.append("quantity")
                    return {"value": j}
            if "specimen_id" not in keys and (
                ("value" in keys and len(keys) == len(names))
                or (len(names) == 2 and set(keys) == {"sample_id"})
            ):
                j = keys.get("value", series[0])
                example = source if "value" in keys else dict(source, value=j)
                spec.update(source)
                result.update(
                    applicable_rules=["categorical"],
                    binding_hint="Repeated Sample/Value groups. Confirm independence, specimen IDs, quantity and statistic before using replicates. Row order alone is not evidence of independent samples.",
                    binding_example=dict(kind="create", figures=[dict(replicates=example)]),
                )
                missing.extend(["quantity", "measurement_design"])
                return {"value": j}
        if value not in keys or kind == "replicates" and "specimen_id" not in keys:
            continue
        result["applicable_rules"] = ["categorical"]
        missing.append("quantity")
        if kind == "summary" and "value" in names:
            spec.update(source)
            result["binding_hint"] = (
                "Choose replicates for observations or summary for supplied statistics."
            )
            return {i: i for i in series}
        if len(fields) != len(keys) or {"sd", "sem"} <= keys.keys():
            spec.update(source)
            missing.append(kind)
        else:
            # The existing statistical binder already recognizes these exact headers.
            spec[kind] = source
        return {k: j for k, j in fields if k in ("mean", "value", "sd", "sem", "low", "high")}

    spec.update(source)
    candidates = []
    for name in ("matrix_plot", "energy_pathway", "alluvial_flow", "orientation_rose"):
        absent = []
        _special_columns(name, names, table, {}, absent)
        if not absent:
            candidates.append(name)
    if candidates:
        result["applicable_rules"] = candidates
        missing.append("rule_id")
        return {i: i for i in series}

    if len(series) == 2:
        x, y = (table.headers[i] for i in series)
        if all(h and h.isprintable() and len(h) <= 128 for h in (x, y)):
            candidates = guide(dict(x=x, y=y), candidates=True).get("matches", [])
    if (
        candidates
        and len(names) == 2
        and not result["sample_row"]
        and not result["diagnostics"]
        and all(
            result["columns"][i]["unit"]
            and not result["columns"][i]["invalid_count"]
            and not result["columns"][i]["blank_count"]
            for i in series
        )
    ):
        # The caller still chooses the experiment. Try only the shared column mapping.
        example = dict(source, x=series[0], y=series[1])
        if result["unit_row"]:
            example["unit_row"] = result["unit_row"]
        result["binding_example"] = dict(kind="create", figures=[example])
        result["binding_hint"] = (
            "Choose figures[0].rule_id from applicable_rules for the intended experiment."
        )
    if len(series) >= 2:
        candidates.append("ordinary_xy")
    if "sample" in names:
        candidates.append("categorical")
    if set("xyz") <= set(names):
        candidates.extend(["heatmap", "scatter_3d", "surface_3d"])
    result["applicable_rules"] = candidates
    missing.extend(["rule_id", "x", "y"])
    return {i: i for i in series}


def _verify_binding(spec, table, conditions=None):
    """Run the actual binding stage on this snapshot, stopping before layout or rendering."""
    from sciplot_core.current import declaration, linked, project, themes, view_graph

    doc = project.new()
    cache = {(table.path.resolve(), table.sheet): table, "normalize_sample_ids": True}
    contract = themes.active(doc, cache)
    links = None
    if "table" in spec:
        data = {spec["table"]: dict(source=table, layout="records", sheet=table.sheet)}
        cache["paper_conditions"] = conditions
        styles = linked.profiles({}, data, cache, contract=contract)
        doc["paper"] = dict(samples=styles, units={})
        spec, links = linked.expand(spec, data, styles, cache)
        records.coverage(cache, styles)
    else:
        spec = dict(spec, source=table.path)
    panel = declaration.normalize_panel(spec, dict(contract=contract, links=links), cache=cache)
    view_graph.bind_views(panel, doc, cache)


def _table_id(source, sheet):
    """Split on the single literal # before unquoting the relative path and optional tab."""

    def escape(part):
        # Table IDs disallow outer whitespace. Keep ordinary spaces and Unicode readable.
        return re.sub(r"[%#]|^\s|\s\Z", lambda m: quote(m[0]), part)

    path = Path(source)
    key = escape(
        path.relative_to("prepared").as_posix()
        if path.parts[0] == "prepared"
        else "./" + path.as_posix()
    )
    return key if sheet is None else key + "#" + escape(sheet)


def ordered_source(row, config, paper):
    """Use the inspected table ID and the normal Study registration transaction."""
    if not isinstance(row, dict) or "order" not in row or not row.get("rule_id"):
        return
    conditions = row.get("conditions", config.get("conditions", paper.get("conditions")))
    if not conditions or prepare.statistical_request(row, None):
        return
    if "records" in row or "mappings" in row:
        from sciplot_core.current import categories, declaration

        if "records" in row and isinstance(row["records"], dict):
            categories.record_columns(row)
        if "mappings" in row:
            mapped = declaration.direct_mappings(row)
            row.pop("mappings")
            row.update(mapped)
    if (
        "table" in row
        or not {"source", "condition"} <= row.keys()
        or contracts.rule_for(row["rule_id"])[1]["x"] != "category"
    ):
        return
    source = {k: row.pop(k) for k in ("source", "sheet", "sha256") if k in row}
    key = _table_id(source["source"], source.get("sheet"))
    target = dict(source, layout="records")
    if "conditions" not in config and "conditions" not in paper:
        target["conditions"] = conditions
    if config.setdefault("tables", {}).setdefault(key, target) != target:
        raise ValueError(f"Declare one table for {key}.")
    row.update(table=key, conditions=conditions)


def _ordered_example(source, table, drawing, groups):
    records.ordered_comparison(table, drawing, groups)
    drawing.setdefault("marks", "point")
    body = records_example(source, _table_id(source["source"], table.sheet), drawing)
    _verify_binding(body["figures"][0], table, drawing["conditions"])
    return body


def _records_repair(table, row, conditions):
    """Reuse the checked snapshot. Offer a mergeable fragment, never change the request."""
    _, rule = contracts.rule_for(row.get("rule_id"))
    source = {k: row[k] for k in ("source", "sheet") if k in row}
    drawing = {k: v for k, v in row.items() if k not in source}
    if rule["x"] == "category" and "condition" in row:
        if conditions:
            drawing.setdefault("conditions", conditions)
        return _ordered_example(
            source, table, drawing, records.record_groups(table, {"normalize_sample_ids": True})
        )
    if rule.get("marks") == "grid" and rule["y"] == "category":
        example = records_example(source, _table_id(source["source"], table.sheet), drawing)
        _verify_binding(example["figures"][0], table)
        return example


def _profile_example(row, cache):
    """One checked table, distinct sample IDs and identical profile settings only."""
    views = row["views"]
    samples = []
    shared = None
    for view in views:
        if not isinstance(view, dict):
            return
        _, rule = contracts.rule_for(view["rule_id"])
        if rule.get("marks") != "grid" or rule.get("y") != "category":
            return
        drawing = {k: v for k, v in view.items() if k not in {"id", "placement", "bindings"}}
        if "bindings" in view:
            if not isinstance(view["bindings"], list):
                return
            (key,) = view["bindings"]
            mapping = row["bindings"][key]
            if not isinstance(mapping, dict) or mapping.keys() & drawing.keys():
                return
            drawing.update(mapping)
        if "samples" in drawing:
            if not isinstance(drawing["samples"], list):
                return
            (sample,) = drawing.pop("samples")
        else:
            sample = drawing.pop("sample_id")
        if (
            not isinstance(sample, str)
            or sample in samples
            or shared is not None
            and shared != drawing
        ):
            return
        samples.append(sample)
        shared = drawing
    if not shared or "facet" in shared or len(samples) < 2:
        return
    key = shared["table"]
    spec = cache["paper_tables"][key]
    src = spec["source"]
    if spec.get("layout") != "records" or not isinstance(src, tables.ScopedSource):
        return
    source = dict(source=src.path.relative_to(src.root).as_posix())
    if "sheet" in spec:
        source["sheet"] = spec["sheet"]
    panel = {k: v for k, v in row.items() if k not in {"bindings", "views", "grid", "share_scales"}}
    panel.update(shared, samples=samples, facet="horizontal")
    _verify_binding(panel, cache[(src.path, spec.get("sheet"))])
    return records_example(source, key, panel)


def binding_repairs(review, rows, cache):
    """Return the same records binding for a failed declaration as for initial inspection."""
    for row in rows:
        src = row.get("source")
        name = row.get("name")
        if name not in review.origins:
            continue
        issues = [
            i for i in review.issues if i.get("panel_id") == name and i.get("scope") == "panel"
        ]
        if not issues:
            continue
        submitted = review.origins[name][2]
        try:
            if "views" in submitted:
                if not all(
                    re.fullmatch(r"views\[\d+\](?:\.bindings)?", i.get("field", "")) for i in issues
                ):
                    continue
                if example := _profile_example(submitted, cache):
                    issues[0]["binding_example"] = example
                    for issue in issues:
                        issue.update(
                            expected="figure.table",
                            message="Bind the shared profile table on the figure.",
                            repair='If the profiles should share axes, check binding_example and facet="horizontal". Recheck placement before submission.',
                        )
                continue
            issues = [
                i
                for i in issues
                if i.get("field") in {"connect", "order", "figure", "condition", "samples"}
            ]
            if not issues or not isinstance(src, tables.ScopedSource):
                continue
            table = cache.get((src.path, row.get("sheet")))
            if table is None or not isinstance(submitted.get("source"), str):
                continue
            example = _records_repair(table, submitted, cache.get("paper_conditions"))
        except (KeyError, IndexError, TypeError, ValueError):
            # Never prescribe a speculative replacement when the binding itself is invalid.
            continue
        if not example:
            continue
        issues[0]["binding_example"] = example
        for item in issues:
            if item["field"] in {"figure", "samples"}:
                item.update(field="source", actual="source", expected="table")
                if "z" in submitted:
                    item.update(
                        repair='Merge binding_example. For horizontal profiles use facet="horizontal" on one records table with a shared color range.'
                    )
                continue
            item.update(
                expected="samples" if item["field"] == "order" else "records",
                message="Use a named records table for this comparison.",
                repair="Merge binding_example, confirming samples and conditions order. Keep connect for ordered comparisons.",
            )


def _binding(result, request, table, rule, selected, uncertain, series, group):
    from sciplot_core.current import unit_review

    name = result.get("rule_id")
    source = dict(source=result["source"])
    if not result["source"].startswith("prepared/"):
        source["sha256"] = result["sha256"]
    if table.sheet is not None:
        source["sheet"] = table.sheet
    missing = []
    spec = {}
    body = result["binding"] = dict(kind="create", figures=[spec])
    names = [tables.normal(c["title"]) for c in result["columns"]]
    if not name:
        measured = _suggest(result, table, names, source, spec, series, missing)
    else:
        spec.update(rule_id=request.get("rule_id", name))
        spec.update({k: request[k] for k in request if k in _OPTIONS})
        if rule is None:
            spec.update(source, **selected)
            measured = _special_columns(name, names, table, spec, missing)
            if (group is not None or "sample" in names) and not (
                spec.get("records") or "sample_id" in spec
            ):
                missing.append("sample_id")
            if missing:
                result["binding_hint"] = selector_hint(name)
        else:
            roles = "xyz" if rule.get("marks") == "grid" else "xy"
            missing.extend(k for k in roles if k not in selected or k in uncertain)
            spec.update({k: v for k, v in selected.items() if k not in missing})
            measured = {k: v for k, v in selected.items() if rule.get(k) != "category"}
            if group is not None or rule.get("y") == "category":
                if (group is None or names[group] == "sample") and not (
                    result["sample_row"] or result["unit_row"]
                ):
                    key = _table_id(source["source"], table.sheet)
                    spec["table"] = key
                    body["paper_config"] = dict(tables={key: dict(source, layout="records")})
                else:
                    missing.append("sample_id")
            if "table" not in spec:
                spec.update(source)
                if result["unit_row"]:
                    spec["unit_row"] = result["unit_row"]
                from sciplot_core.current.statistical_binding import repeated_values

                if name == "categorical" and repeated_values(
                    dict(spec, source=table.path), {(table.path.resolve(), table.sheet): table}
                ):
                    result["binding_hint"] = (
                        "Repeated Sample/Value rows. Select distinct categories or confirm "
                        "replicates and quantity. For ordered means query connected_means."
                    )
                if "sample" in names and (
                    rule["x"] != "category" or selected.get("x") != names.index("sample")
                ):
                    missing.append("sample_id")

        if set(names) & {"sample_id", "specimen", "specimen_id"} or any(
            d["code"] == "missing_group" for d in result["diagnostics"]
        ):
            missing.append("sample_id")
        if "condition" in names and "table" not in spec:
            missing.append("condition")

    unresolved = set()
    for role, i in measured.items():
        col = result["columns"][i]
        axis = result.get("axes", {}).get(role, {})
        if (
            contracts.unit_unreported(request, str(role))
            or unit_review.issue(
                col["raw_header"],
                axis.get("unit", ""),
                axis.get("quantity"),
                metadata=bool(result["unit_row"] and col["unit"]),
            )
            or col["canonical_unit"] not in catalog()["units"]
        ):
            unresolved.add(i)
    for issue in result["diagnostics"]:
        if issue["code"] == "unit_conflict":
            unresolved.add(issue["index"])
        if issue["code"] == "quantity_ambiguous":
            missing.append(issue["axis"] + "_quantity")
    if unresolved:
        result["unresolved_units"] = sorted(unresolved)
    if (
        missing == ["condition"]
        and rule
        and rule["x"] == "category"
        and result.get("record_groups")
        and all(g["condition"] and g["rows"] == 1 for g in result["record_groups"])
        and "binding_hint" not in result
    ):
        missing = ["samples", "conditions"]
        result["binding_hint"] = (
            "One value per Sample and Condition. Confirm samples and conditions order. "
            "For ordered comparisons only, set connect=true or query single_values."
        )
        if (
            not unresolved
            and not result["diagnostics"]
            and not result["unit_row"]
            and not result["sample_row"]
        ):
            drawing = {k: v for k, v in spec.items() if k not in source}
            try:
                example = _ordered_example(source, table, drawing, result["record_groups"])
            except ValueError as exc:
                result["binding_hint"] = str(exc)
            else:
                missing = [
                    k
                    for k, arg in (("samples", "order"), ("conditions", "conditions"))
                    if arg not in request
                ]
                if not missing:
                    result.update(binding=example, binding_ready=True)
                    del result["binding_hint"]
                    return
                result["binding_example"] = example
                result.pop("binding")
    if (
        missing == ["quantity"]
        and spec.keys() & {"replicates", "summary"}
        and not unresolved
        and not result["diagnostics"]
    ):
        result["binding_example"] = body
        result["binding_hint"] = (
            "Set figures[0].quantity and confirm the statistic and independent specimens."
        )
    if missing:
        result["missing_roles"] = list(dict.fromkeys(missing))
    if missing or unresolved or result["diagnostics"] or "binding_hint" in result:
        return
    try:
        _verify_binding(spec, table)
    except ValueError as exc:
        result["binding_hint"] = str(exc)
        if getattr(exc, "issues", None):
            from .proposal_review import details

            result["diagnostics"].extend(details(None, exc))
            if any(issue["code"] == "ambiguous_status" for issue in result["diagnostics"]):
                result["missing_roles"] = ["quality_flag"]
                result["binding_hint"] = "Choose quality_flag before selecting warning_display."
    else:
        result["binding_ready"] = True
        if "table" in spec and rule and rule.get("y") == "category":
            result["binding_hint"] = (
                'For side-by-side sample profiles set figures[0].facet="horizontal". One table, one shared color range.'
            )


def inspect_table(study, request):
    doc = study.check_inspection()
    name = request.get("rule_id")
    generic = (
        name in ("ordinary_xy", "categorical") or not name and ("x" in request or "y" in request)
    )
    if not generic and (not name or name in catalog()["rules"]):
        return _inspect(study, request)
    from sciplot_core.rendering_contract import domains

    with domains.using(doc, local=generic) as data:
        if generic or name in data["rules"]:
            return _inspect(study, request)
    with domains.using(doc, local=True):
        return _inspect(study, request)


_OPTIONS = {
    "unit_row",
    "sample_row",
    "condition",
    "conditions",
    "order",
    "endotherm",
    "exotherm",
    *contracts.AXIS_INPUTS,
    *contracts.AXIS_DISPLAY,
}


def _inspect(study, request):
    prepare.only_keys(
        request, {"op", "source", "sheet", "rule_id", "x", "y", "z", "group_by", *_OPTIONS}
    )
    name = request.get("rule_id")
    selectors = {k: request[k] for k in ("x", "y", "z") if k in request}
    special = name and _special(name)
    if special and selectors:
        from sciplot_core.current.spatial import RULES

        if name not in RULES or selectors.keys() != set("xyz"):
            raise ValueError(selector_hint(name))
    source = request.get("source")
    if not isinstance(source, str) or Path(source).is_absolute():
        raise ValueError("Supply a relative CSV/XLSX or prepared/ source.")
    src = study.source(source)
    path = src.path
    source = path.relative_to(study.root).as_posix()
    raw = tables.read_scoped(study.root, path, expected=src.stamp)
    rows = tables.workbook_rows(path, raw)
    sheet = request.get("sheet")
    result = dict(
        source=source,
        sha256=sha256(raw).hexdigest(),
        sheets=list(rows),
        sheet_rows=rows,
        selection_required=bool(len(rows) > 1 and sheet is None),
        binding_ready=False,
        mapping={},
        diagnostics=[],
    )
    if result["selection_required"]:
        from . import raw_inspect

        summary = raw_inspect.workbook(raw, path.suffix.lower(), summary=True)
        result["sheet_summaries"] = summary.pop("sheets")
        result.update(summary)
        result["missing_roles"] = ["sheet"]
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
    uncertain = []
    group = None
    headers = table.headers
    if "group_by" in request or "Sample" in headers:
        group = tables.index_for(headers, request.get("group_by", "Sample"))
    rule = None
    if special:
        result["rule_id"] = name
        selected = {role: tables.index_for(headers, col) for role, col in selectors.items()}
        if len(set(selected.values())) != len(selected) or group in selected.values():
            raise ValueError("Choose distinct measurement and grouping columns.")
    elif "rule_id" in request or selectors or request.keys() & contracts.AXIS_INPUTS:
        name, rule = contracts.rule_for(request.get("rule_id", "ordinary_xy"))
        result["rule_id"] = name
        if rule["x"] == "category" and "group_by" not in request:
            group = None
        # A named records grid uses Sample itself as the categorical Y axis.
        category_y = rule.get("y") == "category" or (
            name == "heatmap"
            and group is not None
            and headers[group] == "Sample"
            and "y" in selectors
            and tables.index_for(headers, selectors["y"]) == group
        )
        if category_y:
            rule = dict(rule, y="category")
        selected, uncertain = _select(
            name, rule, headers, result["diagnostics"], selectors, None if category_y else group
        )
    indices = selected or dict(enumerate(range(len(table.headers))))
    options = request if len(cells) > 1 else {"unit_row": None}
    category = selected.get("x") if rule and rule["x"] == "category" else group
    start, sr, ur = prepare._metadata(table, indices, options, category=category)
    if len(cells) <= start:
        result["diagnostics"].append(dict(code="no_measurements", message="No measurement rows."))
    rows = range(start, len(cells))
    columns = [_profile(table, i, rows, sr, ur) for i in range(len(headers))]
    for column in columns:
        if not column["numeric_count"] and (
            column["index"] == category
            or tables.normal(column["title"])
            in {
                "sample",
                "sample_id",
                "specimen",
                "specimen_id",
                "condition",
                "component",
                "status",
                "source_node",
                "target_node",
                "row",
                "col",
                "step",
                "statekind",
            }
        ):
            column.update(kind="label", invalid_count=0)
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
    comparison = (
        category is not None
        and not (sr or ur)
        and tables.normal(headers[category]) == "sample"
        and any(tables.normal(h) == "condition" for h in headers)
    )
    if request.keys() & {"condition", "order", "conditions"} and not (
        comparison and rule and rule["x"] == "category" and group is None
    ):
        raise ValueError(
            "Select a Sample and Condition comparison for condition, order or conditions."
        )
    if comparison:
        try:
            result["record_groups"] = records.record_groups(table, {"normalize_sample_ids": True})
        except ValueError as exc:
            result["binding_hint"] = str(exc)
    if selected and not special:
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
    _binding(result, request, table, rule, selected, uncertain, series, group)
    if special and selected and result["binding_ready"]:
        result["mapping"] = selected
    for item in result["diagnostics"]:
        if axis := item.get("axis"):
            field = item.setdefault(
                "field", axis + "_quantity" if item["code"] == "quantity_ambiguous" else axis
            )
            item.setdefault("path", "figures[0]." + field)
            if "candidates" in item:
                item.setdefault("expected", item["candidates"])
            if item["code"] == "quantity_ambiguous":
                item["expected"] = rule[axis + "_options"]
    return result
