"""Current-view endpoint rules own bounds; numeric domains/ticks are projections.

This boundary reads only already resolved datasets. It never loads sources,
executes transforms, persists a document, or changes historical unmarked specs.
"""
from collections.abc import Iterator
from typing import Any

from sciplot_core.plot_document.errors import fail

from .display import resolve_display_curves
from .domain_values import CURRENT_VIEW_V1, CURRENT_VIEW_V3, CURRENT_VIEW_VERSIONS, nonnegative_minimum, numeric_axis
from .mark_geometry import Geometry, extent_values, layer_geometry, window_intersects
from .validation import validate_bound_data, validate_figure_spec


def is_current_view(spec: dict[str, Any]) -> bool:
    return spec.get("domain_semantics") in CURRENT_VIEW_VERSIONS


def _geometries(spec: dict[str, Any], datasets: dict[str, dict[str, Any]],
                display: dict[str, Any]) -> dict[str, list[Geometry]]:
    scales = {scale["id"]: scale for scale in spec["scales"]}
    result = {}
    for view in spec["views"]:
        for layer in view["layers"]:
            geometry = layer_geometry(layer, datasets, display_curves=display)
            for dimension in ("x", "y"):
                scale = scales[layer[dimension + "_scale"]]
                if scale["transform"] == "log" and any(value <= 0 for value in extent_values(geometry, dimension)):
                    fail("figure_log_geometry_domain", "Every drawable data-space coordinate must be positive on a log scale, including hidden bars and baselines.",
                         "/views/layers/marks", "log_geometry", layer_id=layer["id"], scale_id=scale["id"])
            result[layer["id"]] = geometry
    return result


def resolve_current_view(value: Any, datasets: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Accept pending old numeric projections, return a complete sealable spec.

    Only this writer derives numeric current-view domains and automatic ticks.
    Fixed tick conflicts reject the whole candidate; no user tick is discarded.
    """
    spec = validate_figure_spec(value, pending_domains=True)
    if not is_current_view(spec):
        return spec
    validate_bound_data(spec, datasets)
    display = resolve_display_curves(spec["views"], datasets)
    return _apply_domains(spec, _geometries(spec, datasets, display))


def _apply_domains(spec: dict[str, Any], geometries: dict[str, list[Geometry]]) -> dict[str, Any]:
    ticks_by_scale = {}
    stack_x_scales = {layer["x_scale"] for view in spec["views"] if "display_stack" in view for layer in view["layers"]}
    auto_ticks = {axis["scale_id"] for view in spec["views"] for axis in view["axes"]
                  if axis["ticks_mode"] == "automatic"}
    for scale in spec["scales"]:
        dimension = scale["dimension"]
        values = [value for view in spec["views"] for layer in view["layers"]
                  if layer.get("visible", True) and layer[dimension + "_scale"] == scale["id"]
                  for value in extent_values(geometries[layer["id"]], dimension)]
        rule = scale["domain_rule"]
        automatic = any(rule[endpoint]["mode"] != "fixed" for endpoint in ("minimum", "maximum"))
        if automatic and not values:
            fail("figure_empty_auto_extent", "An automatic endpoint requires visible drawable extent independent of domain-spanning rules.",
                 "/scales/domain_rule", "visible_extent", scale_id=scale["id"])
        endpoints = {name: rule[name].get("value") for name in ("minimum", "maximum")}
        if rule["minimum"]["mode"] == "auto_zero_if_nonnegative":
            endpoints["minimum"] = nonnegative_minimum(values)
        try:
            if scale["id"] in stack_x_scales and scale["transform"] == "linear" and all(
                rule[name]["mode"] == "auto" for name in ("minimum", "maximum")
            ):
                from sciplot_core.studio_render.axis_limits import _solve_linear_axis_policy

                policy = _solve_linear_axis_policy(min(values), max(values))
                domain = list(policy.display_bounds)
                ticks = sorted(policy.major_ticks, reverse=scale["direction"] == "descending")
            else:
                domain, ticks = numeric_axis(values or [endpoints["minimum"], endpoints["maximum"]],
                    quantity=scale["quantity"], transform=scale["transform"], dimension=dimension,
                    relative_constant_span=spec["domain_semantics"] != CURRENT_VIEW_V1,
                    legacy_log=spec["domain_semantics"] != CURRENT_VIEW_V3,
                    extend_empty_log_ticks=(rule.get("empty_log_ticks") == "extend_to_anchors_v1" and scale["id"] in auto_ticks),
                    **endpoints)
        except (ValueError, OverflowError) as exc:
            fail("figure_current_view_domain", str(exc), "/scales/domain_rule", "resolved_endpoints", scale_id=scale["id"])
        scale["domain"] = domain
        ticks_by_scale[scale["id"]] = ticks
    for view in spec["views"]:
        for axis in view["axes"]:
            if axis["ticks_mode"] == "automatic":
                axis["ticks"] = list(ticks_by_scale[axis["scale_id"]])
            else:
                scale = next(scale for scale in spec["scales"] if scale["id"] == axis["scale_id"])
                outside = [tick for tick in axis["ticks"] if not scale["domain"][0] <= tick <= scale["domain"][1]]
                if outside:
                    fail("figure_fixed_ticks_domain_conflict", "Current bounds would exclude fixed ticks. Revise the tick list or explicitly restore automatic ticks in this same change.",
                         "/views/axes/ticks", "preserve_fixed_ticks", axis_id=axis["id"], ticks=outside)
    return validate_figure_spec(spec)


def current_view_qa(spec: dict[str, Any], datasets: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Viewport checks follow actual marks; all-layer scientific checks run first."""
    display = resolve_display_curves(spec["views"], datasets)
    return _viewport_warnings(spec, _geometries(spec, datasets, display))


def visible_window_intersections(spec: dict[str, Any], geometry: dict[str, list[Geometry]]
                                 ) -> Iterator[tuple[dict[str, Any], list[bool]]]:
    """Classify each visible layer's primitives against both active axes, in draw order."""
    scales = {scale["id"]: scale for scale in spec["scales"]}
    for view in spec["views"]:
        for layer in view["layers"]:
            if not layer.get("visible", True):
                continue
            inside = [window_intersects(item, scales[layer["x_scale"]], scales[layer["y_scale"]])
                      for item in geometry[layer["id"]]]
            if not any(inside):
                fail("figure_empty_visible_layer", "Every visible layer must have drawable geometry intersecting its current window.",
                     "/views/layers", "visible_data", layer_id=layer["id"])
            yield layer, inside


def _viewport_warnings(spec: dict[str, Any], geometry: dict[str, list[Geometry]]) -> list[dict[str, Any]]:
    return [{"code": "geometry_outside_current_domain", "semantic_id": layer["id"],
             "primitive_count": inside.count(False)}
            for layer, inside in visible_window_intersections(spec, geometry) if not all(inside)]
