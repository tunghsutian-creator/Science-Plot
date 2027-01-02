"""Validate linked channels and display options before reading each series."""

import re
from sciplot_core.plot_grammar.styles import POINT_MARKERS
from .prepare import FIGURE, COLUMNS, STROKE_FIELDS, only_keys
from .contracts import AXIS_INPUTS, AXIS_OPTIONS

GROUP_FIELDS = {
    *STROKE_FIELDS,
    "component",
    "components",
    "table",
    "samples",
    "condition",
    "conditions",
    "series_role",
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
    "quality_flag",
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
# View limits pass through to the same scale validator as direct bindings.
DRAWING_FIELDS = (
    (FIGURE - COLUMNS - {"series", "category_ids", "boxes"})
    | AXIS_OPTIONS
    | AXIS_INPUTS
    | {"legend_location", "legend_frame_visible", "waterfall", "decorations"}
)


def normalize_legend(view):
    """Lower a public legend object to existing view drawing options."""
    legend = view.get("legend")
    if isinstance(legend, dict):
        only_keys(legend, {"location", "frame_visible", "columns", "visible"})
        view["legend"] = legend.get("visible", True)
        for k in ("columns", "location", "frame_visible"):
            if k in legend:
                if "legend_" + k in view:
                    raise ValueError(f"Supply legend.{k} or legend_{k} only once.")
                view["legend_" + k] = legend[k]
    if "legend" in view and type(view["legend"]) is not bool:
        raise ValueError(
            "Use a boolean legend or an object with visible, location, columns and frame_visible."
        )
    if "legend_location" in view or "legend_frame_visible" in view:
        from sciplot_core.plot_grammar.schema import guide_schema

        options = guide_schema()["properties"]["location"]["enum"]
        if view.get("legend_location", "inside-best") not in options:
            raise ValueError(f"Choose legend_location from {options}.")
        if type(view.get("legend_frame_visible", True)) is not bool:
            raise ValueError("Use a boolean legend_frame_visible.")
        view.setdefault("legend", True)
    if "legend_columns" in view:
        n = view["legend_columns"]
        if n != "auto" and (type(n) is not int or not 1 <= n <= 32):
            raise ValueError("Use legend_columns='auto' or an integer from 1 to 32.")


def measured_key(name, role, selector, table, binding, choices=None):
    """Bind a measured heading once. Never persist a positional selector across refreshes."""
    from sciplot_core.rendering_contract.quantities import header
    from .contracts import quantity
    from .tables import index_for, normal

    if choices and selector in choices:
        return selector
    if not (type(selector) is int or isinstance(selector, str) and selector.strip()):
        raise ValueError(f"Select {role} by quantity ID, measured heading or zero-based column.")
    names = table.headers
    paired = binding.get("layout") != "records"
    try:
        i = index_for(names, selector)
    except ValueError:
        if not isinstance(selector, str):
            raise
        title, unit = header(selector)
        if paired and selector in names:
            i = names.index(selector)  # shared heading, resolved once per sample in pair()
        elif unit is None and choices and quantity(name, title) in choices:
            return quantity(name, title)
        else:
            raise
    title, unit = header(names[i])
    if paired and len(table.rows) > 1:
        unit = unit or table.rows[1][i]
    if choices == ["category"] and normal(title) == "sample":
        return "category"
    if normal(title) in {"sample", "condition", "component", "statistic"} or title.startswith(
        "Mask:"
    ):
        raise ValueError(f"Select a measured {role} column, received {names[i]!r}.")
    key = quantity(name, title, unit)
    if choices and key not in choices:
        raise ValueError(f"{name}: {names[i]!r} cannot supply {role}. Select from {choices}.")
    binding.setdefault("headings", {})[role] = names[i]
    return key


def _channels(req, name, rule, categorical, is_grid):
    if "z_unit" in req and not is_grid:
        raise ValueError("Only heatmaps support a z unit.")
    if "review_with" in req and (
        not categorical or not isinstance(req["review_with"], str) or not req["review_with"].strip()
    ):
        raise ValueError("Use review_with to identify a quantitative panel for a summary bar.")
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
    for key in ("x", "y"):
        if rule[key] == "custom":
            continue
        choices = rule.get(key + "_options", [rule[key]])
        if len(choices) > 1 and key not in req and key not in rule.get("default_on_generic", ()):
            raise ValueError(f"{name}: specify {key} from {choices}.")
    if categorical and (req.get("marks", rule["marks"]) not in ("bar", "box", "point")):
        raise ValueError(
            "Use the declared categorical mark. For grouped_points use rule_id=categorical with Sample, Condition and a response column."
        )
    base = dict(x=x, y=y)
    return base


def _group_keys(req, mode, name):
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
        req["group_styles"] = {k: dict(v) for k, v in req["group_styles"].items()}
        for group, obj in req["group_styles"].items():
            only_keys(obj, {"color", "marker", "edge"})
            if "marker" in obj and isinstance(obj["marker"], str):
                from sciplot_core.plot_grammar.styles import normalize_marker

                obj["marker"] = normalize_marker(obj["marker"])
            if (
                not group.strip()
                or obj.get("marker") not in POINT_MARKERS
                or not all(
                    re.fullmatch("#[a-fA-F0-9]{6}", obj.get(k, ""))
                    for k in ("color",) + (("edge",) if "edge" in obj else ())
                )
            ):
                raise ValueError("Provide a marker and hex color for each overview group.")


def _key_options(req, name, rule, categorical, is_grid):
    mode = req.get("legend_mode")
    if "facet" in req and not (
        is_grid and req["facet"] == "horizontal" and (rule["y"] == "category" or name == "heatmap")
    ):
        raise ValueError("Horizontal facets require sample profiles.")
    if "mean_marker" in req and not (
        req.get("connect") and req.get("show_values") and type(req["mean_marker"]) is bool
    ):
        raise ValueError("mean_marker requires connected means with specimen values.")
    if "condition_title" in req and not (
        mode == "layered"
        and isinstance(req["condition_title"], str)
        and req["condition_title"].strip()
    ):
        raise ValueError("Supply a shared heading for layered conditions.")
    _group_keys(req, mode, name)
    if "legend_mode" in req and not (
        mode in ("detail", "overview")
        and name == "performance_comparison"
        or mode == "layered"
        and not categorical
        and req.get("marks", rule.get("marks", "line")) == "line"
    ):
        raise ValueError("Use overview/detail for performance comparisons or layered for lines.")


def _limits_and_segments(req, name, rule, categorical, is_grid):
    for k in ("corner_label", "segment_column"):
        if k in req and (not isinstance(req[k], str) or not req[k].strip()):
            raise ValueError(f"Use nonempty text for {k}.")
    if "segment_column" in req and (
        categorical or req.get("marks", rule.get("marks", "line")) not in ("line", "point_line")
    ):
        raise ValueError("Only measured curves have model segments.")
    if "limits" in req:
        only_keys(req["limits"], {"x", "y"})
        for dim in req["limits"]:
            if (
                dim + "_padding" in req
                or dim == "y"
                and ("y_limits" in req or "phase_range_deg" in req)
            ):
                raise ValueError(f"Use one {dim}-axis range policy.")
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


def _radar_axes(req, name, base):
    if name == "performance_radar":
        from .radar import validate_axes

        validate_axes(dict(kind="radar", axes=req.get("axes")), max_axes=8)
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
            raise ValueError("Radar uses fixed polar geometry and measured point markers.")
        base.update(axes=req["axes"], x="radial_x", y="radial_y")
    elif "axes" in req:
        raise ValueError("Performance axes require performance_radar.")


def _intervals(req, base, categorical):
    if "bounds" in req:
        if (
            not categorical
            or not isinstance(req["bounds"], list)
            or len(set(req["bounds"])) != 2
            or len(req["bounds"]) != 2
        ):
            raise ValueError("Supply distinct [low, high] column names for absolute bounds.")
        base["bounds"] = req["bounds"]
    if "evidence_for" in req:
        if "bounds" not in req or not isinstance(req["evidence_for"], str):
            raise ValueError("Attach absolute bounds to a named main panel.")
        base["evidence_for"] = req["evidence_for"]


def _flags(req, rule, base, categorical, is_grid):
    for flag in ("connect", "show_values", "point_labels"):
        if flag in req:
            if req[flag] and (
                is_grid
                or (flag == "show_values" and not categorical)
                or (flag == "point_labels" and req.get("marks", rule.get("marks")) != "point")
            ):
                raise ValueError(f"Unsupported {flag} for these marks.")
            if type(req[flag]) is not bool:
                raise ValueError(f"{flag} must be boolean.")
            base[flag] = req[flag]
    if "row_mask" in req:
        if categorical or is_grid or "statistic" in req:
            raise ValueError("A named row_mask selects measured XY rows only.")
        validate_mask(req["row_mask"])
        base["row_mask"] = req["row_mask"]


def validate_mask(mask):
    if not isinstance(mask, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,47}", mask):
        raise ValueError("Use a simple letter-led row_mask identifier.")


def binding_options(req, name, rule):
    custom = "custom" in (rule["x"], rule["y"])
    drawing = DRAWING_FIELDS | ({"z_unit"} if custom else set())
    only_keys(req, GROUP_FIELDS | LINK_FIELDS | drawing)
    categorical = rule["x"] == "category"
    is_grid = rule.get("marks") == "grid"
    base = _channels(req, name, rule, categorical, is_grid)
    base.update({k: req[k] for k in AXIS_INPUTS if k.endswith("unit_unreported") and k in req})
    if not custom:
        units = {k: req[k] for k in ("x_unit", "y_unit") if k in req}
        if any(not isinstance(v, str) for v in units.values()):
            raise ValueError("Supply text units.")
        if units:
            base["units"] = units
    _key_options(req, name, rule, categorical, is_grid)
    _limits_and_segments(req, name, rule, categorical, is_grid)
    base.update({k: req[k] for k in KEY_FIELDS if k in req})
    _radar_axes(req, name, base)
    _intervals(req, base, categorical)
    _flags(req, rule, base, categorical, is_grid)
    if categorical:
        base["form"] = req.get("marks", rule["marks"])
        if req.get("connect") and base["form"] == "box":
            raise ValueError(
                "Select a box center using a replicates binding and connect=mean or median."
            )
        if req.get("show_values") and base["form"] != "point":
            raise ValueError("Use replicates with projection.points for observations over bars.")
        if "review_with" in req:
            base["review_panel"] = req["review_with"]
    if "statistic" in req:
        base["statistic"] = req["statistic"]
    if is_grid and not custom:
        base["z"] = req.get("z", rule["z"])
    return base, drawing
