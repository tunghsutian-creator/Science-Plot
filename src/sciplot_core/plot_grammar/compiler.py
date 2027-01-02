"""Resolve generic scientific grammar, styles and physical layout without a backend."""

from copy import deepcopy
import math
from typing import Any

from sciplot_core.plot_document.errors import fail
from sciplot_core.style_values import luminance
from sciplot_core.rendering_contract import contract_value
from sciplot_core.rendering_contract.registry import render_value, unified
from sciplot_core.plot_layout import (
    resolve_axis_text,
    resolve_guides,
    solve_layout,
    structural_publication_qa,
)

from sciplot_core.plot_layout.decorations import PHYSICAL_PROJECTIONS, VISIBLE_POLICIES
from .house_legends import legend_marks, resolve_house_legends
from .house import StyleResolver, axis_flow, resolved_layout_input, series_layers
from .validation import validate_bound_data, validate_figure_spec
from .display import resolve_display_curves, stack_labels
from .current_view import _apply_domains, _geometries, _resolve_domains, _viewport_warnings
from .mark_geometry import Geometry
from .peak_annotations import peak_positions, peak_text_alignment
from .scalar_grids import COLORBAR_RIGHT_MARGIN_MM, resolve_scalar_grids


def _curve_depth(layers):
    """Only redistribute implicit measurement slots. Legend and data order stay intact."""
    peers = []
    for i, layer in enumerate(layers):
        if layer.get("role") != "measurement" or layer["z_order"] != i:
            continue
        line = next((m["style"] for m in layer["marks"] if m["type"] == "line"), None)
        if line and line.get("line_style", "solid") == "solid":
            rgb = bytes.fromhex(line["line_color"][1:])
            light = luminance(rgb[:3])
            peers.append((-light, i))
    for (_, z), (_, index) in zip(peers, sorted(peers), strict=True):
        layers[index]["z_order"] = z


def _fraction(value: float, scale: dict[str, Any]) -> float:
    low, high = scale["domain"]
    if scale["transform"] == "log":
        if value <= 0:
            fail(
                "figure_annotation_domain",
                "A logarithmic data annotation requires positive coordinates.",
                "/annotations",
                "log_domain",
            )
        fraction = (math.log(value) - math.log(low)) / (math.log(high) - math.log(low))
    else:
        fraction = (value - low) / (high - low)
    return 1 - fraction if scale["direction"] == "descending" else fraction


def _annotations(
    spec: dict[str, Any],
    layout: dict[str, Any],
    scopes: list[dict[str, Any]],
    resolver: StyleResolver,
    datasets: dict[str, Any],
) -> list[dict[str, Any]]:
    scales = {scale["id"]: scale for scale in spec["scales"]}
    views = {view["id"]: view for view in spec["views"]}
    panels = {panel["view_id"]: panel for panel in layout["panels"]}
    annotations: list[dict[str, Any]] = deepcopy(spec["annotations"])
    for annotation in annotations:
        local_scopes = scopes + (
            [views[annotation["view_id"]]["style"]] if "view_id" in annotation else []
        )
        annotation["style"] = resolver.resolve(
            annotation["id"], "annotation", local_scopes, annotation["style"]
        )
        x, y = annotation["x"], annotation["y"]
        if "observed_peak" in annotation:
            annotation["anchor_mm"], position = peak_positions(
                annotation, spec["views"], scales, layout, datasets
            )
            alignment = peak_text_alignment(annotation["offset_mm"])
            annotation["style"].update(alignment)
            if resolver.binding is not None:
                for key, value in alignment.items():
                    resolver.trace[annotation["id"]][key] = {
                        "value": value,
                        "source": "observed peak label displacement",
                    }
        elif annotation["space"] == "figure":
            position = [x * layout["width_mm"], y * layout["height_mm"]]
        else:
            left, top, width, height = panels[annotation["view_id"]]["plot_mm"]
            if annotation["space"] == "data":
                x = _fraction(x, scales[annotation["x_scale"]])
                y = 1 - _fraction(y, scales[annotation["y_scale"]])
            position = [left + x * width, top + y * height]
        annotation["position_mm"] = position
    return annotations


