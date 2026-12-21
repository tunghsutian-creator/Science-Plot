"""Materialise declared quantities and the house style into a self-contained figure."""

from __future__ import annotations

from uuid import uuid4

from sciplot_core.plot_grammar.authoring import (
    curve_marks,
    single_view_figure,
    view_legend,
)
from sciplot_core.plot_grammar.domain_values import numeric_axis
from sciplot_core.plot_grammar.scalar_grids import scalar_grid_edges
from sciplot_core.rendering_contract import contract_value, resolved_style_defaults
from sciplot_core.rendering_contract.registry import capabilities

from . import project, preferences
from .panel import (
    WIDTHS,
    data_layers,
    panel_size,
    render_data,
    set_references,
    set_size,
)
from sciplot_core.rendering_contract.quantities import catalog
from .contracts import rule_for, validate_labels, axis_policy
from .series import slots as sample_slots, drawing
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
        limits = grid_extent(grid, columns[0], role, profiles=policy["y"] == "category")
    scale_type = coord["scale"]
    if scale_type == "log" and any(v <= 0 for v in values if v is not None):
        raise ValueError(f"A log {role} axis requires strictly positive measurements and bounds.")
    domain, ticks = numeric_axis(values, dimension=role, transform=scale_type)
    zero = policy.get("zero_" + role, False)
    bounds = {
        "minimum": {"mode": "auto_zero_if_nonnegative" if zero else "auto"},
        "maximum": {"mode": "auto"},
    }
    if limits:
        domain = list(limits)
        bounds = {
            key: {"mode": "fixed", "value": val} for key, val in zip(bounds, limits, strict=True)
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
    if coord["quantity"] == "category":
        axis["style"]["minor_ticks_visible"] = False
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


def grid_extent(grid, cols, role, *, profiles):
    if role != "x" or not profiles:
        return scalar_grid_edges(grid[role + "_values"])
    rows = {y: [] for y in grid["y_values"]}
    for x, y in zip(cols["x"]["values"], cols["y"]["values"], strict=True):
        rows[y].append(x)
    if any(len(xs) < 2 for xs in rows.values()):
        raise ValueError("Each sample profile requires at least two positions.")
    edges = [scalar_grid_edges(sorted(xs)) for xs in rows.values()]
    return min(a for a, _ in edges), max(b for _, b in edges)


def grid_values(cols, *, profiles=False):
    xs, ys = (cols[r]["values"] for r in ("x", "y"))
    gx, gy = sorted(set(xs)), sorted(set(ys))
    if (
        min(len(gx), len(gy)) < 2
        or (not profiles and len(gx) * len(gy) != len(xs))
        or len(set(zip(xs, ys, strict=True))) != len(xs)
    ):
        raise ValueError("Provide exactly one value per grid coordinate, at least 2 by 2.")
    return {"x_values": gx, "y_values": gy}


def marks(identifier, options, kind, columns, grid, *, contract, slots=None, position=1):
    if grid:
        from sciplot_core.policy.visual_identity import field_palette, published_palette

        palette = {}
        caps = capabilities(contract)
        if "field_palette" in options:
            palette["field_palette"] = field_palette(options["field_palette"])
        elif caps.ink_aware:
            digest = contract_value("field.default_colors_sha256", contract)
            colors = published_palette(caps.field_palette, digest)
            palette["field_palette"] = dict(id=caps.field_palette, colors=colors, sha256=digest)
        zs = columns["z"]["values"]
        return [
            {
                "id": "mark:scalar",
                "type": "scalar_grid",
                "style": {},
                "grid": grid,
                **palette,
                "automatic_color_range": "color_range" not in options,
                "color_range": options.get("color_range", [min(zs), max(zs)]),
            }
        ]
    if kind == "box":
        from sciplot_core.rendering_contract.projection import specimen_style

        items = [
            {
                "id": identifier + ":points",
                "type": "point",
                "style": specimen_style(contract),
            }
        ]
        style = dict(catalog()["box_style"])
        if "cap_fraction" in resolved_style_defaults("boxplot", binding=contract):
            del style["line_width_pt"]
        for i, label in enumerate(options["boxes"], position):
            items.append(
                {
                    "id": identifier + f":box:{i}",
                    "type": "boxplot",
                    "style": style.copy(),
                    "position": i,
                    "width_data": 0.42,
                    "summary": options["boxes"][label],
                }
            )
        return items
    if kind == "bar":
        bar = catalog()["bar_style"]
        slots = slots or len(columns["x"]["values"])
        fraction = options.get("bar_panel_fraction", bar["panel_fraction"])
        items = [
            {
                "id": identifier + ":bar",
                "type": "bar",
                "style": {"border_width_pt": contract_value("bar.border_width_pt", contract)},
                "baseline": 0.0,
                **({"panel_fraction": fraction} if capabilities(contract).ink_aware else {}),
                "width_data": min(
                    bar["max_slot_fraction"],
                    slots * fraction,
                ),
            }
        ]
    else:
        display = dict(options)
        if kind == "point":
            display.pop("line_only", None)
        if kind == "point_line" and "marker_every" not in options:
            display["marker_density"] = "physical"
        items = curve_marks(identifier, display, raw=kind == "line")
        if "marker_size_pt" in options and len(items) > 1:
            items[1]["style"]["marker_size_pt"] = options["marker_size_pt"]
        if kind == "point":
            # Unlike paired marks, point-only measurements cannot be thinned.
            # Use a smaller footprint on dense traces and retain every observation.
            items = items[1:]
            if "marker_size_pt" not in options:
                from sciplot_core.rendering_contract.projection import scatter_style

                items[0]["style"].update(scatter_style(len(columns["x"]["values"]), contract))
    if "y_low" in columns:
        interval = options.get("interval_style", "auto")
        if kind in ("line", "point_line") and (
            interval == "band" or interval == "auto" and len(columns["y"]["values"]) >= 20
        ):
            items.insert(
                0,
                dict(id=identifier + ":band", type="band", style={"border_width_pt": 0.0}),
            )
            return items
        style = {"line_color": catalog()["bar_style"]["error_color"]} if kind == "bar" else {}
        error = {"id": identifier + ":error", "type": "errorbar", "style": style}
        if kind == "bar" and capabilities(contract).ink_aware:
            error["auto_contrast"] = True
            style["line_color"] = contract_value("bar.error_color", contract)
        items.append(error)
    return items


def fit(fig, *, auto_columns=False):
    """Width selection already compiles and validates the complete resolved figure."""
    from sciplot_core.plot_grammar.compiler import fit_figure_width

    validate_labels(fig)
    spec = fig["spec"]
    contract = spec["rendering_contract"]
    presets = contract_value("canvas.size_presets", contract)
    height = float(fig.get("height_mm", 55.0))
    fixed = fig.get("fixed_width_mm")
    spec["layout"]["height_mm"] = height
    for i, layer in enumerate(data_layers(spec["views"][0])):
        marks_by_type = {mark["type"]: mark["style"] for mark in layer["marks"]}
        if "band" in marks_by_type and "line" in marks_by_type:
            # Keep automatic colour at layer scope. Explicit mark overrides win.
            color = marks_by_type["line"].get("line_color")
            if color is None:
                color = resolved_style_defaults("line", i, binding=contract)["line_color"]
            layer["style"]["band"] = {"fill_color": color}
    widths = sorted(
        {
            float(item["width_mm"])
            for item in presets.values()
            if float(item["height_mm"]) == height
            and item["width_mm"] in WIDTHS
            and (
                item["width_mm"] == fixed
                if fixed is not None
                else item["width_mm"] >= fig["min_width"]
            )
        }
    )
    prepared, data = drawing(fig, fitting=True)
    fitted, attempts, warnings = fit_figure_width(prepared, data, widths, auto_columns=auto_columns)
    if fitted is None:
        raise ValueError(
            f"No declared size fits the axes and legend. Shorten labels or hide the legend. {attempts}"
        )
    fitted["views"][0]["layers"] = [
        item for item in fitted["views"][0]["layers"] if not item["id"].startswith("aux:")
    ]
    fig["spec"] = fitted
    return warnings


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
        "presentation_hash": project.digest(
            [
                figure["spec"],
                figure.get("reference_lines", []),
                figure.get("fixed_width_mm"),
                *([figure["composition"]] if "composition" in figure else []),
            ]
            if "composition" in figure or "reference_lines" in figure or "fixed_width_mm" in figure
            else figure["spec"]
        ),
    }


