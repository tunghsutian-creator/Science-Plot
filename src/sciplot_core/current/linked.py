"""Paper series keyed by table, sample and quantity. Paths are never reopened implicitly."""

from sciplot_core.rendering_contract import domains
import re
from pathlib import Path
from sciplot_core.plot_grammar.styles import POINT_MARKERS, normalize_marker
from sciplot_core.rendering_contract.quantities import (
    catalog,
    header,
    unit_suffix,
    canonical_unit,
)
from .contracts import GENERAL_RULES, quantity, rule_for, unit_unreported
from .prepare import STROKE_FIELDS, only_keys
from .link_options import GROUP_FIELDS, KEY_FIELDS, binding_options, measured_key, normalize_legend
from .paper_style import check_labels, series_label, style_panel
from .tables import snapshot, normal


def _sample_order(tables, cache):
    from .records import index

    order = {}
    for settings in tables.values():
        if (
            "samples" not in settings
            and settings["layout"] == "records"
            and any(normal(header(h)[0]) == "sample" for h in settings["source"].headers)
        ):
            groups = cache[index(settings["source"], cache)]
            # Keep the inferred list local to this snapshot. Do not turn an
            # observed order into a new explicit constraint on saved tables.
            settings["samples"] = list(dict.fromkeys(sid for sid, _ in groups))
        if "samples" in settings:
            ids = settings["samples"]
            if (
                not isinstance(ids, list)
                or not ids
                or any(not isinstance(sid, str) or not sid.strip() for sid in ids)
                or len(set(ids)) != len(ids)
            ):
                raise ValueError("Supply ordered, distinct samples for each table.")
            conditions = settings.get("conditions", [])
            if not isinstance(conditions, list) or any(
                c is not None and (not isinstance(c, str) or not c.strip()) for c in conditions
            ):
                raise ValueError("Declare ordered condition names.")
            for sid in ids:
                order.setdefault(sid, {}).update(
                    dict.fromkeys(c for c in conditions if c is not None)
                )
    return order


