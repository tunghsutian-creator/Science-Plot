"""Materialise declared quantities and the house style into a self-contained figure."""

from __future__ import annotations

from uuid import uuid4

from sciplot_core.plot_grammar.authoring import (
    curve_marks,
    single_view_figure,
    view_legend,
)
from sciplot_core.plot_grammar.compiler import compile_figure, fit_figure_width
from sciplot_core.plot_grammar.domain_values import numeric_axis
from sciplot_core.plot_grammar.scalar_grids import scalar_grid_edges
from sciplot_core.rendering_contract import contract_value

from . import project
from sciplot_core.rendering_contract.quantities import catalog
from .contracts import rule_for, validate_labels
from .prepare import archive_script, measurements


def axis_pair(role, coord, columns, policy, categories, grid):
    values = [
        v
        for series in columns
        for key, col in series.items()
        if key == role or key.startswith(role + "_")
        for v in col["values"]
    ]
    limits = None
    if role == "x" and categories:
        limits = [0.5, len(categories) + 0.5]
    if grid:
        limits = scalar_grid_edges(grid[role + "_values"])
    scale_type = coord["scale"]
    domain, ticks = numeric_axis(values, dimension=role, transform=scale_type)
    zero = policy.get("zero_" + role, False)
    bounds = {
        "minimum": {"mode": "auto_zero_if_nonnegative" if zero else "auto"},
        "maximum": {"mode": "auto"},
    }
    if limits:
        domain = list(limits)
        bounds = {
            key: {"mode": "fixed", "value": val}
            for key, val in zip(bounds, limits, strict=True)
        }
    scale = {
        "id": "scale:" + role,
        "dimension": role,
        "transform": scale_type,
        "domain": domain,
        "domain_rule": bounds,
        "unit": coord["unit"],
        "quantity": coord["quantity"],
        "direction": coord["direction"],
    }
    if "quantity_members" in coord:
        scale["quantity_members"] = coord["quantity_members"]
    axis = {
        "id": "axis:" + role,
        "scale_id": scale["id"],
        "side": "bottom" if role == "x" else "left",
        "label": coord["label"],
        "visible": True,
        "label_visible": True,
        "ticks": ticks,
        "ticks_mode": "automatic",
        "style": {},
    }
    if coord.get("label_runs"):
        axis["label_runs"] = coord["label_runs"]
    if role == "x" and categories:
        axis.update(
            ticks=list(range(1, len(categories) + 1)),
            tick_labels=categories,
            ticks_mode="fixed",
        )
    if policy.get("hide_" + role + "_ticks"):
        axis.update(ticks=[], ticks_mode="fixed", style={"minor_ticks_visible": False})
    return scale, axis


def grid_values(cols):
    xs, ys = (cols[r]["values"] for r in ("x", "y"))
    gx, gy = sorted(set(xs)), sorted(set(ys))
    if (
        min(len(gx), len(gy)) < 2
        or len(gx) * len(gy) != len(xs)
        or len(set(zip(xs, ys, strict=True))) != len(xs)
    ):
        raise ValueError(
            "Provide exactly one value per grid coordinate, at least 2 by 2."
        )
    return {"x_values": gx, "y_values": gy}


def marks(identifier, options, kind, columns, grid):
    if grid:
        zs = columns["z"]["values"]
        return [
            {
                "id": "mark:scalar",
                "type": "scalar_grid",
                "style": {},
                "grid": grid,
                "automatic_color_range": "color_range" not in options,
                "color_range": options.get("color_range", [min(zs), max(zs)]),
            }
        ]
    if kind == "box":
        items = [{"id": identifier + ":points", "type": "point", "style": {}}]
        for i, label in enumerate(dict.fromkeys(options["boxes"]), 1):
            items.append(
                {
                    "id": identifier + f":box:{i}",
                    "type": "boxplot",
                    "style": dict(catalog()["box_style"]),
                    "position": i,
                    "width_data": 0.55,
                    "summary": options["boxes"][label],
                }
            )
        return items
    if kind == "bar":
        bar = catalog()["bar_style"]
        slots = len(columns["x"]["values"])
        items = [
            {
                "id": identifier + ":bar",
                "type": "bar",
                "style": {"border_width_pt": bar["border_width_pt"]},
                "baseline": 0.0,
                "width_data": min(
                    bar["max_slot_fraction"], slots * bar["panel_fraction"]
                ),
            }
        ]
    else:
        display = dict(options)
        if kind == "point_line" and "marker_every" not in options:
            display["marker_density"] = "physical"
        items = curve_marks(identifier, display, raw=kind == "line")
        if kind == "point":
            # Unlike paired marks, point-only measurements cannot be thinned.
            # Use a smaller footprint on dense traces and retain every observation.
            items = items[1:]
            size = catalog()["scatter"]
            budget = size["span_pt"] / len(columns["x"]["values"])
            if budget < size["normal_pt"]:
                diameter = max(size["minimum_pt"], budget)
                items[0]["style"].update(
                    marker_size_pt=diameter, marker_line_width_pt=diameter * 0.2
                )
    if "y_low" in columns:
        if any(
            not lo <= y <= hi
            for lo, y, hi in zip(
                *(columns[k]["values"] for k in ("y_low", "y", "y_high")), strict=True
            )
        ):
            raise ValueError("Each supplied interval must enclose its observation.")
        items.append({"id": identifier + ":error", "type": "errorbar", "style": {}})
    return items