def summary(fig, *, full=False, physical_width=True):
    spec = fig["spec"]
    view = spec["views"][0]
    identity = token(fig)
    axes = [
        {**axis, "scale": scale} for axis, scale in zip(view["axes"], spec["scales"], strict=True)
    ]
    layers = []
    widths = {}
    if physical_width and any(
        m["type"] == "bar" for layer in view["layers"] for m in layer["marks"]
    ):
        ir = compile_plot(fig)
        frame = ir["layout"]["panels"][0]["plot_mm"]
        lo, hi = next(s["domain"] for s in ir["scales"] if s["dimension"] == "x")
        widths = {
            m["id"]: m["width_data"]
            for layer in ir["views"][0]["layers"]
            for m in layer["marks"]
            if m["type"] == "bar"
        }

    def bar_summary(mark):
        width = widths[mark["id"]]
        result = dict(mark, rendered_width_mm=width * frame[2] / (hi - lo))
        if width < mark["width_data"]:
            result["width_limit"] = "bar.max_width_mm"
        return result

    for layer in data_layers(view):
        cols = fig["datasets"][layer["dataset_id"]]["columns"]
        layers.append(
            {
                "target_id": layer["id"],
                "label": layer["label"],
                "marks": [
                    {
                        **mark,
                        "style": {**layer["style"].get("band", {}), **mark["style"]},
                    }
                    if mark["type"] == "band"
                    else bar_summary(mark)
                    if mark["id"] in widths
                    else mark
                    for mark in layer["marks"]
                ],
                "n": len(cols["x"]["values"]),
                "columns": {k: {"label": v["label"], "unit": v["unit"]} for k, v in cols.items()},
            }
        )
    return {
        **{k: fig[k] for k in ("recipe_origin", "style_origin") if k in fig},
        **({"composition": fig["composition"]} if "composition" in fig else {}),
        "name": fig["name"],
        "rule_id": fig["rule_id"],
        **identity,
        "revision_token": identity,
        "axes": axes,
        "series": layers,
        "guides": spec["guides"],
        "sources": fig["sources"],
        "script": fig["script"],
        "width_mm": spec["layout"]["width_mm"],
        "height_mm": spec["layout"].get("height_mm", 55.0),
        "panel_size": panel_size(fig),
        **({"reference_lines": fig["reference_lines"]} if "reference_lines" in fig else {}),
        **({"figure_spec": spec, "datasets": render_data(fig)} if full else {}),
    }