def profiles(config, tables=None, cache=None, *, existing=None, contract=None, panels=()):
    from . import themes
    from sciplot_core.rendering_contract.palettes import (
        bind_palette,
        condition_order,
        condition_shades,
        sample_style,
    )

    only_keys(config, {"samples", "tables", "units", "theme", "journal", "palette", "conditions"})
    styles = config.get("samples", {})
    if not isinstance(styles, dict):
        raise ValueError("Declare paper sample IDs and styles.")
    if cache is None:
        cache = {}
    order = _sample_order(tables, cache) if tables else {}
    if order and panels and cache.get("normalize_sample_ids"):
        from .samples import binding_order

        order = {key: order.get(key, {}) for key in (*binding_order(panels, tables), *order)}
    if order or "palette" in config or (styles and existing is not None):
        prior = existing or {}
        contract = contract or themes.binding(config.get("theme", "default"))
        if (
            "palette" in config
            and contract.get("snapshot", {}).get("properties", {}).get("palette.id")
            != config["palette"]
        ):
            contract = bind_palette(contract, config["palette"])
        inherit = any(
            key not in prior and not {"marker", "color"} <= styles.get(key, {}).keys()
            for key in order
            if isinstance(styles.get(key, {}), dict)
        )
        merged = {}
        for i, key in enumerate(dict.fromkeys([*prior, *order, *styles])):
            style = styles.get(key, {})
            if not isinstance(style, dict):
                raise ValueError(f"Declare a style object for {key}.")
            defaults = sample_style(contract, i)
            if key not in prior and order.get(key) and not cache.get("paper_conditions"):
                # Only explicitly declared conditions can become profiles.
                # Never promote an unknown condition encountered in a data row.
                defaults["conditions"] = condition_shades(
                    style.get("color", defaults["color"]), condition_order(order[key])
                )
            if (
                key not in prior
                and inherit
                and "palette" not in config
                and contract["contract_id"] not in (themes.HOUSE_ID, themes.LEGACY_HOUSE_ID)
            ):
                # Non-house themes normally remap authored colors in sorted
                # order. Preserve the measured order on the originating theme.
                defaults["palette_source"] = contract["content_hash"]
            merged[key] = {**defaults, **prior.get(key, {}), **style}
        styles = merged
    if not styles and not tables:
        raise ValueError("Declare table samples, a records Sample column or paper sample profiles.")
    for key, style in styles.items():
        only_keys(
            style,
            {
                "color",
                "marker",
                "label",
                "conditions",
                "palette_source",
                "role",
                "group",
                "material",
                "appearance",
                "radar",
            },
        )
        if "marker" not in style or "color" not in style:
            raise ValueError(
                f"paper_config.samples.{key} requires marker and color. "
                'Example {"marker":"circle","color":"#315b78"}. '
                "Omit samples to inherit styles when using direct bindings."
            )
        if "marker" in style and isinstance(style["marker"], str):
            style["marker"] = normalize_marker(style["marker"])
        if not isinstance(key, str) or not key.strip() or key != key.strip() or "||" in key:
            raise ValueError(f"Use a stable sample ID without || or surrounding spaces: {key!r}.")
        if style["marker"] not in POINT_MARKERS:
            from .contracts import invalid_field

            field = f"paper_config.samples.{key}.marker"
            raise invalid_field(
                field,
                f"{field}: use a supported marker ({', '.join(POINT_MARKERS)}).",
                style["marker"],
                list(POINT_MARKERS),
                target=key,
            )
        if style.get("role", "sample") not in ("sample", "reference") or any(
            not isinstance(style[k], str) or not style[k].strip()
            for k in ("material", "group")
            if k in style
        ):
            raise ValueError("Declare role sample/reference and nonempty material or group labels.")
        conditions = style.get("conditions", {})
        if not isinstance(conditions, dict) or any(
            not k.strip() or k != k.strip() or "||" in k for k in conditions
        ):
            raise ValueError("Map each condition name to a colour.")
        radar = style.get("radar", {})
        only_keys(radar, {"allow_missing", "connect"})
        if any(type(v) is not bool for v in radar.values()):
            raise ValueError("Radar allow_missing and connect must be booleans.")
        appearance = style.get("appearance", {})
        only_keys(
            appearance,
            {
                "bar_fill",
                "box_fill",
                "box_border",
                "box_point",
                "radar_color",
                "radar_marker",
            },
        )
        if appearance.get("radar_marker", style["marker"]) not in POINT_MARKERS:
            raise ValueError("Use a supported radar marker.")
        colors = [v for k, v in appearance.items() if k != "radar_marker"]
        for color in [style["color"], *conditions.values(), *colors]:
            if not isinstance(color, str) or not re.fullmatch(r"#[a-fA-F0-9]{6}", color):
                raise ValueError("Supply #RRGGBB sample colours.")
    labels = [s.get("label", k) for k, s in styles.items()]
    if any(not isinstance(v, str) or not v.strip() for v in labels) or len(set(labels)) != len(
        labels
    ):
        raise ValueError("Give paper samples distinct display labels.")
    if any(v.strip() != v or (v in styles and v != k) for k, v in zip(styles, labels, strict=True)):
        raise ValueError("Do not borrow another sample ID as a display label.")
    units = config.get("units", {})
    if not isinstance(units, dict) or any(
        not isinstance(unit, str) or not isinstance(key, str) for key, unit in units.items()
    ):
        raise ValueError("Pin units by quantity or rule_id.quantity.")
    from sciplot_core.rendering_contract.quantities import allowed_units

    for key, unit in units.items():
        scope, separator, channel = key.rpartition(".")
        general = not separator or scope in GENERAL_RULES
        if (separator and scope not in catalog()["rules"]) or not (
            channel in catalog()["axes"] or general and channel in catalog()["general_terms"]
        ):
            raise ValueError("Pin units by quantity or rule_id.quantity.")
        accepted = allowed_units(channel, general=general)
        if canonical_unit(unit) not in accepted:
            raise ValueError(
                f"Use a supported unit for {key}: {accepted}. Convert values externally."
            )
    return styles


