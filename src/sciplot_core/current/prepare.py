"""Build one immutable set of measured columns per plotted series."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

from sciplot_core.rendering_contract.quantities import canonical_unit, catalog, header, unit_suffix
from .contracts import AXIS_INPUTS, AXIS_DISPLAY, measurement_unit, quantity, resolve_axis
from . import intervals
from .tables import ScopedSource, Table, dataset, index_for, normal, snapshot

STROKE_FIELDS = {"line_style", "linestyle"}
COLUMNS = {
    *STROKE_FIELDS,
    *intervals.CHANNELS,
    *intervals.DEFINITIONS,
    "color_value",
    "parameter",
    "color",
    "size",
    "condition",
    "where",
    "all_records",
    "row_mask",
    "cycle",
    "branch",
    "cycle_id",
    "branch_id",
    "binding_id",
    "source",
    "sheet",
    "x",
    "y",
    "raw_y",
    "quality_flag",
    "z",
    "low",
    "high",
    "label",
    "unit_row",
    "sample_row",
    "sample_id",
    "specimen_id",
    "series_role",
    "text",
    "reference",
    "point_labels",
    "label_offsets",
    "marker",
    *AXIS_INPUTS,
    "z_unit",
    "sha256",
}
FIGURE = COLUMNS | {
    "rule_id",
    "name",
    "series",
    *AXIS_DISPLAY,
    "legend",
    "legend_columns",
    "line_only",
    "marker_every",
    "min_width_mm",
    "panel_size",
    "container",
    "axis_layout",
    "reference_lines",
    "interval_style",
    "x_padding",
    "y_padding",
    "phase_range_deg",
    "bar_panel_fraction",
    "interpolation",
    "area_fill",
    "color_range",
    "colorbar_visible",
    "z_label",
    "field_palette",
    "marks",
    "script",
    "endotherm",
    "exotherm",
    "stack",
    "stack_bars",
    "boxes",
    "category_ids",
    "clip_to_limits",
}


_STAT_EXAMPLE = (
    'Example {"quantity":"Strength","unit":"MPa",'
    '"summary":{"source":"prepared/means.csv","sample_id":0,"mean":1,"sd":2,"n":3},'
    '"replicates":{"source":"prepared/raw.csv","sample_id":0,"specimen_id":1,"value":2}}'
)


STAT_FIELDS = {
    "summary",
    "replicates",
    "quantity",
    "unit",
    "unit_unreported",
    "n",
    "order",
    "boxes",
    "error_definition",
    "whisker_definition",
}


def statistical_request(req, cache):
    """Repeated sample names alone do not establish a statistical population."""
    if "views" in req:
        return False
    if req.keys() & {"summary", "replicates"}:
        return True
    if (
        "source" not in req
        or req.keys() & {"boxes", "series", "stack_bars"}
        or req.get("rule_id", "categorical")
        not in ("categorical", "grouped_bars", "grouped_boxes", "grouped_points")
    ):
        return False
    if req.keys() & {"quantity", "projection", "whisker_definition"} or req.get(
        "marks", req.get("rule_id")
    ) in (
        "box",
        "grouped_boxes",
    ):
        return True
    if (
        cache is None
        or isinstance(req["source"], Table)
        or isinstance(req.get("y"), list)
        or req.get("marks", "bar") not in ("bar", "grouped_bars")
    ):
        return False
    from .statistical_binding import repeated_values

    if repeated_values(req, cache):
        from .contracts import invalid_field

        raise invalid_field(
            "source",
            "Repeated Sample/Value rows do not establish replicates.",
            "repeated rows",
            ["replicates", "point"],
            repair="Bind replicates if confirmed, or show the observed rows as categorical points.",
        )
    return False


def binding_object(binding):
    """Top-level bindings are named objects. A view references them with a list of IDs."""
    if not isinstance(binding, dict):
        raise ValueError("Each binding must be a JSON object. " + _STAT_EXAMPLE)
    for role in ("summary", "replicates", *intervals.ROLES):
        if role in binding and not isinstance(binding[role], dict):
            raise ValueError(f"{role} must be a JSON object mapping column roles. " + _STAT_EXAMPLE)
    return binding


def named_bindings(bindings):
    from .contracts import invalid_field

    if not isinstance(bindings, dict):
        raise invalid_field(
            "bindings",
            "bindings must be a JSON object keyed by binding ID. " + _STAT_EXAMPLE,
            type(bindings).__name__,
            "object",
        )
    issues = []
    for key, raw in bindings.items():
        try:
            binding_object(raw)
        except ValueError as exc:
            issues.append(
                dict(
                    field="bindings",
                    binding_id=key,
                    target=key,
                    message=str(exc),
                    actual=type(raw).__name__,
                    expected="object with named column roles",
                )
            )
    if issues:
        from sciplot_core.plot_document.errors import DocumentError

        raise DocumentError("invalid_request", issues[0]["message"], issues=issues)
    return bindings


def view_hint(options):
    if not isinstance(options, dict):
        return ""
    if options.keys() & {"x_limits", "y_limits", "x_breaks", "y_breaks"}:
        return 'Set limits={"y":[0,100]} (or x) on the view. For gaps use axis_break with axis and ranges.'
    if "tick_direction" in options:
        return 'Use axis_layout={"x":{"tick_direction":"in"}} on the view.'
    return ""


def only_keys(mapping, allowed, *, hint=""):
    if not isinstance(mapping, dict):
        raise ValueError("Expected a JSON object.")
    unknown = sorted(set(mapping) - allowed)
    if unknown:
        from difflib import get_close_matches
        from sciplot_core.plot_document.errors import DocumentError

        issues = []
        for key in unknown:
            matches = get_close_matches(key, sorted(allowed), n=2, cutoff=0.72)
            repair = hint or (f"Check {', '.join(matches)}." if matches else f"Omit {key} here.")
            if key == "colorbar_ticks" and "color_range" in allowed:
                matches = []
                repair = "Omit colorbar_ticks. Ticks are automatic. Keep the measured color_range."
            if key == "column_gap_mm" and (
                "grid" in allowed or "facet" in allowed or "gap_x_mm" in allowed
            ):
                matches = []
                repair = "Omit column_gap_mm. Only a multi-view grid has grid.gap_x_mm. Facet spacing is automatic."
            value = mapping[key]
            issues.append(
                dict(
                    field=key,
                    code="unknown_field",
                    actual=type(value).__name__ if isinstance(value, (dict, list)) else value,
                    expected=matches or "omit",
                    message=f"Unsupported fields: {key}. {repair}",
                    repair=repair,
                )
            )
        message = "Unsupported fields: " + ", ".join(unknown)
        raise DocumentError(
            "invalid_request", f"{message}. {hint}" if hint else message, issues=issues
        )


def archive_script(project, path, cache):
    if not path:
        return None
    script = Path(path).expanduser()
    ident = ("script", script.absolute())
    if ident in cache:
        return cache[ident]
    if not script.is_file():
        raise ValueError("Supply a regular script file.")
    with script.open("rb") as stream:
        raw = stream.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("Supply a UTF-8 preprocessing script of at most 2 MB.")
    key = sha256(raw).hexdigest()
    project["scripts"][key] = {"name": script.name, "text": raw.decode("utf-8")}
    cache[ident] = key
    return key


def _column(names, key, role, rule_id, rule):
    if key is not None:
        try:
            return index_for(names, key)
        except ValueError:
            if not isinstance(key, str) or any(normal(header(n)[0]) == normal(key) for n in names):
                raise
            candidates = {quantity(rule_id, key)}
            if candidates == {role}:
                raise
    else:
        candidates = {rule[role], role}
    matches = [i for i, name in enumerate(names) if quantity(rule_id, *header(name)) in candidates]
    if len(matches) == 1:
        return matches[0]
    if (
        not matches
        and key is not None
        and quantity(rule_id, key) in rule.get(role + "_options", [rule[role]])
        and [normal(header(n)[0]) for n in names].count(role) == 1
    ):
        # A preparer's generic X/Y is only a fallback. Never let it shadow
        # a measured heading, or resolve duplicate measured columns by guess.
        return index_for(names, role)
    if key is None and not matches and role + "_options" in rule:
        # An unambiguous recognized non-default heading, e.g. G″ alone.
        allowed = rule[role + "_options"]
        other = [i for i, n in enumerate(names) if quantity(rule_id, *header(n)) in allowed]
        if len(other) == 1:
            return other[0]
    raise ValueError(f"Select the {role} column explicitly from {names}.")


def _paired_sample(row):
    # Never consume an observation as a sample label, even when x equals y.
    for left, right in zip(row[::2], row[1::2], strict=True):
        if (
            not isinstance(left, str)
            or left != right
            or not left.strip()
            or normal(left) in {"na", "n/a", "null", "none", "missing", "_"}
        ):
            return False
        try:
            float(left)
        except ValueError:
            continue
        return False
    return True


def _bindings(request, rule_id, rule, cache):
    base = {k: v for k, v in request.items() if k in COLUMNS}
    series = request.get("series", [{}])
    if not isinstance(series, list) or not series:
        raise ValueError("Supply at least one series.")
    for number, entry in enumerate(series, 1):
        try:
            only_keys(entry, COLUMNS)
        except ValueError as exc:
            for row in getattr(exc, "issues", []):
                row["binding"] = number
            raise
        opts = {**base, **entry}
        if not opts.get("source"):
            from .contracts import invalid_field

            raise invalid_field(
                "source",
                "Each series needs a source table.",
                "missing",
                "relative CSV/XLSX or prepared/ file",
                repair="Supply a relative CSV/XLSX or prepared/ source for this series.",
                **({"binding": number} if "series" in request else {}),
            )
        table = opts["source"]
        if not isinstance(table, Table):
            table = snapshot(table, opts.get("sheet"), cache)
        if "sha256" in opts and opts["sha256"] != table.sha256:
            raise ValueError("The prepared input differs from its requested digest.")
        if table.selection:
            yield table, opts
            continue
        names = table.headers
        # Explicitly paired, named DSC blocks are the only automatic multi-pair layout.
        if (
            rule.get("sample_blocks")
            and len(names) > 2
            and len(names) % 2 == 0
            and not {"series", "x", "y", "label"} & request.keys()
            and [normal(header(n)[0]) for n in names]
            == ["temperature", "heat_flow"] * (len(names) // 2)
        ):
            if len(table.rows) < 4 or not _paired_sample(table.rows[2]):
                raise ValueError(
                    "Provide the DSC sample row or select the column pairs explicitly."
                )
            for i in range(0, len(names), 2):
                yield (
                    table,
                    {**opts, "x": i, "y": i + 1, "sample_row": 2, "unit_row": 1},
                )
        else:
            yield table, opts


def _metadata(table, columns, options, *, category=None):
    # Recognize only a complete declared units row, never a row of numbers.
    unit_row = options.get("unit_row")
    if "unit_row" not in options and options.get("sample_row") != 1:
        units = [str(table.rows[1][i] or "").strip() for i in columns.values()]
        known = catalog()["units"]
        # A category ID can look like an SI unit. Sample A with a reading of
        # 1 is a real observation, not a row of amperes and dimensionless units.
        if (
            (category is None or not canonical_unit(table.rows[1][category] or ""))
            and any(any(c.isalpha() or c in "%°" for c in u) for u in units)
            and all(canonical_unit(u) in known for u in units)
        ):
            unit_row = 1
    if unit_row is not None and (type(unit_row) is not int or unit_row != 1):
        raise ValueError("The optional unit row must immediately follow the header (unit_row=1).")
    start = 2 if unit_row else 1
    sample_row = options.get("sample_row")
    if sample_row is not None:
        if type(sample_row) is not int or sample_row != start or sample_row >= len(table.rows):
            raise ValueError("The sample row must immediately follow the declared metadata.")
        start += 1
    return start, sample_row, unit_row


def bound_options(request, name, opts, role, title):
    """Honor a symbolic selector for a generic X or Y heading."""
    options = {**request, **opts}
    selector = opts.get(role)
    if isinstance(selector, str) and normal(title) in {role, "value"} and selector != role:
        selected = quantity(name, selector)
        if selected in catalog()["axes"]:
            field = role + "_quantity"
            explicit = options.get(field)
            if explicit is not None and quantity(name, explicit) != selected:
                raise ValueError(
                    f"{role} selector {selector!r} conflicts with {field} {explicit!r}."
                )
            options[field] = selector
    # Existing generic GCD tables use capacity. Time needs a heading or an explicit binding.
    if name == "gcd_curve" and role == "x" and normal(title) == role:
        options.setdefault("x_quantity", catalog()["rules"][name][role])
    return options


def heading_error(exc, raw, rule, role):
    """A direction and a unit alone cannot identify the measured quantity."""
    from sciplot_core.rendering_contract.quantities import exo_direction
    from .contracts import invalid_field

    direction = exo_direction(raw)
    if direction and rule.get(role) in catalog()["axes"]:
        title, inline = header(raw)
        if (
            inline is None
            and title.startswith("(")
            and title.endswith(")")
            and canonical_unit(title[1:-1]) == catalog()["axes"][rule[role]][1]
        ):
            unit = title[1:-1]
            label = catalog()["axes"][rule[role]][0]
            expected = f"{label} ({unit})"
            return invalid_field(
                role,
                f"Exo {direction} and {unit} detected. Confirm the missing quantity before naming the prepared column {expected}. Preserve the direction and signed values.",
                dict(raw_header=raw, exotherm=direction, unit=unit),
                expected,
                code="quantity_conflict",
            )
    return exc


def bound_axis(request, name, rule, opts, role, title, observed):
    return resolve_axis(
        name,
        rule,
        role,
        title,
        opts.get(role + "_unit"),
        observed,
        bound_options(request, name, opts, role, title),
    )


def check_bound_label(axis, request, name, rule, opts, role, title, observed):
    """Offer exactly the title obtained by omitting this display override."""
    from .contracts import _check_axis

    field = role + "_label"

    def default_label():
        return bound_axis(request, name, rule, {**opts, field: None}, role, title, observed)[
            "label"
        ]

    _check_axis(
        name,
        dict(axis, dimension=role),
        dict(id="axis:" + role, label=axis["label"]),
        default_label=default_label,
    )


def extra_columns(headers, opts, grid):
    cols = {}
    if grid != ("z" in opts):
        raise ValueError("Select x/y/z only for a heatmap.")
    for name in ("text", "reference", "color", "size", "parameter"):
        if name in opts:
            if grid or name == "reference" and opts.get("series_role") != "literature":
                raise ValueError(
                    "Use reference only with series_role=literature on XY measurements."
                )
            cols[name] = index_for(headers, opts[name])
    if grid:
        cols["z"] = index_for(headers, opts["z"])
    if opts.keys() & intervals.CHANNELS:
        if grid or ("low" in opts or "high" in opts) and opts.keys() & {"y_err", "y_low", "y_high"}:
            raise ValueError("Supply one set of uncertainty columns per axis on XY measurements.")
        for k in sorted(opts.keys() & intervals.CHANNELS):
            cols[k] = index_for(headers, opts[k])
    if "low" in opts or "high" in opts:
        if "low" not in opts or "high" not in opts or grid:
            raise ValueError("Supply both processed absolute lower and upper limits.")
        for field in ("low", "high"):
            cols["y_" + field] = index_for(headers, opts[field])
    return cols


def raw_heat_flow(table, selector, start, values, cols, quantity_key):
    """Archive a measured channel, with the display curve serving only as a check."""
    from math import isclose
    from .tables import number

    idx = index_for(table.headers, selector)
    title, unit = header(table.headers[idx])
    if (
        quantity_key != "offset_heat_flow"
        or idx in cols.values()
        or "y_low" in values
        or quantity("dsc_curve", title) != "heat_flow"
        or not unit
        or canonical_unit(unit) != values["y"]["unit"]
    ):
        raise ValueError(
            "Bind raw_y to a separate unshifted Heat flow column with matching units for DSC."
        )
    shown = values["y"]["values"]
    raw = [number(table.rows[i][idx], i, idx) for i in range(start, start + len(shown))]
    if not any(
        all(
            isclose(y - shown[0], sign * (x - raw[0]), rel_tol=1e-9, abs_tol=1e-10)
            for x, y in zip(raw, shown, strict=True)
        )
        for sign in (1, -1)
    ):
        raise ValueError(
            "The DSC raw_y channel does not match the plotted curve up to sign and offset."
        )
    return {"raw_y": raw, "raw_y_column": idx, "raw_y_header": table.headers[idx]}


def measurements(request, name, rule, cache, *, independent=None, layers=None, layer_marks=None):
    only_keys(request, FIGURE, hint=view_hint(request))
    data, records, shared, categories = {}, [], {}, []
    used_labels = set()
    stacking = "stack_bars" in request
    table_ids = {}
    for i, (table, opts) in enumerate(_bindings(request, name, rule, cache)):
        headers = table.headers
        cols = {}
        for role in ("x", "y"):
            try:
                cols[role] = _column(headers, opts.get(role), role, name, rule)
            except ValueError as exc:
                from .contracts import invalid_field

                raise invalid_field(
                    role,
                    str(exc),
                    opts.get(role),
                    headers,
                    binding_id=opts.get("binding_id"),
                    binding=i + 1,
                ) from exc
        for channel in ("cycle", "branch"):
            key = channel + "_id"
            if channel in opts and key in opts:
                raise ValueError(f"Declare {channel} only once.")
            if channel in opts or key in opts:
                cols[key] = index_for(headers, opts.get(channel, opts.get(key)))
        grid = rule.get("marks") == "grid"
        cols.update(extra_columns(headers, opts, grid))
        if layers:
            kind, channels = layers[opts["binding_id"]]
            cols.update({k: index_for(headers, v) for k, v in channels.items()})
        if opts.keys() & intervals.CHANNELS and (
            rule["x"] == "category" or len(set(cols.values())) != len(cols)
        ):
            raise ValueError("Map separate uncertainty columns on numeric axes.")
        start, sr, ur = _metadata(
            table, cols, opts, category=cols["x"] if rule["x"] == "category" else None
        )
        if (
            rule.get("sample_blocks")
            and len(headers) == 2
            and ur == 1
            and "sample_row" not in opts
            and len(table.rows) > start
            and _paired_sample(table.rows[start])
        ):
            sr = start
            start += 1
        units, axes = {}, {}
        for role, idx in cols.items():
            h, u = header(headers[idx])
            observed = [u]
            if ur:
                cell = str(table.rows[ur][idx] or "")
                if cell.strip():
                    observed.append(cell)
            if role in ("text", "reference"):
                units[role] = ""
            elif role in ("x", "y"):
                axis_rule = rule
                if role == "y" and "color_value" in opts and name == "ordinary_xy":
                    # A wide table can identify its columns solely by parameter.
                    # Never use a temperature as the measured response title.
                    if (
                        opts["color_value"] == "header"
                        or quantity(name, h) not in catalog()["axes"]
                    ):
                        h = header(request.get("y_label", opts.get("y_quantity", "Y")))[0]
                if (
                    name == "ftir_spectrum"
                    and opts.get("series_role") == "reference"
                    and role == "y"
                ):
                    axis_rule = dict(rule, y="intensity", y_options=["intensity"])
                coord = bound_axis(request, name, axis_rule, opts, role, h, observed)
                if stacking and role == "y" and axis_rule["y"] == "custom":
                    coord["quantity"] = "component"
                    coord["label"] = request.get("y_label") or "Component" + unit_suffix(
                        coord["unit"]
                    )
                units[role], axes[role] = coord["unit"], coord
            else:
                if role == "z" and rule.get("z") and rule["y"] != "category":
                    units[role] = bound_axis(request, name, rule, opts, role, h, observed)["unit"]
                    continue
                declared = (
                    units[role[0]]
                    if role in intervals.CHANNELS
                    else opts.get("z_unit")
                    if role == "z"
                    else None
                )
                units[role] = measurement_unit(name, h, declared, observed)
        if not shared:
            shared = {key: dict(value) for key, value in axes.items()}
        elif (independent != "x" and shared["x"] != axes["x"]) or (
            independent != "y"
            and any(
                shared["y"][field] != axes["y"][field] for field in ("unit", "scale", "direction")
            )
        ):
            raise ValueError("A shared axis requires matching units, scale and x quantity.")
        y = axes["y"]["quantity"]
        shared_y = shared["y"]
        if shared_y["quantity"] != y:
            members = set(shared_y.get("quantity_members", [shared_y["quantity"]])) | {y}
            if not any(members <= set(group) for group in catalog()["shared_axes"]):
                raise ValueError("These response quantities require separate figures.")
            labels = [catalog()["axes"][k][0] for k in sorted(members)]
            shared_y.update(
                quantity="response",
                quantity_members=sorted(members),
                label=request.get("y_label") or ", ".join(labels) + unit_suffix(shared_y["unit"]),
            )
        role = opts.get("series_role", "data")
        if (
            role
            not in (
                "data",
                "fit",
                "fit_component",
                "baseline",
                "flagged",
                "masked",
                "reference",
                "literature",
            )
            or role != "data"
            and (grid or rule["x"] == "category" or "y_low" in cols)
        ):
            raise ValueError(
                "Use data, literature, reference or a prepared XY fit, fit_component, baseline, masked or flagged series."
            )
        from .display_gaps import quality, has_status

        dictionaries = {}
        values, region, labels = dataset(
            table,
            cols,
            units,
            dictionaries=dictionaries,
            start=start,
            sample_row=sr,
            unit_row=ur,
            categorical=rule["x"] == "category",
            single_point=bool(
                role in ("masked", "flagged", "reference", "literature")
                or role == "data"
                and (
                    (layer_marks or {}).get(
                        opts.get("binding_id"), request.get("marks", rule.get("marks"))
                    )
                    == "point"
                    or "marks" not in request
                    and bool({"x_err", "x_low"} & cols.keys())
                )
            ),
            line_gaps=bool(
                request.get("area_fill")
                or request.get("interpolation")
                or "quality_flag" in opts
                or has_status(table)
            )
            and not ("y_low" in cols or grid or rule["x"] == "category"),
            grouped="boxes" in request
            or bool(table.selection and "boxes" in table.selection["details"]),
        )
        definitions = (
            intervals.bind(values, opts)
            if opts.keys() & (intervals.CHANNELS | intervals.DEFINITIONS)
            else {}
        )
        if stacking and not table.selection and "label" not in opts:
            sample = header(headers[cols["y"]])[0]
        elif layers and "label" not in opts:
            sample = str(opts.get("sample_id") or region.get("sample_value") or headers[cols["y"]])
            if sample in used_labels:
                sample = f"{sample} · {kind} {i + 1}"
        else:
            sample = str(opts.get("label") or region.get("sample_value") or Path(table.name).stem)
        if (
            name == "xps_spectrum"
            and role != "data"
            and "label" not in opts
            and not table.selection
        ):
            sample = f"{sample} · {headers[cols['y']]}"
        if role == "fit" and not table.selection and not sample.endswith(" (fit)"):
            sample += " (fit)"
        if "color_value" in opts and "label" not in opts:
            sample = str(headers[cols["y"]]) + " · " + str(opts["color_value"])
        if not sample.strip() or sample in used_labels:
            raise ValueError("Provide a distinct nonempty label for every series.")
        used_labels.add(sample)
        if (
            not stacking
            and "y_low" in values
            and any(
                not lo <= y <= hi
                for lo, y, hi in zip(
                    *(values[k]["values"] for k in ("y_low", "y", "y_high")), strict=True
                )
            )
        ):
            raise ValueError("Intervals must enclose each observation.")
        ordered_cat = bool(
            labels and not table.selection and request.get("marks") in ("point_line", "line")
        )
        if (stacking or ordered_cat) and not table.selection and i and labels != categories:
            raise ValueError("Use the same ordered categories on every series.")
        if (grid or labels and not table.selection and not stacking and not ordered_cat) and i:
            raise ValueError(
                "Use one prepared categorical or heatmap table per figure. For groups use rule_id=categorical with Sample, Condition and a response column."
            )
        rows = list(range(start, region["data_end_row"]))
        details = {"dictionaries": dictionaries} if dictionaries else {}
        if table.selection:
            selection = table.selection
            rows = selection["rows"]
            if selection.get("columns") is not None:
                cols = selection["columns"]
            details.update(selection.get("details", {}))
            if "radar_values" not in details and len(rows) != len(values["x"]["values"]):
                raise ValueError("Selected rows must contain measurements.")
            region.update(data_start_row=selection["start"], data_end_row=selection["end"])
            if labels and selection.get("category_slot", True):
                categories.append(sample)
                values["x"]["values"] = [i + 1] * len(rows)
            elif labels:
                categories = labels
        else:
            categories = labels
        if "raw_y" in opts:
            details = {**details, **raw_heat_flow(table, opts["raw_y"], start, values, cols, y)}
        sid = opts.get("binding_id", f"source:{i}")
        if not isinstance(sid, str) or not sid or sid in data:
            raise ValueError("Supply a unique binding ID for each input.")
        data[sid] = {
            "id": sid,
            "columns": values,
            "provenance": {
                "sources": [
                    {
                        "source_id": sid,
                        "sha256": table.sha256,
                        "table_selection": region,
                        "column_indices": cols,
                        "rows": rows,
                    }
                ],
                "transforms": [],
            },
        }
        if ur and (
            missing := [d for d, j in cols.items() if not str(table.rows[ur][j] or "").strip()]
        ):
            details = {**details, "missing_unit_cells": missing}
        if "quality_flag" in opts or (not grid and not labels and not layers):
            flags = quality(table, opts, range(start, start + len(rows)))
            if flags:
                details = {**details, "quality_flag": flags}
        details.update(definitions)
        if role != "data":
            details["series_role"] = role
        if "sample_id" in opts:
            identifier = opts["sample_id"]
            if (
                not isinstance(identifier, str)
                or not identifier.strip()
                or identifier != identifier.strip()
                or labels
                and not table.selection
                and request.get("marks") not in ("point_line", "line")
            ):
                raise ValueError(
                    "Use a nonempty sample_id on a curve or a scalar field. For categories bind sample IDs on rows and label each component."
                )
            details["sample_id"] = identifier
        if "category_ids" in request:
            ids = request["category_ids"]
            if (
                not labels
                or "sample_id" in opts
                or not isinstance(ids, dict)
                or set(ids) != set(labels)
                or not all(isinstance(x, str) and x and x == x.strip() for x in ids.values())
                or len(set(ids.values())) != len(labels)
            ):
                raise ValueError("Map each category to one distinct sample ID.")
            details["category_ids"] = ids
        if labels:
            details["categories"] = labels
        if "boxes" in request:
            boxes = request["boxes"]
            if (
                not labels
                or "y_low" in cols
                or not isinstance(boxes, dict)
                or set(boxes) != set(labels)
            ):
                raise ValueError("Provide one externally computed box summary for each category.")
            details["boxes"] = boxes
        source = opts["source"]
        if isinstance(source, ScopedSource):
            details["relative_path"] = source.path.relative_to(source.root).as_posix()
        elif layers:
            # Standalone figures must distinguish same-name tables without saving local paths.
            details["table_id"] = table_ids.setdefault(table.path, len(table_ids))
        records.append(
            {
                **details,
                "dataset_id": sid,
                "binding_id": sid,
                "sample": sample,
                "file": table.name,
                "y_quantity": y,
            }
        )
    return data, records, shared, categories


def refresh_series(f, src, change, cache):
    """Use the exact stored column names, units and row policies; never infer new channels."""
    from . import project
    from sciplot_core.plot_grammar.views import layers as all_layers

    ds = f["datasets"][src["dataset_id"]]
    ref = ds["provenance"]["sources"][0]
    rows = ref["table_selection"]
    path = src["file"]
    table = snapshot(change["source"], rows["sheet"], cache)
    if table.sha256 != change["sha256"]:
        raise project.Conflict(f"{path}: table changed during rebuild.")
    old = ds["columns"]
    indices = {}
    for key, column in old.items():
        if key.endswith(("_low", "_high")) and key[0] + "_err" in old:
            continue
        matches = [i for i, name in enumerate(table.headers) if name == column["label"]]
        if len(matches) != 1:
            raise ValueError(
                f"{path}: missing or ambiguous column {column['label']}. Rebind it explicitly."
            )
        indices[key] = matches[0]
    if (unit_row := rows.get("unit_row")) is not None:
        for key, col in indices.items():
            value = str(table.rows[unit_row][col] or "").strip()
            if canonical_unit(value) != old[key]["unit"]:
                raise ValueError(f"{path} changed unit_row. Rebind the input explicitly.")
    dictionaries = {}
    values, region, categories = dataset(
        table,
        indices,
        {k: c["unit"] for k, c in old.items()},
        dictionaries=dictionaries,
        start=rows["data_start_row"],
        sample_row=rows.get("sample_row"),
        unit_row=rows.get("unit_row"),
        categorical="categories" in src,
        grouped="boxes" in src,
        line_gaps="quality_flag" in src
        or any(
            m.get("interpolation") or m.get("area_fill")
            for v in f["spec"]["views"]
            for layer in v["layers"]
            if layer["dataset_id"] == src["dataset_id"]
            for m in layer["marks"]
        ),
        single_point=len(old["x"]["values"]) == 1,
    )
    if "x_low" in old or "y_err" in old:
        intervals.bind(values, src)
    if rows.get("sample_row") is not None:
        identity = rows.get("sample_value", src.get("sample_id", src["sample"]))
        if region["sample_value"] != identity:
            raise ValueError(f"{path} changed sample_row. Rebind the input explicitly.")
    if categories != src.get("categories", []):
        raise ValueError(f"{path} changed sample order. Rebind the input explicitly.")
    raw = {}
    if "raw_y" in src:
        from sciplot_core.current.prepare import raw_heat_flow

        raw = raw_heat_flow(
            table, src["raw_y_header"], rows["data_start_row"], values, indices, src["y_quantity"]
        )
    if "quality_flag" in src:
        from .display_gaps import quality

        raw["quality_flag"] = quality(
            table,
            {"quality_flag": src["quality_flag"]["header"]},
            range(region["data_start_row"], region["data_end_row"]),
            policy=src["quality_flag"].get("policy"),
        )
    if dictionaries or "dictionaries" in src:
        raw["dictionaries"] = dictionaries
    if (
        values == old
        and dictionaries == src.get("dictionaries", {})
        and raw.get("raw_y") == src.get("raw_y")
        and raw.get("quality_flag") == src.get("quality_flag")
    ):
        return False
    total_bounds = any(
        "stack_bars" in view
        and any(layer.get("dataset_id") == src["dataset_id"] for layer in view["layers"])
        for view in f["spec"]["views"]
    )
    if (
        not total_bounds
        and "y_low" in values
        and any(
            not lo <= y <= hi
            for lo, y, hi in zip(
                *(values[k]["values"] for k in ("y_low", "y", "y_high")), strict=True
            )
        )
    ):
        raise ValueError("Intervals must enclose each observation.")
    if src.keys() & {
        "statistics",
        "boxes",
        "box_review",
        "mean_evidence",
        "radar_values",
    } or src.get("series_role") in ("fit", "fit_component"):
        from .geometry import StatisticsPending

        key = src["binding_id"]
        raise StatisticsPending(
            f, key, dict(method=src.get("series_role", "external summary")), [key]
        )
    src.update(raw)
    ds["columns"] = values
    ref.update(
        sha256=table.sha256,
        table_selection=region,
        column_indices=indices,
        rows=list(range(region["data_start_row"], region["data_end_row"])),
    )
    if "z" in values:
        from sciplot_core.current.figure import grid_values

        mark = next(
            layer for layer in all_layers(f["spec"]) if layer["dataset_id"] == src["dataset_id"]
        )["marks"][0]
        if grid_values(values) != mark["grid"]:
            raise ValueError("Changing the scalar mesh requires an explicit revision.")
        if mark.get("automatic_color_range"):
            z = values["z"]["values"]
            mark["color_range"] = [min(z), max(z)]
    return True