def compile_plot(fig):
    from sciplot_core.plot_grammar.compiler import compile_figure

    validate_labels(fig)
    tok = token(fig)
    ir = compile_figure(
        *drawing(fig),
        scientific_hash=tok["scientific_hash"],
        presentation_hash=tok["presentation_hash"],
    )
    if "composition" in fig:
        from sciplot_core.plot_grammar.ir import validate_ir_v2
        from sciplot_core.plot_grammar.composite import frames

        plan = dict(fig["composition"])
        if br := plan.get("axis_break"):
            policy = next(
                q["domain_rule"] for q in fig["spec"]["scales"] if q["dimension"] == br["axis"]
            )
            plan["auto_bounds"] = [
                end for end in ("minimum", "maximum") if policy[end]["mode"] == "auto"
            ]
        ir["composite"] = plan
        ir.pop("ir_hash")
        frames(ir)
        return validate_ir_v2(ir)
    return ir


def _drawing_request(req, name, rule, link):
    for key in ("stack", "legend", "line_only"):
        if key in req and type(req[key]) is not bool:
            raise ValueError(f"{key} must be a boolean.")
    if name == "performance_radar":
        if not link or req.get("panel_size", "120x55") not in ("60x55", "120x55"):
            raise ValueError("Use linked performance axes and a 60x55 or 120x55 panel.")
        req = {"panel_size": "120x55", **req}
    if rule.get("z") and not link:
        raise ValueError(
            "Use a named records table for sample profiles, with explicit sample IDs and colour quantity."
        )
    if (
        rule.get("x") == "category"
        and rule.get("marks") == "point"
        and req.get("marks", "point") != "point"
    ):
        raise ValueError("Use one plotted point for each sample in this comparison.")
    if "field_palette" in req and rule.get("marks") != "grid":
        raise ValueError("field_palette requires a scalar grid.")
    if "color_range" in req and rule.get("marks") != "grid":
        raise ValueError("Only scalar grids have a color range.")
    return req, _panel_width(req, rule)


def _panel_width(req, rule):
    if "name" in req and (not isinstance(req["name"], str) or not req["name"].strip()):
        raise ValueError("Supply a nonempty figure name.")
    minimum = req.get("min_width_mm", 0)
    if type(minimum) not in (float, int) or minimum < 0:
        raise ValueError("Provide a nonnegative minimum panel width in mm.")
    if req.get("interval_style", "auto") not in ("auto", "errorbar", "band"):
        raise ValueError("Use interval_style auto, errorbar or band.")
    if "panel_size" in req and "min_width_mm" in req:
        raise ValueError("Choose panel_size or min_width_mm.")
    floor = max(rule.get("min_width", 0), minimum)
    if floor > max(WIDTHS):
        raise ValueError("No declared size fits this minimum width.")
    return floor