def _guides(
    spec: dict[str, Any],
    views: list[dict[str, Any]],
    scopes: list[dict[str, Any]],
    resolver: StyleResolver,
) -> list[dict[str, Any]]:
    layers = {layer["id"]: (view["id"], layer) for view in views for layer in view["layers"]}
    view_lookup = {view["id"]: view for view in spec["views"]}
    guides = []
    for guide in spec["guides"]:
        scope = guide.get("view_id")
        candidates = [
            name
            for name, (view_id, layer) in layers.items()
            if layer.get("visible", True)
            and layer["legend"]["visible"]
            and (scope is None or view_id == scope)
        ]
        selected = [
            name
            for name in (guide["layer_ids"] or candidates)
            if layers[name][1].get("visible", True)
        ]
        order = [name for name in (guide["order"] or selected) if name in selected]
        result = {
            key: deepcopy(value)
            for key, value in guide.items()
            if key not in {"layer_ids", "order", "labels", "style"}
        }
        local_scopes = scopes + ([view_lookup[scope]["style"]] if scope is not None else [])
        result["style"] = resolver.resolve(guide["id"], "legend", local_scopes, guide["style"])
        result["entries"] = [
            {
                "layer_id": name,
                "label": guide["labels"].get(name, layers[name][1]["legend"]["label"]),
                "marks": layers[name][1]["marks"],
            }
            for name in order
        ]
        if result["visible"] and not result["entries"]:
            if any(not layer.get("visible", True) for _view, layer in layers.values()):
                result["visible"] = False
            else:
                fail(
                    "figure_empty_legend",
                    "Visible legends require at least one eligible semantic layer.",
                    "/guides",
                    "legend_membership",
                )
        guides.append(result)
    return guides


def compile_figure(
    spec: Any,
    datasets: dict[str, dict[str, Any]],
    *,
    scientific_hash: str,
    presentation_hash: str,
) -> dict[str, Any]:
    """Resolve supplied datasets and verify pinned rendering resources/algorithms.

    No user-source/native file reads, scientific algorithm execution, native
    object paths, clocks or implicit backend style defaults enter this boundary.
    """
    spec = validate_figure_spec(spec)
    validate_bound_data(spec, datasets)
    display, geometry = _project(spec, datasets)
    if _apply_domains(deepcopy(spec), geometry) != spec:
        fail(
            "figure_stale_domain_projection",
            "Resolve the current endpoint rules and automatic ticks before sealing or compiling this document.",
            "/scales/domain",
            "current_projection",
        )
    warnings = _viewport_warnings(spec, geometry)
    from .ir import _seal_compiled_figure

    ir = _resolve_projected(spec, datasets, display, geometry, warnings)
    ir.update(scientific_hash=scientific_hash, presentation_hash=presentation_hash)
    return _seal_compiled_figure(ir, ir.get("display_curves", {}), ir.get("scalar_grids", {}))


def _project(
    spec: dict[str, Any], datasets: dict[str, dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, list[Geometry]]]:
    display = resolve_display_curves(spec["views"], datasets)
    return display, _geometries(spec, datasets, display)