def source_label(sample, condition):
    return sample if condition is None else f"{sample} || {condition}"


TABLE_FIELDS = {"sheet", "layout", "samples", "conditions"}


def include_sheets(doc, inputs, *, selected=None):
    """Use the explicitly shared workbook once. Review stays scoped to its named table."""
    checked = []
    for group in doc.get("paper", {}).get("workbooks", []):
        names = [k for k in group if selected is None or k in selected]
        given = [k for k in names if k in inputs]
        if not given:
            continue
        paths = {Path(inputs[k]["source"]).expanduser().resolve(strict=True) for k in given}
        if len(paths) != 1:
            raise ValueError(f"Supply one workbook for the linked tables {names}.")
        shared = inputs[given[0]]
        for k in names:
            inputs.setdefault(
                k,
                {field: shared[field] for field in ("source", "script") if field in shared},
            )
        checked.append(names)
    return checked


def _record_workbooks(policy, by_path):
    # Co-declaration of the exact same file binds the tabs. Never infer a
    # relationship from a file basename, sample name or identical values.
    groups = [set(group) for group in policy.get("workbooks", [])]
    for names in by_path.values():
        if len(names) < 2:
            continue
        peers = [group for group in groups if names & group]
        if len(peers) > 1:
            raise ValueError("Do not merge two previously independent workbooks on append.")
        if peers:
            peers[0].update(names)
        else:
            groups.append(names)
    if groups:
        policy["workbooks"] = sorted(sorted(group) for group in groups)


def register(doc, supplied, cache, *, refreshing=False, verified=None, review=None):
    """An added panel may reuse a table only from the last checked input snapshot."""
    existing = {
        s["link"]["table"]: s["link"] for f in doc["figures"] for s in f["sources"] if "link" in s
    }
    existing.update(
        {s["paper_table"]: {} for f in doc["figures"] for s in f["sources"] if "paper_table" in s}
    )
    if refreshing and not supplied.keys() <= existing.keys():
        raise ValueError(f"Unknown paper tables: {sorted(supplied.keys() - existing.keys())}")
    from sciplot_core.rendering_contract.registry import unified
    from .samples import identity

    contract = cache.get("replaced_contract")
    if doc["figures"]:
        contract = doc["figures"][0]["spec"]["rendering_contract"]
    cache["normalize_sample_ids"] = not contract or unified(contract)
    cache["paper_conditions"] = doc.get("paper", {}).get("conditions")
    saved = doc["paper"].setdefault("tables", {})
    tables, by_path = {}, {}
    for name, item in supplied.items():
        try:
            if not isinstance(name, str) or not name.strip() or name != name.strip():
                raise ValueError("Use a nonempty, stable table ID.")
            config = {"source": item} if isinstance(item, str) else item
            only_keys(config, {"source", "sha256", *TABLE_FIELDS})
            before = saved.get(name, existing.get(name, {}))
            defaults = {k: v for k, v in before.items() if k in TABLE_FIELDS}
            config = {"layout": "paired", **defaults, **config}
            if (
                cache["normalize_sample_ids"]
                and config["layout"] == "records"
                and isinstance(config.get("samples"), list)
            ):
                config["samples"] = [identity(sid) for sid in config["samples"]]
            data = snapshot(config["source"], config.get("sheet"), cache)
            path = data.path
            if config.get("sha256", data.sha256) != data.sha256:
                raise ValueError(f"{name}: source changed. Inspect this table again.")
            if data.sheet is not None:
                by_path.setdefault(path, set()).add(name)
            settings = {k: v for k, v in config.items() if k in TABLE_FIELDS}
            if name in existing and not refreshing:
                if (
                    before.get("sha256") != data.sha256
                    and (verified or {}).get(name) != data.sha256
                ):
                    raise ValueError(
                        f"{name}: refresh the original table before adding a panel from changed data."
                    )
                if settings != defaults:
                    raise ValueError(
                        f"{name}: reuse the saved layout. Select samples or conditions on the new panel."
                    )
            if before.get("sha256") != data.sha256:
                saved[name] = dict(**settings, file=data.name, sha256=data.sha256)
            tables[name] = {**settings, "source": data}
        except (ValueError, KeyError, OSError, TypeError) as exc:
            if not hasattr(review, "table_error"):
                raise
            review.table_error(name, exc)
    if not refreshing:
        _record_workbooks(doc["paper"], by_path)
    return tables