def _mark_kind(req, rule, link, cats):
    kind = rule.get("marks", "line")
    if "boxes" in req:
        kind = "box"
    if link and cats:
        kind = link[0]["form"]
    elif kind == "box":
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
    return kind


def _preferences(doc, req, name, kind, coords, records):
    key = preferences.scope(name, coords["x"]["quantity"], [s["y_quantity"] for s in records], kind)
    req, origin = preferences.resolve(doc, req, key, coords)
    if "marker_every" in req and kind not in {"point", "point_line"}:
        raise ValueError("Marker spacing requires a point mark.")
    if "endotherm" in req:
        if name not in {"dsc_curve", "dsc_offset_curve"} or req["endotherm"] not in {
            "up",
            "down",
        }:
            raise ValueError("DSC endotherm must be up or down.")
        coords["y"]["label"] += "   Endo " + ("↑" if req["endotherm"] == "up" else "↓")
    return req, origin


def _figure_axes(req, name, coords, columns, rule, cats, grid, link):
    scales, axes = [], []
    for role, coord in coords.items():
        scale, axis = axis_pair(role, coord, columns, rule, cats, grid)
        field = role + "_padding"
        if field in req:
            axis_policy(scale, field, req[field])
        if role == "y" and link and "y_limits" in link[0]:
            lo, hi = link[0]["y_limits"]
            scale["domain_rule"] = dict(
                minimum=dict(mode="fixed", value=lo),
                maximum=dict(mode="fixed", value=hi),
                require_extent=True,
            )
        if role == "y" and "phase_range_deg" in req:
            axis_policy(scale, "phase_range_deg", req["phase_range_deg"])
        if name == "performance_radar":
            axis.update(visible=False, label_visible=False)
        scales.append(scale)
        axes.append(axis)
    return scales, axes


def _series_layers(req, records, columns, coords, cats, grid, kind, link, contract):
    layers = []
    if kind == "box" and not link:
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
                "marks": marks(
                    ident,
                    {**req, "boxes": record["boxes"]} if link and kind == "box" else req,
                    {
                        "baseline": "line",
                        "fit": "line",
                        "masked": "point",
                        "flagged": "point",
                    }.get(record.get("series_role"), kind),
                    cols,
                    grid,
                    contract=contract,
                    slots=len(cats),
                    position=i + 1,
                ),
                "role": "fit" if record.get("series_role") == "fit" else "measurement",
                "label": label,
                "legend": {"visible": not bool(grid), "label": "" if grid else label},
            }
        )
        role = record.get("series_role")
        if role in ("masked", "flagged", "baseline", "fit"):
            mark = layers[-1]["marks"][0]
            if role in ("masked", "flagged"):
                layers[-1]["legend"]["visible"] = False
                mark["style"].update(marker_color="#949494", marker_thin_factor=1)
            else:
                mark["style"]["line_style"] = "dashed"
                if role == "baseline":
                    mark["style"].update(line_color="#888888", line_style="dotted")
    return layers


def _linked_mark_geometry(layer, obj, kind, cats, contract):
    if "model_span" in obj:
        layer["model_span"] = obj["model_span"]
    if obj.get("stacked") and capabilities(contract).physical_layout:
        layer["stack_inner"] = obj["part"] < obj["parts"] - 1
    if kind == "bar" and "parts" in obj and not obj["stacked"]:
        mark = layer["marks"][0]
        mark["width_data"] = min(
            mark["width_data"],
            len(cats) * catalog()["bar_style"]["panel_fraction"],
            0.71 / obj["parts"],
        )


def _linked_guides(req, layers, link, guides, kind, cats, contract):
    if "corner_label" in link[0]:
        layers[0]["corner_label"] = link[0]["corner_label"]
        if guides and guides[0]["columns"] > 1:
            guides[0]["style"]["key_length_mm"] = contract_value(
                "legend.compact_key_length_mm", contract
            )
    composite = (
        "parts" in link[0] or link[0].get("connect") or link[0].get("legend_mode") == "layered"
    )
    for layer, obj in zip(layers, link, strict=True):
        _linked_mark_geometry(layer, obj, kind, cats, contract)
        if composite and guides and guides[0]["visible"]:
            key = obj.get("component", obj["condition"])
            if key is not None:
                layer["condition_key"] = obj.get("condition_labels", {}).get(key, key)
            if obj.get("connect"):
                layer["connected"] = True
        if (
            obj.get("show_values")
            and obj.get("connect")
            and "marker_size_pt" not in req
            and not capabilities(contract).physical_layout
        ):
            point = layer["marks"][0]["style"]
            stroke = contract_value("specimen.stroke_pt", contract)
            point.update(
                marker_size_pt=(contract_value("mean.diameter_pt", contract) - stroke) / 2,
                marker_line_width_pt=stroke,
            )
        if obj.get("mean_marker") is False:
            layer["marks"][0]["style"]["marker_opacity"] = 0
    for option in ("condition_title", "facet"):
        if option in link[0]:
            layers[0][option] = link[0][option]