def fit_figure_width(
    spec: dict[str, Any],
    datasets: dict[str, dict[str, Any]],
    widths: list[float],
    *,
    auto_columns: bool = False,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], list[Any]]:
    """Keep the selected layout warnings to avoid compiling it again for a revision."""
    spec = validate_figure_spec(spec, pending_domains=True)
    validate_bound_data(spec, datasets)
    display, geometry = _project(spec, datasets)
    from sciplot_core.plot_layout.placements import InsetSizeError

    attempts = []
    fallback = None
    fallback_warnings = []
    legend_error = None
    guides = spec["guides"]
    packing = [None]
    stack = len(spec["views"]) == 1 and "stack_bars" in spec["views"][0]
    if (
        auto_columns
        and len(guides) == 1
        and guides[0]["visible"]
        and guides[0].get("native_layout") != "auto"
        and guides[0]["location"] == "inside-best"
    ):
        packing = list(range(1, min(4, sum(len(v["layers"]) for v in spec["views"])) + 1))
        if stack:
            # Try a single legend row, then wrap it on narrow publication panels.
            count = sum(layer["legend"]["visible"] for layer in spec["views"][0]["layers"])
            packing = list(range(min(4, count), 0, -1)) or [None]
    for width in widths:
        spec["layout"]["width_mm"] = width
        if packing[0] is not None:
            spec["guides"][0]["columns"] = packing[0]
        try:
            spec = _resolve_domains(spec, geometry)
        except InsetSizeError as exc:
            attempts.append(
                dict(
                    width_mm=width, status="no_space", reason_code=exc.reason_code, message=str(exc)
                )
            )
            continue
        warnings = _viewport_warnings(spec, geometry)
        for columns in packing:
            if columns is not None and columns != spec["guides"][0]["columns"]:
                spec["guides"][0]["columns"] = columns
                # A wrapped line key changes physical clearance just as a bar key does.
                spec = _resolve_domains(spec, geometry)
                warnings = _viewport_warnings(spec, geometry)
            candidate = validate_figure_spec(spec)
            try:
                # A size trial needs geometry and QA, not a sealed figure with dummy hashes.
                result = _resolve_projected(candidate, datasets, display, geometry, warnings)
            except ValueError as exc:
                code = getattr(exc, "reason_code", "")
                if code not in {
                    "figure_layout_legend_no_space",
                    "layout_insufficient_plot_space",
                    "layout_invalid_plot_extent",
                }:
                    raise
                if code == "figure_layout_legend_no_space" and len(widths) == 1:
                    if (
                        not legend_error
                        or exc.issues[0]["deficit_mm"] < legend_error.issues[0]["deficit_mm"]
                    ):
                        legend_error = exc
                attempts.append({"width_mm": width, "status": "no_space", "reason_code": code})
                if code == "layout_insufficient_plot_space":
                    break
            else:
                placement = result.get("style_provenance", {}).get(
                    "rendering:inside_best_binding", {}
                )
                # A tall single column consumes the corner along the full
                # diagonal of a sweep. Try wrapping it before widening the page.
                wrap = False
                if columns == 1 and placement:
                    from sciplot_core.plot_layout.decorations import guide_metrics

                    key = result["guides"][0]
                    height = next(
                        p["plot_mm"][3]
                        for p in result["layout"]["panels"]
                        if p["view_id"] == key.get("anchor_view", key.get("view_id"))
                    )
                    wrap = guide_metrics(key)[1] > 0.30 * height
                if columns is not None and (wrap or placement.get("overlap_samples")):
                    if fallback is None:
                        fallback = candidate
                        fallback_warnings = result["layout_qa"]["soft"]
                    continue
                attempts.append({"width_mm": width, "status": "fit"})
                return candidate, attempts, result["layout_qa"]["soft"]
    if fallback is None and legend_error:
        raise legend_error
    return fallback, attempts, fallback_warnings


def _panel_label_style(view, resolver, result):
    trace = resolver.trace[view["id"] + ":panel-label"]
    contract = resolver.snapshot
    for field, property_key in (
        ("font_weight", "panel_label.weight"),
        ("font_size_pt", "panel_label.font_size_pt"),
    ):
        if trace[field]["source"] == "RenderingStyleContract":
            entry = dict(value=deepcopy(contract["properties"][property_key]))
            result["panel_label_style"][field] = entry["value"]
            trace[field] = {
                **entry,
                "source": "RenderingStyleContract",
                "contract_property": property_key,
                "contract_id": contract["contract_id"],
                "content_hash": contract["content_hash"],
            }
    for key in ("align_h", "align_v"):
        trace[key]["source"] = "composition policy"


def resolve_container(view, binding):
    options = view.get("container", {})
    sides = render_value("axis.frame_sides", binding)
    for axis in view["axes"]:
        if not axis["visible"]:
            sides[axis["side"]] = False
    sides.update(options.get("frame_sides", {}))
    return {"background": options.get("background", "canvas"), "frame_sides": sides}