def pair(table, rule, sample, link, cache, *, resolving=False):
    if link.get("layout") == "records":
        from .records import select

        return {
            **select(table, rule, sample, link, cache, resolving=resolving),
            **link.get("units", {}),
        }
    sample = source_label(sample, link["condition"])
    if len(table.rows) < 5:
        raise ValueError(
            "Linked tables require quantity, unit and sample rows before measured values."
        )
    cols = {}
    for role in ("x", "y"):
        q = link[role]
        custom = catalog()["rules"][rule][role] == "custom"
        if not custom and q not in catalog()["axes"]:
            raise ValueError(f"Declare a controlled {role} quantity, received {q!r}.")
        found = [
            i
            for i, h in enumerate(table.headers)
            if table.rows[2][i] == sample
            and h == link.get("headings", {}).get(role, h)
            and quantity(rule, header(h)[0], header(h)[1] or table.rows[1][i]) == q
        ]
        if len(found) != 1:
            raise ValueError(
                f"{table.name}: expected one {q} column for sample {sample}, found {len(found)}."
            )
        index = found[0]
        if not str(table.rows[1][index] or "").strip() and not (
            unit_unreported(link, role)
            or custom
            and (
                header(table.headers[index])[1] is not None
                or role + "_unit" in link.get("units", {})
            )
        ):
            raise ValueError(
                f"{table.name}: missing unit for {sample}/{q}. Use 1 for dimensionless values."
            )
        cols[role] = index
    return dict(source=table, sample_row=2, unit_row=1, **cols, **link.get("units", {}))


def _groups(req, tables, styles, *, is_grid, records, normalize_ids, paper_conditions):
    if "groups" in req and GROUP_FIELDS.intersection(req):
        raise ValueError("Put the table and samples in each group.")
    groups = req.get("groups", [{k: req[k] for k in GROUP_FIELDS if k in req}])
    if not isinstance(groups, list) or not groups:
        raise ValueError("Supply one or more table groups.")
    for group in groups:
        if (
            req["rule_id"] == "performance_radar"
            and isinstance(group, dict)
            and (extra := group.keys() - GROUP_FIELDS)
        ):
            raise ValueError(
                f"Unsupported groups[] fields: {', '.join(sorted(extra))}. "
                'Set paper.samples.<id>.role="reference" and paper.samples.<id>.group for literature.'
            )
        only_keys(group, GROUP_FIELDS)
        name = group["table"]
        if not isinstance(name, str) or name not in tables:
            raise ValueError("Select a declared table.")
        config = tables[name]
        if config["layout"] not in ("records", "paired") or (
            records and config["layout"] != "records"
        ):
            raise ValueError(
                "Use layout=records for summaries, categories, maps and row masks. Complete curves can also use paired tables."
            )
        samples = group.get("samples", config.get("samples"))
        if normalize_ids and config["layout"] == "records" and isinstance(samples, list):
            from .samples import identity

            samples = [identity(s) for s in samples]
        if "condition" in group and "conditions" in group:
            raise ValueError("Use condition or conditions once.")
        conditions = (
            [group["condition"]]
            if "condition" in group
            else group.get("conditions", config.get("conditions", [None]))
        )
        components = [group["component"]] if "component" in group else group.get("components")
        stack = req.get("stack_bars")
        if (
            components is None
            and isinstance(stack, dict)
            and stack.get("enabled", True)
            and conditions == [None]
        ):
            table = config["source"]
            headers = [normal(h) for h in table.headers]
            if headers.count("component") == 1:
                column = headers.index("component")
                components = list(
                    dict.fromkeys(row[column] for row in table.rows[1:] if row[column])
                )
        if components is not None:
            if conditions != [None] or "components" in group and "component" in group:
                raise ValueError("Use component or components without conditions.")
            conditions = components
        for values in (samples, conditions):
            if (
                not isinstance(values, list)
                or not values
                or any(v is not None and not isinstance(v, str) for v in values)
                or len(set(values)) != len(values)
            ):
                raise ValueError("Supply ordered, distinct samples and conditions.")
        if is_grid and (len(groups) != 1 or len(conditions) != 1 or len(samples) < 2):
            raise ValueError(
                "A profile map requires one condition and at least two ordered samples from one table."
            )
        for sid in samples:
            for condition in conditions:
                if (
                    sid not in styles
                    or components is None
                    and condition is not None
                    and condition not in (paper_conditions or styles[sid].get("conditions", {}))
                ):
                    raise ValueError(f"Undeclared sample or condition: {sid}, {condition}.")
        yield (
            name,
            config,
            samples,
            conditions,
            group.get("series_role", "data"),
            components is not None,
            {k: group[k] for k in STROKE_FIELDS & group.keys()},
        )