def _figure_guides(req, rule, layers, link, grid, kind, cats, contract):
    stacked = req.get("stack", rule.get("stack", False) and len(layers) > 1)
    if stacked and (kind != "line" or len(layers) < 2):
        raise ValueError("A stack needs multiple lines.")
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
    if link:
        _linked_guides(req, layers, link, guides, kind, cats, contract)
    return guides, stacked


def _match_fits(spec, layers, records):
    measured = {
        r["sample_id"]: i
        for i, r in enumerate(records)
        if "sample_id" in r and r.get("series_role") != "fit"
    }
    for layer, src in zip(layers, records, strict=True):
        if src.get("series_role") == "fit" and src.get("sample_id") in measured:
            style = resolved_style_defaults(
                "line",
                measured[src["sample_id"]],
                binding=spec["rendering_contract"],
            )
            layer["marks"][0]["style"]["line_color"] = style["line_color"]


def build(req, doc, cache, *, link=None):
    from .themes import active

    contract = active(doc, cache)
    name, rule = rule_for(req.get("rule_id"))
    if name == "composite_plot":
        from .composite import build_composite

        return build_composite(req, doc, cache, contract, rule)
    req, floor = _drawing_request(req, name, rule, link)
    data, records, coords, cats = measurements(req, name, rule, cache)
    kind = _mark_kind(req, rule, link, cats)
    req, origin = _preferences(doc, req, name, kind, coords, records)
    columns = [dataset["columns"] for dataset in data.values()]
    if link and cats:
        cats = sample_slots(records, link, columns, cats, kind)
    if cats:
        rule = dict(rule, zero_y=kind == "bar")
    grid = (
        grid_values(columns[0], profiles=rule["y"] == "category" or bool(link))
        if kind == "grid"
        else {}
    )
    if grid and link:
        rule = dict(rule, y="category")
    scales, axes = _figure_axes(req, name, coords, columns, rule, cats, grid, link)
    layers = _series_layers(req, records, columns, coords, cats, grid, kind, link, contract)
    guides, stacked = _figure_guides(req, rule, layers, link, grid, kind, cats, contract)
    spec = single_view_figure(
        scales=scales, axes=axes, layers=layers, guides=guides, binding=contract
    )
    if kind == "point" and "line_width_pt" in req:
        if name != "performance_radar" and not (link and link[0].get("connect")):
            raise ValueError("A line width requires a connected trend or a radar outline.")
        spec["theme"]["figure"]["line"] = {"line_width_pt": req["line_width_pt"]}
    spec["publication_spacing"] = True
    spec["axis_layout_policy"] = "decorated_secondary_sides_v1"
    if link is None:
        _match_fits(spec, layers, records)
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
        "script": archive_script(doc, req.get("script"), cache),
        "min_width": next(w for w in WIDTHS if w >= floor),
        "height_mm": 55.0,
    }
    return _finish_figure(fig, req, doc, link, origin)


def _finish_figure(fig, req, doc, link, origin):
    if "reference_lines" in req:
        set_references(fig, req["reference_lines"])
    if origin:
        fig["style_origin"] = origin
    if link is not None:
        from .paper_style import style_panel

        style_panel(fig, doc["paper"]["samples"], link)
    if "panel_size" in req:
        set_size(fig, req["panel_size"])
    try:
        fit(fig, auto_columns="legend_columns" not in req)
    except ValueError as exc:
        if (
            getattr(exc, "reason_code", "") == "figure_extent_outside_range"
            and "phase_range_deg" in req
        ):
            saved = any(p["field"] == "phase_range_deg" for p in origin)
            exc.axis_policy = dict(
                field="phase_range_deg",
                value=req["phase_range_deg"],
                origin="preference" if saved else "explicit",
            )
        raise
    return fig


def change_kinds(old, new):
    """Classify a revision without hiding simultaneous data and style changes."""
    if old is None:
        return ["added"]
    if old["plot_id"] != new["plot_id"]:
        raise ValueError("A different figure was substituted.")
    if old == new:
        return []
    return [
        kind
        for key, kind in (
            ("scientific_hash", "source"),
            ("presentation_hash", "presentation"),
        )
        if old[key] != new[key]
    ] or ["revision"]