def _project_views(spec, scales, scopes, resolver):
    views = []
    flat_axes = []
    for view in spec["views"]:
        view_scopes = scopes + [view["style"]]
        result: dict[str, Any] = {
            "id": view["id"],
            "panel_label": view["panel_label"],
            **({"media": view["media"]} if "media" in view else {}),
            **{
                k: view[k]
                for k in (
                    "decorations",
                    "reference_track",
                    "orientation",
                    "stack_bars",
                    "pathway",
                    "matrix_plot",
                    "record_plot",
                    "facet_strip",
                    "mirror_side",
                    "waterfall",
                    "contour",
                    "vector_key",
                    "continuous",
                    "bubble",
                    "closed_lines",
                    "highlights",
                    "callout",
                    "field_palette",
                    "aspect",
                    "trajectory",
                    "curve_policy",
                )
                if k in view
            },
            **({"coordinate": view["coordinate"]} if "coordinate" in view else {}),
            "container": resolve_container(view, resolver.binding),
            "panel_label_style": resolver.resolve(
                view["id"] + ":panel-label",
                "annotation",
                view_scopes,
                {"align_h": "left", "align_v": "center"},
            ),
            "axes": [],
            "layers": [],
            **({"display_stack": view["display_stack"]} if "display_stack" in view else {}),
        }
        if resolver.binding is not None:
            _panel_label_style(view, resolver, result)
        for axis in view["axes"]:
            resolved = deepcopy(axis)
            resolved.pop("ticks_mode", None)
            resolved.update(
                view_id=view["id"],
                style=resolver.resolve(axis["id"], "axis", view_scopes, axis["style"]),
                tick_labels=deepcopy(
                    axis.get("tick_labels", [format(value, ".6g") for value in axis["ticks"]])
                ),
            )
            if resolver.binding is not None:
                axis_flow(
                    resolved,
                    scales[axis["scale_id"]],
                    resolver,
                    explicit_labels="tick_labels" in axis,
                    readable_log="curve_policy" in view,
                )
            result["axes"].append(resolved)
            flat_axes.append(resolved)
        layer_order = (
            view["layers"]
            if resolver.binding is not None
            else sorted(view["layers"], key=lambda item: item["z_order"])
        )
        for series_index, layer in series_layers(layer_order):
            resolved = {key: deepcopy(value) for key, value in layer.items() if key != "style"}
            group_point = resolved.pop("group_point_legend", False)
            for mark in resolved["marks"]:
                mark["style"] = resolver.resolve(
                    mark["id"],
                    mark["type"],
                    view_scopes + [layer["style"]],
                    mark["style"],
                    index=series_index,
                    statistical="palette_slot" in layer,
                )
                if group_point and mark["type"] == "point":
                    # Clearance belongs to this observation, not its entire condition.
                    resolved["legend_point_style"] = mark["style"].copy()
            result["layers"].append(resolved)
        if spec.get("publication_spacing"):
            _curve_depth(result["layers"])
        views.append(result)
    if any(v.get("facet_strip", {}).get("context_traces") for v in views):
        from .facets import context

        context(views, resolver.binding)
    return views, flat_axes


def _partition_guides(spec, views, scopes, resolver):
    guides = _guides(spec, views, scopes, resolver)
    # Composite symbols share the real guide and its resolved styles. Their
    # row shapes are laid out with the other native ink at the final size.
    composite = [
        guide
        for guide in guides
        if any(
            layer.keys() & {"condition_key", "overview_key", "key_group"}
            for view in views
            if view["id"] == guide.get("view_id")
            for layer in view["layers"]
        )
    ]
    guides = [guide for guide in guides if guide not in composite]
    return guides, composite


def _frame(spec, views, datasets, scopes, resolver, composite):
    layout_input, panel_margins = resolved_layout_input(spec)
    first = next(
        (
            layer
            for v in views
            for layer in v["layers"]
            if "spokes" in layer or "key_group" in layer or layer.get("facet")
        ),
        {},
    )
    from sciplot_core.plot_layout.physical import regions, template

    frame = template(resolver.binding)
    side_key = None
    if frame and panel_margins is not None:
        panel_margins, side_key = regions(
            frame,
            layout_input,
            panel_margins,
            first,
            any(g["visible"] for g in composite),
            contract_value("canvas.width_mm", resolver.binding),
            projection_height=contract_value("canvas.height_mm", resolver.binding)
            if spec.get("axis_layout_policy") == PHYSICAL_PROJECTIONS
            else None,
        )
    if "spokes" in first:
        resolver.resolve("radar:outline", "line", scopes, {})
    if not frame and "spokes" in first:
        wide = layout_input["width_mm"] >= 120
        radius, cx = (25, 33) if wide else (17, 19)
        if "key_group" not in first:
            cx = layout_input["width_mm"] / 2
        panel_margins = dict(
            left=cx - radius,
            right=layout_input["width_mm"] - cx - radius,
            top=27.5 - radius,
            bottom=27.5 - radius,
        )
    elif not frame and "key_group" in first:
        column = contract_value("canvas.width_mm", resolver.binding)
        reserve = layout_input["width_mm"] - column
        if reserve >= column and any(g["visible"] for g in composite):
            panel_margins["right"] += reserve
            side_key = [column, 0.0, reserve, layout_input["height_mm"]]
        else:
            panel_margins["right"] = 21
    scalar_grids = resolve_scalar_grids(views, datasets, resolver.binding)
    if scalar_grids:
        assert panel_margins is not None  # validate_scalar_scope requires a bound house frame.
        if first.get("facet") and not frame:
            panel_margins = dict(left=17, right=3, top=3, bottom=11)
        elif (
            not first.get("facet")
            and len(views) == 1
            and (
                spec.get("axis_layout_policy") not in VISIBLE_POLICIES
                or any(
                    m.get("colorbar_visible", True)
                    for layer in views[0]["layers"]
                    for m in layer["marks"]
                    if m["type"] == "scalar_grid"
                )
            )
        ):
            panel_margins = {
                **panel_margins,
                "right": panel_margins["right"] + COLORBAR_RIGHT_MARGIN_MM,
            }
    return layout_input, panel_margins, side_key, frame, scalar_grids


