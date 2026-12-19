"""Current-view endpoint rules own bounds; numeric domains/ticks are projections.

This boundary reads only already resolved datasets. It never loads sources,
executes transforms, persists a document, or changes historical unmarked specs.
"""
from collections.abc import Iterator
from typing import Any

from sciplot_core.plot_document.errors import fail

from .display import resolve_display_curves
from .domain_values import nonnegative_minimum, numeric_axis, previous_auto_ticks
from .mark_geometry import Geometry, extent_values, layer_geometry, window_intersects
from .validation import validate_bound_data, validate_figure_spec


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
    validate_bound_data(spec, datasets)
    display = resolve_display_curves(spec["views"], datasets)
    return _apply_domains(spec, _geometries(spec, datasets, display))


def _apply_domains(spec: dict[str, Any], geometries: dict[str, list[Geometry]], *,
                   replay_ticks: bool = False) -> dict[str, Any]:
    ticks_by_scale = {}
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
        if rule.get("require_extent") and (automatic or not values or
                min(values) < endpoints["minimum"] or max(values) > endpoints["maximum"]):
            fail("figure_extent_outside_range", "Fixed range excludes measurements or uncertainty. Review the data or select auto.",
                 "/scales/domain_rule", "required_extent", scale_id=scale["id"])
        try:
            domain, ticks = numeric_axis(
                values or [endpoints["minimum"], endpoints["maximum"]],
                transform=scale["transform"], dimension=dimension, padding=rule.get("padding"), **endpoints,
            )
        except (ValueError, OverflowError) as exc:
            fail("figure_current_view_domain", str(exc), "/scales/domain_rule", "resolved_endpoints", scale_id=scale["id"])
        scale["domain"] = domain
        ticks_by_scale[scale["id"]] = previous_auto_ticks(domain, values, scale) if replay_ticks else ticks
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


def crossing_warnings(ir: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Additional observations on a sealed render. Do not change legacy IR digests."""
    from .mark_geometry import data_coordinates, mark_data_geometry

    scales = {s["id"]: s for s in ir["scales"]}
    for view in ir["views"]:
        for layer in view["layers"]:
            if not layer.get("visible", True):
                continue
            for mark in layer["marks"]:
                kind = mark["type"]
                if kind not in {"bar", "errorbar", "band"}:
                    continue
                sx, sy = scales[layer["x_scale"]], scales[layer["y_scale"]]
                x0, x1 = sx["domain"]
                y0, y1 = sy["domain"]
                parts = mark_data_geometry(data_coordinates(ir["datasets"], layer), mark)
                n = sum(any(not (x0 <= x <= x1 and y0 <= y <= y1) for x, y in part.points)
                        and window_intersects(part, sx, sy) for part in parts)
                if n:
                    yield dict(code=f"partial_{kind}", semantic_id=layer["id"], primitive_count=n)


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
    warnings = []
    limits = {s["id"]: s["domain"] for s in spec["scales"]}
    for layer, inside in visible_window_intersections(spec, geometry):
        key = layer["id"]
        if not all(inside):
            warnings.append(dict(code="geometry_outside_current_domain", semantic_id=key,
                                 primitive_count=inside.count(False)))
        # A continuous line can cross the frame even with every vertex outside.
        # Paired points already report their own primitives. Never double count them.
        if {m["type"] for m in layer["marks"]} == {"line"}:
            x0, x1 = limits[layer["x_scale"]]
            y0, y1 = limits[layer["y_scale"]]
            outside = sum(not (x0 <= x <= x1 and y0 <= y <= y1)
                          for path, visible in zip(geometry[key], inside, strict=True)
                          if visible for x, y in path.points)
            if outside:
                warnings.append(dict(code="line_vertices_outside_current_domain", semantic_id=key,
                                     vertex_count=outside))
    return warnings