def fit(fig):
    """Width selection already compiles and validates the complete resolved figure."""
    validate_labels(fig)
    spec = fig["spec"]
    contract = spec["rendering_contract"]
    presets = contract_value("canvas.size_presets", contract)
    height = float(contract_value("canvas.height_mm", contract))
    widths = sorted(
        {
            float(item["width_mm"])
            for item in presets.values()
            if float(item["height_mm"]) == height
            and float(item["width_mm"]) >= fig["min_width"]
        }
    )
    fitted, attempts = fit_figure_width(spec, fig["datasets"], widths)
    if fitted is None:
        raise ValueError(
            f"No declared size fits the axes and legend. Shorten labels or hide the legend. {attempts}"
        )
    fig["spec"] = fitted


def token(figure):
    return {
        "plot_id": figure["plot_id"],
        "revision": figure["revision"],
        "authority": "managed",
        "scientific_hash": project.digest(
            [
                figure["rule_id"],
                figure["datasets"],
                figure["sources"],
                figure["script"],
                [
                    [scale["dimension"], scale["quantity"], scale["unit"]]
                    for scale in figure["spec"]["scales"]
                ],
            ]
        ),
        "presentation_hash": project.digest(figure["spec"]),
    }


def compile_plot(fig):
    validate_labels(fig)
    tok = token(fig)
    return compile_figure(
        fig["spec"],
        fig["datasets"],
        scientific_hash=tok["scientific_hash"],
        presentation_hash=tok["presentation_hash"],
    )


def build(req, doc, cache):
    name, rule = rule_for(req.get("rule_id"))
    for key in ("stack", "legend", "line_only"):
        if key in req and type(req[key]) is not bool:
            raise ValueError(f"{key} must be a boolean.")
    if "color_range" in req and rule.get("marks") != "grid":
        raise ValueError("Only scalar grids have a color range.")
    if "name" in req and (not isinstance(req["name"], str) or not req["name"].strip()):
        raise ValueError("Supply a nonempty figure name.")
    data, records, coords, cats = measurements(req, name, rule, cache)
    kind = rule.get("marks", "line")
    if "boxes" in req:
        kind = "box"
    if kind == "box":
        if req.get("marks") == "bar" and "boxes" not in req:
            kind = "bar"
        elif "boxes" not in req or "marks" in req:
            raise ValueError(
                "Supply measured points and external boxes, or marks=bar for an already summarized table."
            )
    elif "marks" in req:
        if req["marks"] not in {"line", "point_line", "point"} or kind in {
            "grid",
            "bar",
        }:
            raise ValueError("Only curves support line, point_line and point.")
        kind = req["marks"]
    if req.get("line_only"):
        if kind not in {"line", "point_line"}:
            raise ValueError("This plot is not a line.")
        kind = "line"
    if "line_width_pt" in req and kind not in {"line", "point_line"}:
        raise ValueError("A line width requires a line.")
    if "marker_every" in req and kind not in {"point", "point_line"}:
        raise ValueError("Marker spacing requires a point mark.")
    if "endotherm" in req:
        if name != "dsc_curve" or req["endotherm"] not in {"up", "down"}:
            raise ValueError("DSC endotherm must be up or down.")
        coords["y"]["label"] += "   Endo " + ("↑" if req["endotherm"] == "up" else "↓")
    columns = [dataset["columns"] for dataset in data.values()]
    grid = grid_values(columns[0]) if kind == "grid" else {}
    scales, axes, layers = [], [], []
    for role, coord in coords.items():
        scale, axis = axis_pair(role, coord, columns, rule, cats, grid)
        scales.append(scale)
        axes.append(axis)
    if kind == "box":
        req = {**req, "boxes": {label: req["boxes"][label] for label in cats}}
    for i, record in enumerate(records):
        ident = f"layer:response:{i}"
        cols = columns[i]
        label = cols["z"]["label"] if grid else record["sample"]
        layers.append(
            {
                "id": ident,
                "dataset_id": record["dataset_id"],
                "mappings": {col: col for col in cols},
                "mapping_semantics": {
                    "x": coords["x"]["quantity"],
                    "y": record["y_quantity"],
                },
                "x_scale": "scale:x",
                "y_scale": "scale:y",
                "z_order": i,
                "style": {},
                "marks": marks(ident, req, kind, cols, grid),
                "role": "measurement",
                "label": label,
                "legend": {"visible": not bool(grid), "label": "" if grid else label},
            }
        )
    stacked = req.get("stack", rule.get("stack", False) and len(layers) > 1)
    if stacked and (kind != "line" or len(layers) < 2 or req.get("legend")):
        raise ValueError("A stack needs multiple lines without a separate legend.")
    guides = (
        []
        if grid
        else [
            view_legend(
                visible=req.get("legend", len(layers) > 1 and not stacked),
                columns=req.get("legend_columns", 1),
            )
        ]
    )
    spec = single_view_figure(scales=scales, axes=axes, layers=layers, guides=guides)
    spec["axis_layout_policy"] = "decorated_secondary_sides_v1"
    if stacked:
        spec["views"][0]["display_stack"] = "spectral_stack_v1"
    fig = {
        "plot_id": "plot:" + uuid4().hex[:24],
        "revision": 0,
        "rule_id": name,
        "name": req.get("name") or name,
        "spec": spec,
        "sources": records,
        "datasets": data,
        "script": archive_script(doc, req.get("script")),
        "min_width": rule.get("min_width", 0),
    }
    fit(fig)
    return fig