def _fit_points(view, frame, scales, resolver, datasets):
    from sciplot_core.plot_layout.decorations import PT_MM
    from .mark_geometry import data_coordinates, fraction
    from .marker_selection import marker_spacing

    def update(mark, **style):
        mark["style"].update(style)
        for key, value in style.items():
            resolver.trace[mark["id"]][key] = dict(value=value, source="print clearance")

    if view.get("curve_policy") == "v3":
        statuses, gap = marker_spacing(view, datasets, scales, frame)
        if gap is not None:
            for mark in statuses:
                # Leave paper between adjacent outlines. Never disappear at a tie.
                radius = min(mark["style"]["marker_size_pt"], max(0.6, 0.4 * gap - 0.2))
                update(mark, marker_size_pt=radius, marker_opacity=1.0, marker_line_width_pt=0.4)
    for layer in view["layers"]:
        marks = {m["type"]: m for m in layer["marks"]}
        if not {"point", "errorbar"} <= marks.keys():
            continue
        point = marks["point"]
        style = point["style"]
        radius = (style["marker_size_pt"] + style["marker_line_width_pt"] / 2) * PT_MM
        data = data_coordinates(datasets, layer)
        for d, span in zip("xy", frame[2:], strict=True):
            scale = scales[layer[d + "_scale"]]
            if any(
                abs(fraction(v, scale) - fraction(end, scale)) * span < radius
                for suffix in ("_low", "_high")
                if d + suffix in data
                for v, end in zip(data[d], data[d + suffix], strict=True)
                if v is not None and end is not None
            ):
                update(
                    point,
                    marker_fill_color="#ffffff",
                    marker_size_pt=min(1.0, style["marker_size_pt"]),
                    marker_line_width_pt=min(0.5, style["marker_line_width_pt"]),
                )
                break