def _custom_channels(name, req, table, binding, sample):
    """Resolve named custom channels once. Refresh must find those same headings."""
    grid = name == "heatmap"
    records = binding.get("layout") == "records"
    roles = ["x", "z"] if grid else ["y"] if name == "categorical" else ["x", "y"]
    if grid:
        binding["y"] = measured_key(
            name, "y", req.get("y", "category"), table, binding, ["category"]
        )
    candidates = [
        header(h)[0]
        for i, h in enumerate(table.headers)
        if (normal(h) not in {"sample", "condition", "statistic"} and not h.startswith("Mask:"))
        if records or (len(table.rows) > 2 and table.rows[2][i] == sample)
    ]
    units = {}
    for i, role in enumerate(roles):
        title = req.get(role)
        if title is None and len(candidates) == len(roles):
            title = candidates[i]
        if title is None:
            raise ValueError(f"Identify the custom {role} column by its measured heading.")
        binding[role] = measured_key(name, role, title, table, binding)
        field = role + "_unit"
        label = req.get(role + "_label", "")
        if not isinstance(label, str):
            raise ValueError(f"Supply a text {role} label.")
        declared = req.get(field, header(label)[1])
        if declared is not None:
            if not isinstance(declared, str):
                raise ValueError(f"Supply a text {role} unit.")
            units[field] = declared
    if units:
        binding["units"] = units


def _sample_link(binding, name, sid, style, condition, components):
    link = dict(binding, condition=condition)
    if components:
        link.update(condition=None, component=condition)
    if "axes" in binding:
        link["role"] = style.get("role", "sample")
        if "radar" in style:
            link["radar"] = style["radar"]
    if name in ("performance_comparison", "performance_radar"):
        link["material"] = style.get("material", style.get("label", sid))
    return link


def _series_labels(series, links, styles, categorical):
    single = len({s.get("sample_id") for s in series}) == 1
    for item, link in zip(series, links, strict=True):
        if single and link["condition"] and not categorical:
            link["short"] = True
        item["label"] = series_label(
            styles[item["sample_id"]], item["sample_id"], link, item["series_role"]
        )


