"""Paper series keyed by table, sample and quantity. Paths are never reopened implicitly."""

import re
from pathlib import Path
from sciplot_core.plot_grammar.styles import POINT_MARKERS
from sciplot_core.rendering_contract.quantities import (
    catalog,
    header,
    unit_suffix,
    canonical_unit,
)
from .panel import data_layers
from .series import style_parts
from sciplot_core.rendering_contract.registry import capabilities, contract_value
from sciplot_core.rendering_contract.projection import tint, specimen_style
from .contracts import quantity, rule_for
from .prepare import only_keys, FIGURE, COLUMNS
from .tables import snapshot, normal


def profiles(config):
    only_keys(config, {"samples", "tables", "units"})
    styles = config["samples"]
    if not isinstance(styles, dict) or not styles:
        raise ValueError("Declare paper sample IDs and styles.")
    for key, style in styles.items():
        only_keys(
            style,
            {"color", "marker", "label", "conditions", "role", "group", "material", "appearance", "radar"},
        )
        if (
            not key.strip()
            or key != key.strip()
            or "||" in key
            or style["marker"] not in POINT_MARKERS
        ):
            raise ValueError("Use a stable sample ID and a supported marker.")
        if style.get("role", "sample") not in ("sample", "reference") or any(
            not isinstance(style[k], str) or not style[k].strip()
            for k in ("material", "group")
            if k in style
        ):
            raise ValueError(
                "Declare role sample/reference and nonempty material or group labels."
            )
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
        only_keys(appearance, {"bar_fill", "box_fill", "box_border", "box_point", "radar_color", "radar_marker"})
        if appearance.get("radar_marker", style["marker"]) not in POINT_MARKERS:
            raise ValueError("Use a supported radar marker.")
        colors = [v for k,v in appearance.items() if k != "radar_marker"]
        for color in [style["color"], *conditions.values(), *colors]:
            if not isinstance(color, str) or not re.fullmatch(r"#[a-fA-F0-9]{6}", color):
                raise ValueError("Supply #RRGGBB sample colours.")
    labels = [s.get("label", k) for k, s in styles.items()]
    if any(not isinstance(v, str) or not v.strip() for v in labels) or len(
        set(labels)
    ) != len(labels):
        raise ValueError("Give paper samples distinct display labels.")
    if any(
        v.strip() != v or (v in styles and v != k)
        for k, v in zip(styles, labels, strict=True)
    ):
        raise ValueError("Do not borrow another sample ID as a display label.")
    units = config.get("units", {})
    if not isinstance(units, dict) or any(
        not isinstance(unit, str)
        or not isinstance(key, str)
        or not (
            key in catalog()["axes"]
            or (
                key.partition(".")[0] in catalog()["rules"]
                and key.partition(".")[2] in catalog()["axes"]
            )
        )
        for key, unit in units.items()
    ):
        raise ValueError("Pin units by quantity or rule_id.quantity.")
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
        paths = {
            Path(inputs[k]["source"]).expanduser().resolve(strict=True) for k in given
        }
        if len(paths) != 1:
            raise ValueError(f"Supply one workbook for the linked tables {names}.")
        shared = inputs[given[0]]
        for k in names:
            inputs.setdefault(
                k,
                {
                    field: shared[field]
                    for field in ("source", "script")
                    if field in shared
                },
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
            raise ValueError(
                "Do not merge two previously independent workbooks on append."
            )
        if peers:
            peers[0].update(names)
        else:
            groups.append(names)
    if groups:
        policy["workbooks"] = sorted(sorted(group) for group in groups)


def register(doc, supplied, cache, *, refreshing=False):
    """An added panel may reuse a table only from the last checked input snapshot."""
    existing = {
        s["link"]["table"]: s["link"]
        for f in doc["figures"]
        for s in f["sources"]
        if "link" in s
    }
    if refreshing and not supplied.keys() <= existing.keys():
        raise ValueError(
            f"Unknown paper tables: {sorted(supplied.keys() - existing.keys())}"
        )
    saved = doc["paper"].setdefault("tables", {})
    tables, by_path = {}, {}
    for name, item in supplied.items():
        if not isinstance(name, str) or not name.strip() or name != name.strip():
            raise ValueError("Use a nonempty, stable table ID.")
        config = {"source": item} if isinstance(item, str) else item
        only_keys(config, {"source", *TABLE_FIELDS})
        before = saved.get(name, existing.get(name, {}))
        defaults = {k: v for k, v in before.items() if k in TABLE_FIELDS}
        config = {"layout": "paired", **defaults, **config}
        path = Path(config["source"]).expanduser().resolve(strict=True)
        data = snapshot(path, config.get("sheet"), cache)
        if data.sheet is not None:
            by_path.setdefault(path, set()).add(name)
        settings = {k: v for k, v in config.items() if k in TABLE_FIELDS}
        if name in existing and not refreshing:
            if before.get("sha256") != data.sha256:
                raise ValueError(
                    f"{name}: refresh the original table before adding a panel from changed data."
                )
            if settings != defaults:
                raise ValueError(
                    f"{name}: reuse the saved layout. Select samples or conditions on the new panel."
                )
        elif before.get("sha256") != data.sha256:
            saved[name] = dict(**settings, file=data.name, sha256=data.sha256)
        tables[name] = {**settings, "source": data}
    if not refreshing:
        _record_workbooks(doc["paper"], by_path)
    return tables


def pair(table, rule, sample, link, cache):
    if link.get("layout") == "records":
        from .records import select

        return {**select(table, rule, sample, link, cache), **link.get("units", {})}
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
            if table.rows[2][i] == sample and quantity(rule, header(h)[0]) == q
        ]
        if len(found) != 1:
            raise ValueError(
                f"{table.name}: expected one {q} column for sample {sample}, found {len(found)}."
            )
        index = found[0]
        if not str(table.rows[1][index] or "").strip() and not (
            custom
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


def _legend(style, sid, condition):
    title = style.get("label", sid)
    return title if condition is None else f"{title} {condition}"


GROUP_FIELDS = {
    "component",
    "components",
    "table",
    "samples",
    "condition",
    "conditions",
    "series_role",
}
CUSTOM_FIELDS = {
    "x_label",
    "y_label",
    "x_unit",
    "y_unit",
    "z_unit",
    "x_scale",
    "y_scale",
}
KEY_FIELDS = (
    "group_styles",
    "group_order",
    "condition_title",
    "mean_marker",
    "facet",
    "field_palette",
    "legend_mode",
    "condition_labels",
    "corner_label",
    "segment_column",
    "y_limits",
)
LINK_FIELDS = {
    *KEY_FIELDS,
    "axes",
    "bounds",
    "evidence_for",
    "connect",
    "point_labels",
    "show_values",
    "require_statistics",
    "groups",
    "x",
    "y",
    "z",
    "review_with",
    "statistic",
    "row_mask",
}
# Linked panels use the ordinary drawing options. The source table owns all channel labels.
DRAWING_FIELDS = (
    FIGURE - COLUMNS - {"series", "x_label", "y_label", "category_ids", "boxes"}
)


def _groups(req, tables, styles, *, is_grid, records):
    if "groups" in req and GROUP_FIELDS.intersection(req):
        raise ValueError("Put the table and samples in each group.")
    groups = req.get("groups", [{k: req[k] for k in GROUP_FIELDS if k in req}])
    if not isinstance(groups, list) or not groups:
        raise ValueError("Supply one or more table groups.")
    for group in groups:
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
        if "condition" in group and "conditions" in group:
            raise ValueError("Use condition or conditions once.")
        conditions = (
            [group["condition"]]
            if "condition" in group
            else group.get("conditions", config.get("conditions", [None]))
        )
        components = (
            [group["component"]] if "component" in group else group.get("components")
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
                    and condition not in styles[sid].get("conditions", {})
                ):
                    raise ValueError(
                        f"Undeclared sample or condition: {sid}, {condition}."
                    )
        yield (
            name,
            config,
            samples,
            conditions,
            group.get("series_role", "data"),
            components is not None,
        )


def _custom_channels(name, req, table, binding, sample):
    """Resolve named custom channels once. Refresh must find those same headings."""
    grid = name == "heatmap"
    records = binding.get("layout") == "records"
    roles = ["x", "z"] if grid else ["y"] if name == "categorical" else ["x", "y"]
    if grid:
        binding["y"] = "category"
        if req.get("y", "category") not in ("category", "Sample", "sample"):
            raise ValueError("Linked map rows must identify Sample.")
    candidates = [
        header(h)[0]
        for i, h in enumerate(table.headers)
        if (
            normal(h) not in {"sample", "condition", "statistic"}
            and not h.startswith("Mask:")
        )
        if records or (len(table.rows) > 2 and table.rows[2][i] == sample)
    ]
    units = {}
    for i, role in enumerate(roles):
        title = req.get(role)
        if title is None and len(candidates) == len(roles):
            title = candidates[i]
        if not isinstance(title, str) or not title.strip():
            raise ValueError(
                f"Identify the custom {role} column by its measured heading."
            )
        binding[role] = quantity(name, header(title)[0])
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


def expand(req, tables, styles, cache):
    name, rule = rule_for(req["rule_id"])
    custom = "custom" in (rule["x"], rule["y"])
    drawing = DRAWING_FIELDS | (CUSTOM_FIELDS if custom else set())
    only_keys(req, GROUP_FIELDS | LINK_FIELDS | drawing)
    categorical = rule["x"] == "category"
    is_grid = rule.get("marks") == "grid"
    if "z_unit" in req and not is_grid:
        raise ValueError("Only heatmaps support a z unit.")
    if "review_with" in req and (
        not categorical
        or not isinstance(req["review_with"], str)
        or not req["review_with"].strip()
    ):
        raise ValueError(
            "Use review_with to identify a quantitative panel for a summary bar."
        )
    if "statistic" in req and (
        categorical
        or req["statistic"] != "mean"
        or rule.get("marks") != "point"
        or req.get("marks", "point") != "point"
    ):
        raise ValueError("Only a measured scatter panel can select statistic=mean.")
    if "z" in req and not is_grid:
        raise ValueError("Only heatmaps support a z channel.")
    x = req.get("x", rule["x"])
    y = req.get("y", rule["y"])
    for key, q in (("x", x), ("y", y)):
        if rule[key] == "custom":
            continue
        choices = rule.get(key + "_options", [rule[key]])
        if len(choices) > 1 and key not in req or q not in choices:
            raise ValueError(f"{name}: specify {key} from {choices}.")
    if categorical and (
        req.get("marks", rule["marks"])
        not in (("point",) if rule["marks"] == "point" else ("bar", "box", "point"))
    ):
        raise ValueError(
            "Use the declared categorical mark, switching only between bar and box."
        )
    base = dict(x=x, y=y)
    mode = req.get("legend_mode")
    if "facet" in req and not (
        is_grid
        and req["facet"] == "horizontal"
        and (rule["y"] == "category" or name == "heatmap")
    ):
        raise ValueError("Horizontal facets require sample profiles.")
    if "mean_marker" in req and not (
        req.get("connect")
        and req.get("show_values")
        and type(req["mean_marker"]) is bool
    ):
        raise ValueError("mean_marker requires connected means with specimen values.")
    if "condition_title" in req and not (
        mode == "layered"
        and isinstance(req["condition_title"], str)
        and req["condition_title"].strip()
    ):
        raise ValueError("Supply a shared heading for layered conditions.")
    if "group_order" in req:
        order = req["group_order"]
        if not (
            (mode in ("overview", "detail") or name == "performance_radar")
            and isinstance(order, list)
            and all(isinstance(k, str) and k.strip() for k in order)
            and len(set(order)) == len(order)
        ):
            raise ValueError("Specify distinct group names in legend order.")
    if "group_styles" in req:
        if mode != "overview" or not isinstance(req["group_styles"], dict):
            raise ValueError("Declare group_styles on overview keys.")
        for group, obj in req["group_styles"].items():
            only_keys(obj, {"color", "marker", "edge"})
            if (
                not group.strip()
                or obj.get("marker") not in POINT_MARKERS
                or not all(
                    re.fullmatch("#[a-fA-F0-9]{6}", obj.get(k, ""))
                    for k in ("color",) + (("edge",) if "edge" in obj else ())
                )
            ):
                raise ValueError(
                    "Provide a marker and hex color for each overview group."
                )
    if "legend_mode" in req and not (
        mode in ("detail", "overview")
        and name == "performance_comparison"
        or mode == "layered"
        and not categorical
        and req.get("marks", rule.get("marks", "line")) == "line"
    ):
        raise ValueError(
            "Use overview/detail for performance comparisons or layered for lines."
        )
    for k in ("corner_label", "segment_column"):
        if k in req and (not isinstance(req[k], str) or not req[k].strip()):
            raise ValueError(f"Use nonempty text for {k}.")
    if "segment_column" in req and (
        categorical
        or req.get("marks", rule.get("marks", "line")) not in ("line", "point_line")
    ):
        raise ValueError("Only measured curves have model segments.")
    if "y_limits" in req:
        if "y_padding" in req or "phase_range_deg" in req:
            raise ValueError("Use one y-axis range policy.")
        limits = req["y_limits"]
        if (
            not isinstance(limits, list)
            or len(limits) != 2
            or is_grid
            or name == "performance_radar"
            or any(type(v) not in (float, int) for v in limits)
            or limits[0] >= limits[1]
        ):
            raise ValueError("Supply increasing y_limits for a Cartesian panel.")
    base.update({k: req[k] for k in KEY_FIELDS if k in req})
    if name == "performance_radar":
        if (
            not isinstance(req.get("axes"), list)
            or not 3 <= len(req["axes"]) <= 8
            or any(
                not isinstance(a, dict) or not {"unit", "name"} <= a.keys()
                for a in req["axes"]
            )
        ):
            raise ValueError("Declare 3–8 ordered performance axes with name and unit.")
        if req.get("marks", "point") != "point" or any(
            k in req
            for k in (
                "line_only",
                "x_scale",
                "y_scale",
                "reference_lines",
                "statistic",
                "row_mask",
                "connect",
                "show_values",
                "point_labels",
            )
        ):
            raise ValueError(
                "Radar uses fixed polar geometry and measured point markers."
            )
        base.update(axes=req["axes"], x="radial_x", y="radial_y")
    elif "axes" in req:
        raise ValueError("Performance axes require performance_radar.")
    if "bounds" in req:
        if (
            not categorical
            or not isinstance(req["bounds"], list)
            or len(set(req["bounds"])) != 2
            or len(req["bounds"]) != 2
        ):
            raise ValueError(
                "Supply distinct [low, high] column names for absolute bounds."
            )
        base["bounds"] = req["bounds"]
    if "evidence_for" in req:
        if "bounds" not in req or not isinstance(req["evidence_for"], str):
            raise ValueError("Attach absolute bounds to a named main panel.")
        base["evidence_for"] = req["evidence_for"]
    for flag in ("connect", "show_values", "point_labels"):
        if flag in req:
            if req[flag] and (
                is_grid
                or (flag == "show_values" and not categorical)
                or (
                    flag == "point_labels"
                    and req.get("marks", rule.get("marks")) != "point"
                )
            ):
                raise ValueError(f"Unsupported {flag} for these marks.")
            if type(req[flag]) is not bool:
                raise ValueError(f"{flag} must be boolean.")
            base[flag] = req[flag]
    if "row_mask" in req:
        mask = req["row_mask"]
        if (
            categorical
            or is_grid
            or "statistic" in req
            or not isinstance(mask, str)
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,47}", mask)
        ):
            raise ValueError(
                "A named row_mask selects measured XY rows only. Use a simple letter-led identifier."
            )
        base["row_mask"] = mask
    if categorical:
        base["form"] = req.get("marks", rule["marks"])
        if req.get("connect") and base["form"] != "point":
            raise ValueError("Connect requires a point series.")
        if "review_with" in req:
            base["review_panel"] = req["review_with"]
    if "statistic" in req:
        base["statistic"] = req["statistic"]
    if is_grid and not custom:
        if req.get("z", rule["z"]) != rule["z"]:
            raise ValueError("Select the heatmap quantity declared by the rule.")
        base["z"] = rule["z"]
    series, links = [], []
    groups = _groups(
        req,
        tables,
        styles,
        is_grid=is_grid,
        records=categorical
        or is_grid
        or "axes" in base
        or "statistic" in req
        or "row_mask" in req
        or "segment_column" in req,
    )
    for table, config, samples, conditions, role, components in groups:
        if components and (
            not categorical or base["form"] == "box" or not all(conditions)
        ):
            raise ValueError("Components require named categorical parts.")
        binding = dict(base, table=table)
        if config["layout"] == "records":
            binding["layout"] = "records"
        if "sheet" in config:
            binding["sheet"] = config["sheet"]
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
                link = dict(binding, condition=condition)
                if components:
                    link.update(condition=None, component=condition)
                if "axes" in binding:
                    link["role"] = styles[sid].get("role", "sample")
                    if "radar" in styles[sid]:
                        link["radar"] = styles[sid]["radar"]
                if name in ("performance_comparison", "performance_radar"):
                    link["material"] = styles[sid].get(
                        "material", styles[sid].get("label", sid)
                    )
                cols = pair(config["source"], name, sid, link, cache)
                series.append(
                    dict(
                        **cols,
                        sample_id=sid,
                        series_role=role,
                        label=_legend(styles[sid], sid, condition),
                    )
                )
                links.append(link)
    single = len({s.get("sample_id") for s in series}) == 1
    for item, link in zip(series, links, strict=True):
        if is_grid:
            continue
        if single and link["condition"] and not categorical:
            link["short"] = True
        item["label"] = series_label(
            styles[item["sample_id"]], item["sample_id"], link, item["series_role"]
        )
    if categorical:
        summaries = {"statistics" in s["source"].selection["details"] for s in series}
        if len(summaries) != 1:
            raise ValueError(
                "Keep single measurements and mean ± SD summaries in separate panels."
            )
        if (
            "require_statistics" in req
            and req["require_statistics"] is not summaries.pop()
        ):
            raise ValueError(
                "Repeat must preserve the original statistics and replicate requirements."
            )
    labels = req.get("condition_labels", {})
    keys = {s["condition"] for s in links}
    if (
        not isinstance(labels, dict)
        or not labels.keys() <= keys
        or any(not isinstance(v, str) or not v.strip() for v in labels.values())
        or len({labels.get(k, k) for k in keys}) != len(keys)
    ):
        raise ValueError("Map known conditions to distinct nonempty labels.")
    if mode == "layered":
        pairs = {
            (s["sample_id"], b["condition"]) for s, b in zip(series, links, strict=True)
        }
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
    args = {k: v for k, v in req.items() if k in drawing or k == "field_palette"}
    for dim in ("x", "y"):
        label, unit = args.get(dim + "_label"), args.get(dim + "_unit")
        if label and unit and header(label)[1] is None:
            args[dim + "_label"] = label + unit_suffix(canonical_unit(unit))
    if categorical:
        args.setdefault(
            "legend",
            len({s["sample_id"] for s in series}) < len(series)
            and base["form"] != "box",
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
    return {**args, "series": series}, links


def series_label(style, sid, link, role):
    cond = link.get("component", link["condition"])
    label = cond if link.get("short") else _legend(style, sid, cond)
    if role != "data" and not link.get("short") and (role == "fit" or cond is None):
        return f"{label} ({role})"
    return label


def style_panel(fig, styles, link=None, *, restyle=False):
    """Project a shared style before fitting, then enforce it on later edits."""
    view = fig["spec"]["views"][0]
    used = {}
    publication = fig["spec"].get("publication_spacing")
    contract = fig["spec"].get("rendering_contract")
    caps = capabilities(contract)
    channels = {}
    shared_condition = (
        len(
            {
                item.get("condition")
                for item in (link or [src.get("link", {}) for src in fig["sources"]])
            }
        )
        == 1
    )
    for i, (src, layer) in enumerate(
        zip(fig["sources"], data_layers(view), strict=True)
    ):
        if link is not None:
            src["link"] = link[i]
        if "link" not in src:
            continue
        condition = src["link"].get("condition")
        if any(src["link"][k] != layer["mapping_semantics"][k] for k in ("x", "y")):
            raise ValueError(
                "Source quantity differs from the requested paper channel."
            )
        if "z" in src["link"]:
            z = src["link"]["z"]
            col = fig["datasets"][src["dataset_id"]]["columns"]["z"]
            if fig["rule_id"] == "heatmap":
                title, unit = header(col["label"])
                valid = (
                    quantity("heatmap", title) == z and layer["label"] == col["label"]
                )
            else:
                title, unit = catalog()["axes"][z][:2]
                valid = col["unit"] == unit and layer["label"] == title + unit_suffix(
                    unit
                )
            if not valid:
                raise ValueError(f"{fig['name']}: invalid heatmap quantity or unit.")
            labels = [
                _legend(styles[s], s, condition) for s in src["link"]["row_samples"]
            ]
            axis = view["axes"][1]
            if link is not None or restyle:
                axis.update(
                    ticks=list(range(1, len(labels) + 1)),
                    tick_labels=labels,
                    ticks_mode="fixed",
                )
            if axis.get("tick_labels") != labels or axis["ticks"] != list(
                range(1, len(labels) + 1)
            ):
                raise ValueError("Map rows must match the paper samples.")
            used["grid"] = z
            continue
        sid = src["sample_id"]
        style = styles[sid]
        color = style["color"] if condition is None else style["conditions"][condition]
        binding = src["link"]
        role = src.get("series_role", "data")
        base_color = color
        color = style_parts(binding, color, contract, caps.publication_marks)
        if role in ("masked", "flagged", "baseline"):
            color = "#888888" if role == "baseline" else "#949494"
        write = link is not None or restyle
        if "axes" in binding:
            from .radar import check

            check(fig, src, layer, style, write)
        appearance = style.get("appearance", {})
        marker = style["marker"]
        if "axes" in binding and binding["role"] == "sample":
            color = appearance.get("radar_color", color)
            marker = appearance.get("radar_marker", marker)
        owner = (sid, condition)
        mode = binding.get("legend_mode")
        if publication and (
            binding.get("connect")
            or (
                "bounds" in binding
                and "component" in binding
                and binding["form"] == "point"
            )
        ):
            owner = binding.get("component", condition)
            index = channels.setdefault(owner, len(channels))
            palette = catalog()["condition_colors"]
            if index >= len(palette):
                raise ValueError("Too many condition-led series for the palette.")
            if "component" in binding:
                color = palette[(index + 1) % len(palette)]
            else:
                color = palette[index]
            if not (caps.specimen_shapes and binding.get("show_values")):
                marker = POINT_MARKERS[index]
        if mode == "layered" and write and "condition_key" in layer:
            layer["sample_key"] = style.get("label", sid)
        palette_entry = {}
        if binding.get("grouped_legend"):
            group = style.get(
                "group",
                "References" if style.get("role") == "reference" else "This work",
            )
            field = "overview_key" if mode == "overview" else "key_group"
            if mode == "overview":
                owner = group
                palette_entry = binding.get("group_styles", {}).get(group, {})
                if caps.publication_marks:
                    peers = (
                        s["sample_id"]
                        for s in fig["sources"]
                        if styles[s["sample_id"]].get(
                            "group",
                            "References"
                            if styles[s["sample_id"]].get("role") == "reference"
                            else "This work",
                        )
                        == group
                    )
                    exemplar = styles[min(peers)]
                    color, marker = (
                        palette_entry.get("color", exemplar["color"]),
                        palette_entry.get("marker", exemplar["marker"]),
                    )
                else:
                    color, marker = channels.setdefault(group, (style["color"], marker))
            elif mode == "detail" and style.get("role") != "reference":
                owner, color = sid, style["color"]
                if write:
                    layer["sample_key"] = style.get("label", sid)
            if write:
                layer[field] = group
                order = binding.get("group_order", [])
                layer["key_rank"] = order.index(group) if group in order else len(order)
            if layer.get(field) != group:
                raise ValueError("Inconsistent legend group.")
        if binding.get("point_labels"):
            if write:
                layer["point_label"] = style.get("label", sid)
            if layer.get("point_label") != style.get("label", sid):
                raise ValueError("Point label differs from its sample.")
        if "material" in binding and binding["material"] != style.get(
            "material", style.get("label", sid)
        ):
            raise ValueError("Material differs from its sample profile.")
        expected_label = series_label(style, sid, binding, role)
        if restyle:
            layer["label"] = layer["legend"]["label"] = expected_label
        if layer["label"] != expected_label:
            raise ValueError(f"{sid}: legend differs from the paper sample.")
        if "categories" in src:
            ticks = view["axes"][0]["tick_labels"]
            slot = binding.get("slot", i + 1) - 1
            label = (
                style.get("label", sid)
                if shared_condition or "slot" in binding
                else layer["label"]
            )
            if link is not None or restyle:
                ticks[slot] = label
            if ticks[slot] not in {label, layer["label"]}:
                raise ValueError(
                    f"{sid}: category label differs from the paper sample."
                )
        identity = (
            color.lower(),
            marker if any(m["type"] == "point" for m in layer["marks"]) else None,
        )
        if (
            role not in ("masked", "flagged", "baseline")
            and identity in used
            and "categories" not in src
            and used[identity] != owner
        ):
            raise ValueError(
                "Two samples have indistinguishable paper styles in one panel."
            )
        if role not in ("masked", "flagged", "baseline"):
            used[identity] = owner
        point = dict(marker_color=color, marker=marker)
        if publication and style.get("role") == "reference" and "material" in binding:
            if caps.physical_layout and "axes" in binding:
                point.update(marker_fill_color="#ffffff")
            elif caps.publication_marks:
                point.update(
                    marker_fill_color=color
                    if palette_entry
                    else tint(color, contract_value("reference.tint", contract)),
                    marker_color=palette_entry.get(
                        "edge", contract_value("reference.edge", contract)
                    ),
                )
            else:
                point.update(marker_fill_color="#ffffff", marker_line_width_pt=0.8)
        if publication and binding.get("form") == "box":
            if caps.publication_marks:
                point.update(specimen_style(contract))
            elif not write:
                point.update(
                    {
                        k: v
                        for k, v in layer["marks"][0]["style"].items()
                        if k in ("marker_size_pt", "marker_line_width_pt")
                    }
                )
        if palette_entry.get("edge"):
            point.update(marker_color=palette_entry["edge"], marker_fill_color=color)
        bar = dict(fill_color=color)
        box = dict(fill_color=color)
        if caps.sample_fills and binding.get("form") == "bar" and shared_condition and "component" not in binding:
            bar["fill_color"] = appearance.get("bar_fill", tint(color, contract_value("bar.single_tint", contract)))
        if caps.physical_layout and binding.get("form") == "bar":
            bar.update(border_color=style["color"])
        if caps.sample_fills and binding.get("form") == "box":
            box.update(
                fill_color=appearance.get("box_fill", tint(color, contract_value("box.fill_tint", contract))),
                border_color=appearance.get("box_border", tint(color, contract_value("box.edge_tint", contract))),
                fill_opacity=1.0,
            )
            point.update(marker_color=appearance.get("box_point",color),
                         marker_opacity=contract_value("box.point_opacity", contract))
        if (
            caps.publication_marks
            and binding.get("stacked")
            and binding["part"] == binding["parts"] - 1
            and binding["part"]
        ):
            bar.update(
                border_color=base_color,
                border_width_pt=contract_value("bar.stack_outline_pt", contract),
                baseline_border_visible=caps.physical_layout,
            )
        for mark in layer["marks"]:
            expected = {
                "line": dict(line_color=color),
                "point": point,
                "bar": bar,
                "boxplot": box,
                "errorbar": dict(line_color=color)
                if publication and binding.get("form") == "point"
                else {},
                "band": {},
            }[mark["type"]]
            if link is not None or restyle:
                mark["style"].update(expected)
            elif any(mark["style"].get(k) != v for k, v in expected.items()):
                raise ValueError(f"{sid}: style differs from the paper profile.")
    if not used:
        return
    for scale, axis in zip(fig["spec"]["scales"], view["axes"], strict=True):
        key = scale["quantity"]
        if catalog()["rules"][fig["rule_id"]][scale["dimension"]] == "custom":
            continue
        suffix = unit_suffix(scale["unit"])
        label = catalog()["axes"][key][0] + suffix
        if not publication and key == "offset_heat_flow":
            label = "Offset heat flow" + suffix
        actual = axis["label"]
        if fig["rule_id"] in {"dsc_curve", "dsc_offset_curve"} and key in {
            "heat_flow",
            "offset_heat_flow",
        }:
            actual = re.sub(r"\s+Endo [↑↓]$", "", actual)
        runs = catalog()["label_runs"].get(key)
        if runs and suffix:
            runs = [*runs, {"text": suffix, "italic": False}]
        if actual != label or axis.get("label_runs") != runs:
            raise ValueError(
                f"{fig['name']}: expected canonical label and typography {label}."
            )


def check_units(fig, units):
    """Explicit global units take precedence. Otherwise enforce each rule separately."""
    channels = [(s["quantity"], s["unit"]) for s in fig["spec"]["scales"]]
    for src in fig["sources"]:
        if z := src.get("link", {}).get("z"):
            channels.append(
                (z, fig["datasets"][src["dataset_id"]]["columns"]["z"]["unit"])
            )
    for key, unit in channels:
        scoped = f"{fig['rule_id']}.{key}"
        for pin in [key, scoped] if key in units else [scoped]:
            if units.setdefault(pin, unit) != unit:
                raise ValueError(
                    f"{fig['name']}: {pin} requires {units[pin]!r}, received {unit!r}. Convert explicitly."
                )


def preflight(doc):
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
        style_panel(fig, policy["samples"])
        check_units(fig, units)
        checked.append(fig["plot_id"])
    return {"linked_plots": checked, "independent_plots": independent, "units": units}


def panel_code(code):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,30}", code) or code.lower() in {
        "contents",
        "trace",
        "history",
    }:
        raise ValueError(
            "Use a short panel code valid for both a filename and an Excel sheet."
        )
    return code.lower()