def _limit_mark_widths(views, layout, scales, frame, resolver, datasets):
    frames = {p["view_id"]: p for p in layout["panels"]}
    for view in views:
        panel = frames[view["id"]]
        if unified(resolver.binding):
            _fit_points(view, panel["plot_mm"], scales, resolver, datasets)
        for layer in view["layers"]:
            for mark in layer["marks"]:
                if mark["type"] == "bar":
                    from .mark_geometry import baseline_visible

                    horizontal = mark.get("horizontal")
                    visible = mark.get("span", False) or baseline_visible(
                        mark,
                        scales[layer["x_scale" if horizontal else "y_scale"]],
                        view["container"],
                        panel["plot_mm"][2 if horizontal else 3],
                    )
                    mark["style"]["baseline_border_visible"] = visible
                    if resolver.binding is not None:
                        resolver.trace[mark["id"]].setdefault(
                            "baseline_border_visible",
                            dict(value=visible, source="physical axis coincidence"),
                        )
                # Stacked bars use the categorical slot fraction so interior values can fit.
                if (
                    frame
                    and mark["type"] == "bar"
                    and "stack_bars" not in view
                    and (
                        "category_offset" not in layer or mark.get("width_policy") == "adaptive_v2"
                    )
                ):
                    lo, hi = scales[layer["y_scale" if horizontal else "x_scale"]]["domain"]
                    length = panel["plot_mm"][3 if horizontal else 2]
                    if mark.get("width_policy") == "adaptive_v2":
                        slot_mm = length * layer.get("slot_width", 1) / (hi - lo)
                        width_mm = min(0.40 * slot_mm, 0.17 * length, 8.5)
                        mark["width_data"] = width_mm * (hi - lo) / length
                    else:
                        limit = contract_value("bar.max_width_mm", resolver.binding)
                        if mark.get("width_policy") == "adaptive_v1":
                            limit *= max(1.0, length / 72)
                        mark["width_data"] = min(mark["width_data"], limit * (hi - lo) / length)
                if mark["type"] == "boxplot":
                    lo, hi = scales[layer["x_scale"]]["domain"]
                    stroke = mark["style"]["border_width_pt"] * 25.4 / 72
                    cap = (
                        (render_value("box.max_width_mm", resolver.binding) - stroke)
                        * (hi - lo)
                        / panel["plot_mm"][2]
                    )
                    if unified(resolver.binding):
                        # Leave space next to the median for a specimen at the same height.
                        point = next(
                            (m["style"] for m in layer["marks"] if m["type"] == "point"), None
                        )
                        if point:
                            dot = (
                                (2 * point["marker_size_pt"] + point["marker_line_width_pt"])
                                * 25.4
                                / 72
                            )
                            unit = panel["plot_mm"][2] / (hi - lo)
                            slot = layer.get("slot_width", 1)
                            cap = min(cap, max(slot / 2, slot - (2 * dot + stroke + 0.4) / unit))
                    mark["width_data"] = min(mark["width_data"], cap)
            if layer.get("box_point_layout") in {"auto", "adaptive"} and unified(resolver.binding):
                from sciplot_core.plot_layout.beeswarm import fit_boxes

                fit_boxes(
                    layer, datasets[layer["dataset_id"]], panel["plot_mm"], scales, resolver.binding
                )


def _strip_layout_anchors(views, guides):
    for view in views:
        for axis in view["axes"]:
            for key in (
                "tick_positions_mm",
                "label_position_mm",
                "label_angle",
                "tick_alignment",
            ):
                axis.pop(key)
            if axis["tick_notation"] != "labels":
                axis.pop("tick_labels")
    for guide in guides:
        if guide.get("text_layout") == "legend-metric-flow":
            guide.pop("rect_mm", None)
            for entry in guide["entries"]:
                entry.pop("symbol_mm", None)
                entry.pop("label_mm", None)


def _final_guides(spec, views, layout, flat_axes, guides, composite, resolver):
    axes = {axis["id"]: axis for axis in resolve_axis_text(layout, flat_axes, spec["scales"])}
    for view in views:
        view["axes"] = [axes[axis["id"]] for axis in view["axes"]]
    # Derive the key after physical mark widths and point sizes have been resolved.
    layers = {layer["id"]: layer for view in views for layer in view["layers"]}
    for guide in [*guides, *composite]:
        for entry in guide["entries"]:
            entry["marks"] = legend_marks(layers[entry["layer_id"]])
    anchored = [g for g in guides if "anchor_view" in g]
    guides = resolve_guides(layout, [g for g in guides if "anchor_view" not in g])
    for guide in anchored:
        guide["text_layout"] = "legend-metric-flow"
        guides.append(guide)
    if resolver.binding is not None:
        _strip_layout_anchors(views, guides)
    for guide in composite:
        guide["text_layout"] = "legend-metric-flow"
        if guide["location"] == "inside-best":
            guide["location"] = "top-left"
        guides.append(guide)
    return guides


def _direct_labels(spec, views, scales, layout, geometry, scopes, resolver, guides):
    from .display import baseline_labels
    from .authoring import view_legend

    labels = []
    handled = set()
    for view in views:
        if not (
            view.get("waterfall", {}).get("labels") == "inside_baseline"
            or "display_stack" in view
            and unified(resolver.binding)
        ):
            continue
        owner = view["id"]
        handled.add(owner)
        if any(g["visible"] and g.get("view_id", owner) == owner for g in guides):
            continue
        panel = next(p for p in layout["panels"] if p["view_id"] == owner)
        positions = baseline_labels(view, scales, panel, geometry)
        if positions is not None:
            labels.extend(positions)
            continue
        # Derive a visible fallback in the resolved plan only, like the labels it replaces.
        key = next((g for g in guides if g.get("view_id") == owner), None)
        if key is None:
            raw = view_legend(view_id=owner)
            raw["id"] += "-" + owner.removeprefix("view:")
            (key,) = _guides(dict(spec, guides=[raw]), views, scopes, resolver)
            guides.append(key)
        key.update(visible=True, native_layout="compact")
    if labels:
        spec = dict(spec, annotations=[*spec["annotations"], *labels])
    return spec, handled