def _bound_series(req, tables, styles, cache, base, name, rule):
    is_grid = rule.get("marks") == "grid"
    categorical = rule["x"] == "category"
    custom = "custom" in (rule["x"], rule["y"])
    series, links = [], []
    groups = _groups(
        req,
        tables,
        styles,
        is_grid=is_grid,
        paper_conditions=cache.get("paper_conditions"),
        normalize_ids=cache.get("normalize_sample_ids", False),
        records=categorical
        or is_grid
        or "axes" in base
        or "statistic" in req
        or "row_mask" in req
        or "segment_column" in req,
    )
    groups = list(groups)
    # A declared masked/flagged series owns its condition. The existing companion
    # measurements group binds the unqualified rows, just as on a frozen refresh.
    companions = {
        (table, sid)
        for table, _, samples, conditions, role, _, _ in groups
        if role in ("masked", "flagged") and all(conditions)
        for sid in samples
    }
    for table, config, samples, conditions, role, components, stroke in groups:
        if components and (not categorical or base["form"] == "box" or not all(conditions)):
            raise ValueError("Components require named categorical parts.")
        binding = dict(base, table=table)
        if config["layout"] == "records":
            binding["layout"] = "records"
        if "sheet" in config:
            binding["sheet"] = config["sheet"]
        if "axes" not in binding:
            for channel in "xyz":
                if channel in binding and rule[channel] != "custom":
                    choices = rule.get(channel + "_options", [rule[channel]])
                    binding[channel] = measured_key(
                        name, channel, binding[channel], config["source"], binding, choices
                    )
        if custom and "axes" not in binding:
            _custom_channels(
                name,
                req,
                config["source"],
                binding,
                source_label(samples[0], conditions[0]),
            )
        if role != "data" and (categorical or is_grid or "axes" in binding):
            raise ValueError("Use series_role=fit only for prepared XY lines.")
        if is_grid:
            link = dict(binding, condition=conditions[0], row_samples=samples)
            cols = pair(config["source"], name, samples[0], link, cache)
            series.append(dict(**cols, label=table))
            links.append(link)
            continue
        for sid in samples:
            for condition in conditions:
                link = _sample_link(binding, name, sid, styles[sid], condition, components)
                explicit_blank = role == "data" and condition is None and (table, sid) in companions
                cols = pair(config["source"], name, sid, link, cache, resolving=not explicit_blank)
                if link.get("condition") and condition is None:
                    allowed = cache.get("paper_conditions") or styles[sid].get("conditions")
                    if allowed and link["condition"] not in allowed:
                        raise ValueError(
                            f"{table}: undeclared sample or condition {sid} / {link['condition']}."
                        )
                series.append(
                    dict(
                        **cols,
                        **(
                            {"quality_flag": link["quality_flag"]} if "quality_flag" in link else {}
                        ),
                        sample_id=sid,
                        series_role=role,
                        **stroke,
                    )
                )
                links.append(link)
    if not is_grid:
        _series_labels(series, links, styles, categorical)
    return series, links


def _check_statistics(req, series):
    summaries = {"statistics" in s["source"].selection["details"] for s in series}
    if len(summaries) != 1:
        raise ValueError("Keep single measurements and mean ± SD summaries in separate panels.")
    if "require_statistics" in req and req["require_statistics"] is not summaries.pop():
        raise ValueError("Repeat must preserve the original statistics and replicate requirements.")


def _check_conditions(req, series, links):
    mode = req.get("legend_mode")
    keys = {s["condition"] for s in links}
    check_labels(req.get("condition_labels", {}), {k: k for k in keys})
    if mode == "layered":
        pairs = {(s["sample_id"], b["condition"]) for s, b in zip(series, links, strict=True)}
        if (
            None in keys
            or len(keys) != 2
            or len(pairs) != len(series)
            or len(pairs) != 2 * len({k for k, _ in pairs})
            or len(pairs) < 4
        ):
            raise ValueError(
                "Layered keys require two curves per sample for the same two conditions."
            )