def repeat(request):
    """Recover only the selected linked channels. Create fresh figures from new tables."""
    from . import project

    only_keys(request, {"file", "expected_generation", "panels", "tables"})
    from .snapshot import open_source

    path, source, generation, _ = open_source(request["file"])
    if generation != request["expected_generation"]:
        raise project.Conflict(
            "Reopen the reference project and review its current panels."
        )
    panels = request.get("panels")
    if "panels" not in request:
        panels = {fig["name"]: fig["plot_id"] for fig in source["figures"]}
        if len(panels) != len(source["figures"]):
            raise ValueError(
                "Specify distinct panel names before repeating a full paper."
            )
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
        k: dict(v) if isinstance(v, dict) else dict(source=v)
        for k, v in request["tables"].items()
    }
    needed = {
        s["link"]["table"] for f in requested for s in f["sources"] if "link" in s
    }
    include_sheets(source, tables, selected=needed)
    specs = []
    samples = {}
    reviews = {}
    selected = set()
    units = {}
    for code, pid in panels.items():
        fig = project.select(source, pid)
        if fig["rule_id"] in {"dsc_curve", "dsc_offset_curve"} and any(
            "Endo " in a["label"] for a in fig["spec"]["views"][0]["axes"]
        ):
            raise ValueError(
                f"{code}: confirm the endotherm direction on the new data explicitly."
            )
        groups = []
        channels = set()
        settings = {}
        for src in fig["sources"]:
            if "link" not in src:
                raise ValueError(
                    f"{code}: only repeat panels linked to prepared tables."
                )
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
        specs.append(
            dict(rule_id=fig["rule_id"], x=x, y=y, name=code, groups=groups, **settings)
        )
    origin = dict(
        file=path,
        project_id=source["project_id"],
        generation=generation,
        panels=panels,
        reviews=reviews,
    )
    paper = dict(samples=samples, units=units, tables=tables)
    saved = [
        p
        for p in source.get("preferences", [])
        if (
            p["scope"]["rule_id"],
            p["scope"]["x_quantity"],
            tuple(p["scope"]["y_quantities"]),
        )
        in selected
    ]
    return specs, paper, origin, saved