def _stack_annotations(
    spec, views, scales, layout, display, scopes, resolver, datasets, guides, handled
):
    if resolver.binding is None:
        # Historical unbound stacks may use z-order rather than source order.
        # Preserve their rendered stack without replaying unaffected curves.
        reordered = [
            view
            for view, original in zip(views, spec["views"], strict=True)
            if "display_stack" in view
            and [layer["id"] for layer in view["layers"]]
            != [layer["id"] for layer in original["layers"]]
        ]
        if reordered:
            display = {**display, **resolve_display_curves(reordered, datasets)}
    annotation_spec = spec
    legacy = [v for v in views if "display_stack" in v and v["id"] not in handled]
    if legacy:
        label_style = resolver.resolve("display-stack:label-size", "annotation", scopes, {})
        labels = stack_labels(
            legacy,
            scales,
            layout,
            display,
            guides,
            font_size_pt=label_style["font_size_pt"],
        )
        annotation_spec = {**spec, "annotations": [*spec["annotations"], *labels]}
    annotations = _annotations(annotation_spec, layout, scopes, resolver, datasets)
    return display, annotations


def _layout_trace(spec, resolver, layout_input, layout, panel_margins, scalar_grids):
    background = "#ffffff"
    if resolver.binding is not None:
        native_background = contract_value("canvas.background", resolver.binding)
        background = {"white": "#ffffff"}.get(native_background, native_background)
        resolver.trace["figure:background"] = {
            "value": spec["theme"].get("background_color", background),
            "source": "figure override"
            if "background_color" in spec["theme"]
            else "RenderingStyleContract",
            "contract_property": "canvas.background",
            "source_value": native_background,
        }
        resolver.trace["figure:layout"] = {
            key: {
                "value": value,
                "source": "figure override"
                if key in spec["layout"]
                else "composition policy"
                if "composition_policy" in spec
                else "RenderingStyleContract",
            }
            for key, value in layout_input.items()
        }
        resolver.trace["figure:panel_margins_mm"] = {
            "value": panel_margins,
            "source": "RenderingStyleContract",
            **({"colorbar_right_reservation_mm": COLORBAR_RIGHT_MARGIN_MM} if scalar_grids else {}),
        }
        additional = []
        assert panel_margins is not None  # A bound house layout has explicit physical margins.
        layout_policy = spec.get("axis_layout_policy")
        if layout_policy == PHYSICAL_PROJECTIONS:
            resolver.trace["figure:panel_margins_mm"]["policy"] = layout_policy
        for panel in layout["panels"] if layout_policy is not None else []:
            cx, cy, cw, ch = panel["cell_mm"]
            px, py, pw, ph = panel["plot_mm"]
            margins = {
                "left": px - cx,
                "top": py - cy,
                "right": cx + cw - px - pw,
                "bottom": cy + ch - py - ph,
            }
            if (
                margins["right"] > panel_margins["right"] + 1e-9
                or margins["top"] > panel_margins["top"] + 1e-9
            ):
                additional.append({"view_id": panel["view_id"], "margins_mm": margins})
        if additional:
            resolver.trace["figure:additional_axis_layout"] = {
                "policy": layout_policy,
                "source": "resolved axis decoration budgets",
                "base_margins_mm": panel_margins,
                "panels": additional,
                "native_text_verified": False,
            }
    return background