def expand(req, tables, styles, cache):
    name, rule = rule_for(req["rule_id"])
    req = dict(req)
    local = req.pop("samples") if isinstance(req.get("samples"), dict) else None
    if "order" in req and "table" in req and rule["x"] == "category":
        from . import records

        table = tables[req["table"]]["source"]
        records.ordered_comparison(table, req, records.record_groups(table, cache))
    normalize_legend(req)
    base, drawing = binding_options(req, name, rule)
    series, links = _bound_series(req, tables, styles, cache, base, name, rule)
    categorical = rule["x"] == "category"
    if categorical:
        _check_statistics(req, series)
    _check_conditions(req, series, links)
    mode = req.get("legend_mode")
    args = {k: v for k, v in req.items() if k in drawing or k == "field_palette"}
    for dim in ("x", "y"):
        label, unit = args.get(dim + "_label"), args.get(dim + "_unit")
        if label and unit and header(label)[1] is None:
            args[dim + "_label"] = label + unit_suffix(canonical_unit(unit))
    if categorical:
        args.setdefault(
            "legend",
            len({s["sample_id"] for s in series}) < len(series) and base["form"] != "box",
        )
    if (
        "axes" in base
        or mode in ("overview", "detail")
        or name == "performance_comparison"
        and any(styles[s["sample_id"]].get("role") == "reference" for s in series)
    ):
        if req.get("marks", "point") != "point" or req.get("line_only"):
            raise ValueError("Grouped comparison keys require point marks.")
        for link in links:
            link["grouped_legend"] = args.get("legend", True)
        args.setdefault("legend", True)
    if not args.get("legend", True):
        args.pop("condition_labels", None)
    if local is not None:
        args["samples"] = local
    return {**args, "series": series}, links


def check_units(fig, units):
    """Explicit global units take precedence. Otherwise enforce each rule separately."""
    channels = [(s["quantity"], s["unit"]) for s in fig["spec"]["scales"]]
    for src in fig["sources"]:
        if z := src.get("link", {}).get("z"):
            channels.append((z, fig["datasets"][src["dataset_id"]]["columns"]["z"]["unit"]))
    for key, unit in channels:
        scoped = f"{fig['rule_id']}.{key}"
        for pin in [key, scoped] if key in units else [scoped]:
            if units.setdefault(pin, unit) != unit:
                raise ValueError(
                    f"{fig['name']}: {pin} requires {units[pin]!r}, received {unit!r}. Convert explicitly."
                )


@domains.scoped("doc")
def preflight(doc):
    from .color_review import preflight_colors

    return {**validate_links(doc), "color_review": preflight_colors(doc)}


@domains.scoped("doc")
def validate_links(doc):
    if "paper" not in doc:
        return {}
    from .contracts import validate_labels

    policy = doc["paper"]
    units = {k: canonical_unit(v) for k, v in policy["units"].items()}
    checked = []
    independent = []
    for fig in doc["figures"]:
        validate_labels(fig)
        if not any("link" in s for s in fig["sources"]):
            independent.append(fig["plot_id"])
            continue
        samples = policy["samples"]
        hold = policy.get("frozen_palette_inks", {}).get(fig["plot_id"])
        if hold and hold["binding"] == fig["spec"]["rendering_contract"]["content_hash"]:
            samples = {k: v | hold["inks"].get(k, {}) for k, v in samples.items()}
        style_panel(fig, samples)
        check_units(fig, units)
        checked.append(fig["plot_id"])
    return {
        "linked_plots": checked,
        "independent_plots": independent,
        "units": units,
    }


def panel_code(code):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,30}", code) or code.lower() in {
        "contents",
        "trace",
        "history",
    }:
        raise ValueError("Use a short panel code valid for both a filename and an Excel sheet.")
    return code.lower()


