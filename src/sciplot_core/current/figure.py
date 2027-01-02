"""Materialise declared quantities and the house style into a self-contained figure."""

from __future__ import annotations
from sciplot_core.rendering_contract.registry import unified
from sciplot_core.rendering_contract import domains
from sciplot_core.plot_grammar.views import layers as all_layers, sole_view

from uuid import uuid4

from sciplot_core.plot_grammar.authoring import (
    curve_marks,
    single_view_figure,
    view_legend,
)
from sciplot_core.plot_grammar.domain_values import numeric_axis
from sciplot_core.plot_grammar.scalar_grids import grid_values, scalar_grid_edges
from sciplot_core.rendering_contract import contract_value, resolved_style_defaults

from . import project, authoring, display_gaps
from .panel import (
    candidate_widths,
    panel_size,
    references,
    set_references,
    set_presentation,
)
from sciplot_core.rendering_contract.quantities import catalog
from .contracts import rule_for, validate_labels, axis_policy
from .series import slots as sample_slots, drawing
from .prepare import STROKE_FIELDS, archive_script, measurements


def axis_pair(role, coord, columns, policy, categories, grid):
    values = [
        v
        for series in columns
        for key, col in series.items()
        if key == role or key.startswith(role + "_") and key != role + "_err"
        for v in col["values"]
        if v is not None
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
    zero = scale_type == "linear" and policy.get("zero_" + role, False)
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


def marks(identifier, options, kind, columns, grid, *, contract, slots=None, position=1):
    if kind == "stick":
        return [dict(id=identifier + ":stick", type="stick", style={}, base=0.0)]
    if grid:
        from sciplot_core.policy.visual_identity import field_palette, published_palette

        palette = {}
        if "field_palette" in options:
            palette["field_palette"] = field_palette(options["field_palette"])
        else:
            digest = contract_value("field.default_colors_sha256", contract)
            colors = published_palette("viridis", digest)
            palette["field_palette"] = dict(id="viridis", colors=colors, sha256=digest)
        zs = [v for v in columns["z"]["values"] if v is not None]
        if not zs:
            raise ValueError("A scalar field requires observed values.")
        if "colorbar_visible" in options and type(options["colorbar_visible"]) is not bool:
            raise ValueError("Use a boolean colorbar_visible.")
        return [
            {
                "id": "mark:scalar",
                "type": "scalar_grid",
                **({"z_label": options["z_label"]} if "z_label" in options else {}),
                **(
                    {"colorbar_visible": options["colorbar_visible"]}
                    if "colorbar_visible" in options
                    else {}
                ),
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
        if unified(contract):
            # The same palette slot must supply the specimen and the box even after recoloring.
            style = {"fill_opacity": 1.0}
        else:
            style.update(border_width_pt=0.7, line_width_pt=0.55)
        if "cap_fraction" in resolved_style_defaults("boxplot", binding=contract):
            style.pop("line_width_pt", None)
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
        default_width = (
            bar["max_slot_fraction"] / slots if "stack_bars" in options else bar["panel_fraction"]
        )
        fraction = options.get("bar_panel_fraction", default_width)
        items = [
            {
                "id": identifier + ":bar",
                "type": "bar",
                "style": {"border_width_pt": contract_value("bar.border_width_pt", contract)},
                "baseline": 0.0,
                "panel_fraction": fraction,
                **(
                    {"width_policy": "adaptive_v2"}
                    if unified(contract)
                    and not {"bar_panel_fraction", "stack_bars"} & options.keys()
                    else {}
                ),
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
        if kind == "point_line" and "marker_every" not in options and not slots:
            display["marker_density"] = "physical"
        items = curve_marks(identifier, display, raw=kind == "line")
        if options.keys() & {"area_fill", "interpolation"}:
            from sciplot_core.plot_grammar.line_display import configure

            if kind == "point":
                raise ValueError("area_fill and interpolation require a line.")
            configure(items[0], options, contract)
        if kind == "point":
            # Unlike paired marks, point-only measurements cannot be thinned.
            items = items[1:]
    if "y_low" in columns or "x_low" in columns:
        interval = options.get("interval_style", "auto")
        if "x_low" in columns and interval == "band":
            raise ValueError("Use errorbar for X uncertainty.")
        if (
            "x_low" not in columns
            and kind in ("line", "point_line")
            and (interval == "band" or interval == "auto" and len(columns["y"]["values"]) >= 20)
        ):
            items.insert(
                0,
                dict(id=identifier + ":band", type="band", style={"border_width_pt": 0.0}),
            )
            return items
        style = {"line_color": catalog()["bar_style"]["error_color"]} if kind == "bar" else {}
        error = {"id": identifier + ":error", "type": "errorbar", "style": style}
        if kind == "bar":
            error["auto_contrast"] = True
            style["line_color"] = contract_value("bar.error_color", contract)
        if "x_low" in columns:
            if "color" in columns:
                style["line_color"] = contract_value("bar.error_color", contract)
            if not any(m["type"] == "point" for m in items):
                items.append(dict(id=identifier + ":center", type="point", style={}))
            items.insert(0, error)
        else:
            items.append(error)
    return items


def fit(fig, *, auto_columns=False):
    """Width selection already compiles and validates the complete resolved figure."""
    from sciplot_core.plot_grammar.compiler import fit_figure_width

    validate_labels(fig)
    spec = fig["spec"]
    contract = spec["rendering_contract"]
    height = float(fig.get("height_mm", 55.0))
    for view in spec["views"]:
        if "continuous" in view or "bubble" in view:
            from .continuous import refresh as refresh_scales

            refresh_scales(view, fig["datasets"])
    fixed = fig.get("fixed_width_mm")
    spec["layout"]["height_mm"] = height
    for i, layer in enumerate(all_layers(spec)):
        marks_by_type = {mark["type"]: mark["style"] for mark in layer["marks"]}
        if "band" in marks_by_type and "line" in marks_by_type:
            # Keep automatic colour at layer scope. Explicit mark overrides win.
            color = marks_by_type["line"].get("line_color")
            if color is None:
                color = resolved_style_defaults("line", i, binding=contract)["line_color"]
            layer["style"]["band"] = {"fill_color": color}
    widths = candidate_widths(contract, fig["min_width"], fixed, spec.get("journal"))
    from .series import resolve_error_floors

    resolve_error_floors(fig)
    prepared, data = drawing(fig, fitting=True)
    from sciplot_core.plot_document.errors import DocumentError

    try:
        fitted, attempts, warnings = fit_figure_width(
            prepared, data, widths, auto_columns=auto_columns
        )
    except DocumentError as exc:
        if fixed and exc.reason_code == "figure_layout_legend_no_space":
            exc.width_trial = (fig, auto_columns)
        raise
    if fitted is None:
        raise ValueError(
            f"No declared size fits the axes and legend. Review the available space. {attempts}"
        )
    for view in fitted["views"]:
        display_gaps.restore(view, spec)
        view["layers"] = [
            item
            for item in view["layers"]
            if not item["id"].startswith(("aux:", "layer:reference:"))
        ]
    fig["spec"] = fitted
    if "bindings" in fig:
        from .declaration import refresh

        refresh(fig)
    return warnings


def token(figure):
    # Sample and specimen identity are already sealed in the scientific source.
    spec = figure["spec"]
    # The manifest seals the trace name and source. A resolved plot UUID is local
    # to this project and must not change an independent rebuild's SVG digest.
    evidence = {
        key: {k: v for k, v in item.items() if k != "traces"}
        for key, item in figure.get("derivations", {}).items()
    }
    visible = dict(
        spec,
        views=[
            dict(
                v,
                layers=[
                    {
                        k: value
                        for k, value in layer.items()
                        if k not in ("sample_id", "specimen_id")
                    }
                    for layer in v["layers"]
                ],
            )
            for v in spec["views"]
        ],
    )
    return {
        "plot_id": figure["plot_id"],
        "revision": figure["revision"],
        "authority": "managed",
        "scientific_hash": project.digest(
            [
                figure["rule_id"],
                figure["datasets"],
                # review_with holds the immutable ID. The panel name is a display alias.
                [
                    dict(s, link={k: v for k, v in s["link"].items() if k != "review_panel"})
                    if "link" in s
                    else s
                    for s in figure["sources"]
                ],
                figure["statistics"],
                *([evidence] if evidence else []),
                figure["bindings"],
                figure["script"],
                [[s["dimension"], s["quantity"], s["unit"]] for s in figure["spec"]["scales"]],
            ]
        ),
        "presentation_hash": project.digest(
            [visible, figure["sample_contract"], figure.get("fixed_width_mm")]
        ),
    }


def summary(fig, *, full=False):
    spec = fig["spec"]
    scales = {s["id"]: s for s in spec["scales"]}
    identity = token(fig)
    axes = [
        {**axis, "scale": scales[axis["scale_id"]]} for v in spec["views"] for axis in v["axes"]
    ]
    layers = []
    widths = {}
    if any(m["type"] == "bar" for layer in all_layers(spec) for m in layer["marks"]):
        ir = compile_plot(fig)
        frames = {p["view_id"]: p["plot_mm"] for p in ir["layout"]["panels"]}
        domains = {s["id"]: s["domain"] for s in ir["scales"]}
        for v in ir["views"]:
            for layer in v["layers"]:
                for m in layer["marks"]:
                    if m["type"] == "bar":
                        horizontal = m.get("horizontal")
                        lo, hi = domains[layer["y_scale" if horizontal else "x_scale"]]
                        widths[m["id"]] = (
                            m["width_data"],
                            frames[v["id"]][3 if horizontal else 2] / (hi - lo),
                        )

    def bar_summary(mark):
        width, factor = widths[mark["id"]]
        result = dict(mark, rendered_width_mm=width * factor)
        if mark.get("width_policy") == "adaptive_v2":
            result.update(width_data=width, width_limit="adaptive_v2")
        elif width < mark["width_data"]:
            result["width_limit"] = mark.get("width_policy", "bar.max_width_mm")
        return result

    for layer in all_layers(spec):
        cols = fig["datasets"][layer["dataset_id"]]["columns"]
        layers.append(
            {
                "target_id": layer["id"],
                "binding_id": layer["binding_id"],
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
        **({"reference_lines": refs} if (refs := references(fig)) else {}),
        **(
            {
                k: fig[k]
                for k in ("declaration", "bindings", "sample_contract", "statistics")
                if k in fig
            }
            if full
            else {}
        ),
        **({"figure_spec": spec, "datasets": fig["datasets"]} if full else {}),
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
    return ir


def _drawing_request(req, name, rule, link):
    for key in ("stack", "legend", "line_only"):
        if key in req and type(req[key]) is not bool:
            raise ValueError(f"{key} must be a boolean.")
    if name == "performance_radar":
        if not link:
            raise ValueError("Use linked performance axes.")
        req = {"panel_size": "120x55", **req}
    if rule.get("z") and rule["y"] == "category" and not link:
        raise ValueError(
            "Use a named records table for sample profiles. Declare paper_config.tables with "
            "layout=records. Use one figure with table, samples, x=position, y=Sample, "
            'z=measurement and optional facet="horizontal" for a shared color range. '
            f'Query rules_catalog with rule_id="{name}" for an example.'
        )
    if "z_label" in req and rule.get("marks") != "grid":
        raise ValueError("Only scalar grids have a z_label.")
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
    elif kind == "bar" and req.get("marks") == "bar":
        return kind
    elif "marks" in req:
        if req["marks"] not in {"line", "point_line", "point", "stick"} or kind == "grid":
            raise ValueError(
                "Unsupported marks for this rule. Use line, point_line, point or stick on XY/categorical series."
            )
        kind = req["marks"]
    if req.get("line_only"):
        if kind not in {"line", "point_line"}:
            raise ValueError("This plot is not a line.")
        kind = "line"
    return kind


def _drawing_options(req, name, kind, coords):
    if "marker_every" in req and kind not in {"point", "point_line"}:
        raise ValueError("Marker spacing requires a point mark.")
    if "endotherm" in req:
        if name not in {"dsc_curve", "dsc_offset_curve"} or req["endotherm"] not in {
            "up",
            "down",
        }:
            raise ValueError("DSC endotherm must be up or down.")
        coords["y"]["label"] += "   Endo " + ("↑" if req["endotherm"] == "up" else "↓")
    return req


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
        if name == "xps_spectrum" and role == "y":
            axis.update(ticks_visible=False, tick_labels_visible=False)
        if name == "performance_radar":
            axis.update(visible=False, label_visible=False)
        scales.append(scale)
        axes.append(axis)
    return scales, axes


def _series_layers(req, records, columns, coords, cats, grid, kind, link, contract, kinds):
    layers = []
    if kind == "box" and not link:
        req = {**req, "boxes": {label: req["boxes"][label] for label in cats}}
    # Only thin points already supplied by the domain. Keep explicit marks and strides.
    sparse = (
        kind == "point_line"
        and unified(contract)
        and not {"marks", "marker_every"} & req.keys()
        and sum("series_role" not in r for r in records) >= 3
    )
    for i, record in enumerate(records):
        choice = kinds.get(record["binding_id"], kind)
        ident = f"layer:response:{i}"
        cols = columns[i]
        label = cols["z"]["label"] if grid else record["sample"]
        layers.append(
            {
                "id": ident,
                "dataset_id": record["dataset_id"],
                "binding_id": record["binding_id"],
                "mappings": {
                    col: col for col in cols if col not in {"text", "reference", "x_err", "y_err"}
                },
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
                        # A generic reference carries provenance, not a spectrum-card geometry.
                        "reference": choice if req.get("rule_id") == "ordinary_xy" else "stick",
                        "baseline": "line",
                        "fit": "line",
                        "fit_component": "line",
                        "literature": "point",
                        "masked": "point",
                        "flagged": "point",
                    }.get(record.get("series_role"), choice),
                    cols,
                    grid,
                    contract=contract,
                    slots=len(cats),
                    position=i + 1,
                ),
                "role": "fit"
                if record.get("series_role") in ("fit", "fit_component")
                else "measurement",
                "label": label,
                "legend": {"visible": not bool(grid), "label": "" if grid else label},
            }
        )
        role = record.get("series_role")
        if sparse and role is None and record["binding_id"] not in kinds:
            for mark in layers[-1]["marks"]:
                if mark["type"] == "point":
                    mark["sparse"] = True
        if role in ("masked", "flagged", "baseline", "fit", "fit_component"):
            mark = layers[-1]["marks"][0]
            if role in ("masked", "flagged"):
                layers[-1]["legend"]["visible"] = False
                mark["style"].update(marker_color="#949494", marker_thin_factor=1)
            else:
                mark["style"]["line_style"] = "dashed"
                if role == "baseline":
                    mark["style"].update(line_color="#888888", line_style="dotted")
        options = req["series"][i] if "series" in req else req
        if fields := STROKE_FIELDS & options.keys():
            from sciplot_core.style_values import normalize_line_style

            if len(fields) != 1:
                raise ValueError("Supply line_style or linestyle once.")
            line = next((m for m in layers[-1]["marks"] if m["type"] == "line"), None)
            if line is None:
                raise ValueError("Use line_style only on a line series.")
            line["style"]["line_style"] = normalize_line_style(options[fields.pop()])
    return layers


def _linked_mark_geometry(layer, obj, kind, cats, contract):
    if "model_span" in obj:
        layer["model_span"] = obj["model_span"]
    if obj.get("stacked"):
        layer["stack_inner"] = obj["part"] < obj["parts"] - 1
        layer["marks"][0].pop("width_policy", None)
    if kind == "bar" and "parts" in obj and not obj["stacked"]:
        mark = layer["marks"][0]
        if mark.get("width_policy") == "adaptive_v2":
            from .categories import cluster_width

            layer["slot_width"] = cluster_width(obj["parts"])
            return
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
        if obj.get("mean_marker") is False:
            layer["marks"][0]["style"]["marker_opacity"] = 0
    for option in ("condition_title", "facet"):
        if option in link[0]:
            layers[0][option] = link[0][option]


def _figure_guides(req, rule, layers, link, grid, kind, cats, contract):
    stacked = req.get(
        "stack",
        rule.get("stack", False)
        and len(layers) > 1
        and all(layer["marks"][0]["type"] == "line" for layer in layers),
    )
    if stacked and (
        kind != "line"
        or len(layers) < 2
        or any(not any(m["type"] == "line" for m in layer["marks"]) for layer in layers)
    ):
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
        if "sample_id" in r and r.get("series_role", "data") == "data"
    }
    inputs = {record["binding_id"]: record for record in records}
    for layer in layers:
        src = inputs[layer["binding_id"]]
        if src.get("series_role") in ("fit", "fit_component") and src.get("sample_id") in measured:
            style = resolved_style_defaults(
                "line",
                measured[src["sample_id"]],
                binding=spec["rendering_contract"],
            )
            layer["marks"][0]["style"]["line_color"] = style["line_color"]


@domains.scoped("doc", local=True)
def build(req, doc, cache, *, link=None, before_fit=None, pens=None):
    from .declaration import normalize_panel
    from .themes import active
    from .view_graph import assemble_views

    from . import strokes

    if pens is None:
        req, pens = strokes.separate(req)
    fig = assemble_views(
        normalize_panel(req, dict(links=link, contract=active(doc, cache)), cache=cache),
        doc,
        cache,
        before_fit=before_fit,
        pens=pens,
    )
    domains.freeze(doc, fig)
    return fig


def rule_component(req, doc, cache, contract, link=None, *, options=None, layer_marks=None):
    """Produce a view's rule-bound sources, scales and marks. Never fit a panel here."""
    name, rule = rule_for(req.get("rule_id"))
    if "stack_bars" in req:
        from sciplot_core.plot_grammar.stacked_bars import options as stack_options

        settings = stack_options(req["stack_bars"], rule)
        req = dict(req)
        if settings:
            if req.get("marks", "bar") != "bar" or req.get("stack") or "boxes" in req:
                raise ValueError("Use only categorical bars in stack_bars.")
            req["stack_bars"] = settings
            if rule["marks"] == "bar":
                req.pop("marks", None)
            else:
                req["marks"] = "bar"
        else:
            req.pop("stack_bars")
    req, floor = _drawing_request(req, name, rule, link)
    data, records, coords, cats = measurements(req, name, rule, cache, layer_marks=layer_marks)
    if "marks" not in req and any("x_low" in ds["columns"] for ds in data.values()):
        req = dict(req, marks="point")
    kind = _mark_kind(req, rule, link, cats)
    kinds = {}
    if layer_marks:
        if cats or kind not in ("line", "point_line", "point", "stick"):
            raise ValueError("Per-layer line, point and stick marks require an XY rule.")
        for key, choice in layer_marks.items():
            kinds[key] = _mark_kind(dict(req, marks=choice), rule, link, cats)
    has_points = any(mark in ("point", "point_line") for mark in kinds.values())
    _drawing_options(req, name, "point" if has_points else kind, coords)
    columns = [dataset["columns"] for dataset in data.values()]
    if "exotherm" in req or name in {"dsc_curve", "dsc_offset_curve"}:
        from .thermal import set_exotherm

        set_exotherm(req, name, coords, columns)
    if link and cats:
        cats = sample_slots(records, link, columns, cats, kind, contract)
    if cats:
        rule = dict(rule, zero_y=kind == "bar")
    grid = (
        grid_values(columns[0], sparse=not link, profiles=rule["y"] == "category" or bool(link))
        if kind == "grid"
        else {}
    )
    if grid and link:
        rule = dict(rule, y="category")
    if options is not None:
        authoring.display(name, coords, columns, options)
    axis_columns = columns
    if not cats and not grid and kind in ("line", "point_line", "point"):
        logs = {d for d in "xy" if coords[d]["scale"] == "log"}
        if logs:
            axis_columns = [display_gaps.positive(c, logs) for c in columns]
    scales, axes = _figure_axes(req, name, coords, axis_columns, rule, cats, grid, link)
    layers = _series_layers(req, records, columns, coords, cats, grid, kind, link, contract, kinds)
    guides, stacked = _figure_guides(req, rule, layers, link, grid, kind, cats, contract)
    spec = single_view_figure(
        scales=scales, axes=axes, layers=layers, guides=guides, binding=contract
    )
    if "stack_bars" in req:
        if not cats or kind != "bar" or link and not all(item.get("stacked") for item in link):
            raise ValueError(
                "Use categorical bars with named Component records or same-category series."
            )
        sole_view(spec)["stack_bars"] = req["stack_bars"]
        for i, layer in enumerate(layers):
            layer["stack_component"] = link[i]["component"] if link else records[i]["sample"]
            layer.pop("stack_inner", None)
            if link:
                layer.pop("condition_key", None)
                layer["legend"].update(visible=link[i]["slot"] == 1, label=layer["stack_component"])
    spec["publication_spacing"] = True
    spec["axis_layout_policy"] = "decorated_secondary_sides_v1"
    if link is None:
        _match_fits(spec, layers, records)
    if stacked:
        sole_view(spec)["display_stack"] = "spectral_stack_v1"
    fig = {
        "plot_id": "plot:" + uuid4().hex[:24],
        "revision": 0,
        "rule_id": name,
        "name": req.get("name") or name,
        "spec": spec,
        "sources": records,
        "datasets": data,
        "script": archive_script(doc, req.get("script"), cache),
        "min_width": floor,
        "height_mm": 55.0,
    }
    set_presentation(sole_view(spec), req)
    if "field_palette" in req and not grid:
        from sciplot_core.policy.visual_identity import field_palette

        sole_view(spec)["field_palette"] = field_palette(req["field_palette"])
    if "reference_lines" in req:
        set_references(fig, req["reference_lines"])
    if link is not None:
        from .paper_style import style_panel

        style_panel(fig, doc["paper"]["samples"], link, conditions=doc["paper"].get("conditions"))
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