def _project_layout(spec, datasets):
    resolver = StyleResolver(spec)
    scales = {item["id"]: item for item in spec["scales"]}
    scopes = [spec["theme"]["project"], spec["theme"]["figure"]]
    views, flat_axes = _project_views(spec, scales, scopes, resolver)
    guides, composite = _partition_guides(spec, views, scopes, resolver)
    layout_input, panel_margins, side_key, frame, scalar_grids = _frame(
        spec, views, datasets, scopes, resolver, composite
    )
    from sciplot_core.plot_layout.placements import insert_children

    roots = [v for v in spec["views"] if "placement" not in v]
    grid_ids = {v["id"] for v in roots}
    layout = solve_layout(
        {**spec["composition"], **layout_input},
        roots,
        [a for a in flat_axes if a["view_id"] in grid_ids],
        [g for g in guides if "anchor_view" not in g],
        guide_cell=next((g["cell"] for g in guides if g["visible"] and "cell" in g), None),
        panel_margins_mm=panel_margins,
        secondary_axis_policy=spec.get("axis_layout_policy"),
        resolved_margins_mm=spec["layout"].get("resolved_margins_mm"),
    )
    insert_children(
        layout,
        spec["views"],
        scales,
        spec["layout"].get("resolved_margins_mm"),
        legacy=spec.get("axis_layout_policy") not in VISIBLE_POLICIES,
    )
    # Insets, equal aspect and colour keys can further constrain the usable width.
    for axis in flat_axes:
        if "coupled_x" in axis and "ticks" not in axis["coupled_x"]:
            from sciplot_core.current.coupled_axes import project

            panel = next(p for p in layout["panels"] if p["view_id"] == axis["view_id"])
            scale = scales[axis["scale_id"]]
            project(axis, scale, panel["plot_mm"][2])
            axis_flow(axis, scale, resolver, explicit_labels=True)
    if side_key:
        layout["figure_guide_bounds_mm"] = side_key
    _limit_mark_widths(views, layout, scales, frame, resolver, datasets)
    return (
        resolver,
        scales,
        scopes,
        views,
        flat_axes,
        guides,
        composite,
        layout_input,
        panel_margins,
        scalar_grids,
        layout,
    )


def point_frame(spec, datasets):
    """Physical frame for already validated, frozen XY measurements, without building ink."""
    *_, layout = _project_layout(deepcopy(spec), datasets)
    return layout


def _resolve_projected(
    spec: dict[str, Any],
    datasets: dict[str, dict[str, Any]],
    display: dict[str, Any],
    geometry: dict[str, list[Geometry]],
    data_warnings: list[dict[str, Any]],
) -> dict[str, Any]:
    (
        resolver,
        scales,
        scopes,
        views,
        flat_axes,
        guides,
        composite,
        layout_input,
        panel_margins,
        scalar_grids,
        layout,
    ) = _project_layout(spec, datasets)
    spec, handled = _direct_labels(spec, views, scales, layout, geometry, scopes, resolver, guides)
    if resolver.binding is not None:
        resolve_house_legends(spec, guides, datasets, layout, resolver, geometry, views)
    guides = _final_guides(spec, views, layout, flat_axes, guides, composite, resolver)
    display, annotations = _stack_annotations(
        spec, views, scales, layout, display, scopes, resolver, datasets, guides, handled
    )
    qa = structural_publication_qa(layout, annotations=annotations)
    qa["soft"].extend(data_warnings)
    if qa["hard"]:
        fail(
            "figure_publication_qa_failed",
            "Resolved figure geometry violates deterministic publication checks.",
            "/layout",
            "publication_qa",
            issues=qa["hard"],
        )
    background = _layout_trace(spec, resolver, layout_input, layout, panel_margins, scalar_grids)
    # The seal owns the detached IR snapshot, including its scientific arrays.
    ir = {
        "kind": "sciplot_plot_ir",
        "schema_version": 3,
        "figure": {
            "id": spec["id"],
            "background_color": spec["theme"].get("background_color", background).lower(),
        },
        "datasets": datasets,
        **({"resources": spec["resources"]} if "resources" in spec else {}),
        "scales": [
            {key: deepcopy(value) for key, value in scale.items() if key != "domain_rule"}
            for scale in spec["scales"]
        ],
        "views": views,
        "layout": layout,
        "guides": guides,
        "annotations": annotations,
        "layout_qa": qa,
        **({"display_curves": display} if display else {}),
        **({"scalar_grids": scalar_grids} if scalar_grids else {}),
        **(
            {
                "rendering_contract": resolver.binding,
                "style_provenance": resolver.trace,
                **(
                    {"composition_policy": spec["composition_policy"]}
                    if "composition_policy" in spec
                    else {}
                ),
            }
            if resolver.binding is not None
            else {}
        ),
    }
    from .composite import expand_instances

    ir = expand_instances(ir, spec)
    from .isolines import contour_parts

    contour_parts(ir)
    if any("continuous" in v for v in views):
        from .vertices import color_parts

        color_parts(ir)
    from .peak_annotations import resolve_callouts

    resolve_callouts(ir)
    return ir