def repeat(request):
    """Recover only the selected linked channels. Create fresh figures from new tables."""
    from . import project

    only_keys(request, {"file", "expected_generation", "panels", "tables"})
    from .snapshot import open_source

    path, source, generation = open_source(request["file"])
    if generation != request["expected_generation"]:
        raise project.Conflict("Reopen the reference project and review its current panels.")
    panels = request.get("panels")
    if "panels" not in request:
        panels = {fig["name"]: fig["plot_id"] for fig in source["figures"]}
        if len(panels) != len(source["figures"]):
            raise ValueError("Specify distinct panel names before repeating a full paper.")
    if (
        not isinstance(panels, dict)
        or not panels
        or len({panel_code(code) for code in panels}) != len(panels)
        or len(set(panels.values())) != len(panels)
    ):
        raise ValueError("Use distinct panel codes and plot IDs.")
    from .external_stats import require_current

    codes = {pid: code for code, pid in panels.items()}
    requested = [project.select(source, pid) for pid in panels.values()]
    require_current(source, requested)
    tables = {
        k: dict(v) if isinstance(v, dict) else dict(source=v) for k, v in request["tables"].items()
    }
    needed = {s["link"]["table"] for f in requested for s in f["sources"] if "link" in s}
    include_sheets(source, tables, selected=needed)
    specs = []
    samples = {}
    reviews = {}
    selected = set()
    units = {}
    for code, pid in panels.items():
        fig = project.select(source, pid)
        if fig["rule_id"] in {"dsc_curve", "dsc_offset_curve"} and any(
            "Endo " in a["label"] or "Exo " in a["label"]
            for v in fig["spec"]["views"]
            for a in v["axes"]
        ):
            raise ValueError(f"{code}: confirm the endotherm direction on the new data explicitly.")
        groups = []
        channels = set()
        settings = {}
        for src in fig["sources"]:
            if "link" not in src:
                raise ValueError(f"{code}: only repeat panels linked to prepared tables.")
            link = src["link"]
            table = link["table"]
            if table not in tables:
                raise ValueError(f"{code}: supply a new input for {table}.")
            only_keys(tables[table], {"source", "layout", "sheet"})
            for field in ("layout", "sheet"):
                if field in link:
                    tables[table].setdefault(field, link[field])
            if tables[table].get("layout", "paired") != link.get("layout", "paired"):
                raise ValueError("Repeat requires the same declared table layout.")
            ids = link["row_samples"] if "row_samples" in link else [src["sample_id"]]
            for sid in ids:
                samples[sid] = source["paper"]["samples"][sid]
            if "form" in link:
                settings["marks"] = link["form"]
                settings["require_statistics"] = "statistics" in src
            for field in (
                "statistic",
                *KEY_FIELDS,
                "row_mask",
                "bounds",
                "evidence_for",
                "axes",
                "connect",
                "show_values",
                "point_labels",
            ):
                if field in link:
                    settings[field] = link[field]
            if "statistics" in src or "box_review" in src:
                if "review_panel" in link:
                    prior = src.get("statistics", src.get("box_review"))[ids[0]]
                    reviews[pid, ids[0], link["condition"]] = prior
                    pid0 = prior["review_with"]["plot_id"]
                    if pid0 not in codes:
                        raise ValueError(
                            f"{code}: include its review source {link['review_panel']}."
                        )
                    settings["review_with"] = codes[pid0]
            channels.add((link["x"], link["y"]))
            groups.append(
                dict(
                    table=table,
                    **(
                        {"component": link["component"]}
                        if "component" in link
                        else {"condition": link["condition"]}
                    ),
                    samples=ids,
                    series_role=src.get("series_role", "data"),
                )
            )
            settings.update(link.get("units", {}))
            if "z" in link:
                settings["z"] = link["z"]
        if len(channels) != 1:
            raise ValueError(f"{code}: use a single quantity pair per panel.")
        x, y = channels.pop()
        selected.add((fig["rule_id"], x, (y,)))
        for scale in fig["spec"]["scales"]:
            q, u = scale["quantity"], scale["unit"]
            if q in catalog()["axes"]:
                units[f"{fig['rule_id']}.{q}"] = u
        specs.append(dict(rule_id=fig["rule_id"], x=x, y=y, name=code, groups=groups, **settings))
    origin = dict(
        file=path,
        project_id=source["project_id"],
        generation=generation,
        panels=panels,
        reviews=reviews,
    )
    paper = dict(samples=samples, units=units, tables=tables)
    return specs, paper, origin
