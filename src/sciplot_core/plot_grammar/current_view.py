"""Current-view endpoint rules own bounds; numeric domains/ticks are projections.

This boundary reads only already resolved datasets. It never loads sources,
executes transforms or persists a document.
"""

from collections.abc import Iterator
from typing import Any

from sciplot_core.plot_document.errors import fail
from sciplot_core.rendering_contract.registry import unified

from .display import resolve_display_curves
from .domain_values import nonnegative_minimum, numeric_axis
from .mark_geometry import Geometry, extent_values, layer_geometry, window_intersects
from .validation import validate_bound_data, validate_figure_spec


def _geometries(
    spec: dict[str, Any], datasets: dict[str, dict[str, Any]], display: dict[str, Any]
) -> dict[str, list[Geometry]]:
    scales = {scale["id"]: scale for scale in spec["scales"]}
    result = {}
    if any("contour" in v for v in spec["views"]):
        from .isolines import contour_parts
        from copy import deepcopy

        spec = deepcopy(spec)
        contour_parts(dict(spec, datasets=datasets))
    for view in spec["views"]:
        for layer in view["layers"]:
            geometry = layer_geometry(layer, datasets, display_curves=display)
            for dimension in ("x", "y"):
                scale = scales[layer[dimension + "_scale"]]
                if scale["transform"] == "log" and any(
                    value <= 0 for value in extent_values(geometry, dimension)
                ):
                    fail(
                        "figure_log_geometry_domain",
                        "Every drawable data-space coordinate must be positive on a log scale, including hidden bars and baselines.",
                        "/views/layers/marks",
                        "log_geometry",
                        layer_id=layer["id"],
                        scale_id=scale["id"],
                    )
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
    return _resolve_domains(spec, _geometries(spec, datasets, display))


def _scale_values(spec, geometries, scale):
    dimension = scale["dimension"]
    values = [
        value
        for view in spec["views"]
        for layer in view["layers"]
        if layer.get("visible", True) and layer[dimension + "_scale"] == scale["id"]
        for value in extent_values(geometries[layer["id"]], dimension)
    ]
    if dimension == "y":
        values.extend(
            d["y"]
            for view in spec["views"]
            if any(layer["y_scale"] == scale["id"] for layer in view["layers"])
            for d in view.get("decorations", [])
            if d["type"] == "bracket"
        )
    return values


def _budgets(spec):
    from sciplot_core.plot_layout.physical import scale_budgets
    from sciplot_core.rendering_contract import require_binding

    return scale_budgets(spec, require_binding(spec["rendering_contract"])["properties"])


class PanelExtents:
    """Project the same union of measured geometry through each independent frame."""

    def __init__(self, spec, datasets):
        self.spec = spec
        display = resolve_display_curves(spec["views"], datasets)
        self.geometry = _geometries(spec, datasets, display)
        self.budgets = _budgets(spec)

    def extent(self, scale):
        values = _scale_values(self.spec, self.geometry, scale)
        return (min(values), max(values)) if values else ()

    def fit(self, scale, values):
        # A local fixed window has already passed its own extent constraints.
        rule = scale["domain_rule"]
        if all(rule[k]["mode"] == "fixed" for k in ("minimum", "maximum")):
            return scale["domain"]
        _, domain, _ = next(
            _numeric_scales(self.spec, self.geometry, self.budgets, shared=(scale["id"], values))
        )
        return domain


def _numeric_scales(spec, geometries, budgets, *, shared=None):
    from sciplot_core.plot_layout.physical import key_correction, curve_key_correction

    for scale in spec["scales"]:
        if shared and shared[0] != scale["id"]:
            continue
        size = budgets.get(scale["id"])
        dimension = scale["dimension"]
        values = list(shared[1]) if shared else _scale_values(spec, geometries, scale)
        if not shared and dimension == "x" and spec["views"][0].get("mirror_side") == "left":
            for other in spec["scales"]:
                if (
                    other["dimension"] == "x"
                    and other["id"] != scale["id"]
                    and other["unit"] == scale["unit"]
                ):
                    values = [*values, *_scale_values(spec, geometries, other)]
        rule = scale["domain_rule"]
        automatic = any(rule[endpoint]["mode"] != "fixed" for endpoint in ("minimum", "maximum"))
        if automatic and not values:
            fail(
                "figure_empty_auto_extent",
                "An automatic endpoint requires visible drawable extent independent of domain-spanning rules.",
                "/scales/domain_rule",
                "visible_extent",
                scale_id=scale["id"],
            )
        endpoints = {name: rule[name].get("value") for name in ("minimum", "maximum")}
        if rule["minimum"]["mode"] == "auto_zero_if_nonnegative":
            endpoints["minimum"] = nonnegative_minimum(values)
        if rule.get("require_extent") and (
            automatic
            or not values
            or min(values) < endpoints["minimum"]
            or max(values) > endpoints["maximum"]
        ):
            fail(
                "figure_extent_outside_range",
                "Fixed range excludes measurements or uncertainty. Review the data or select auto.",
                "/scales/domain_rule",
                "required_extent",
                scale_id=scale["id"],
            )
        layers = [
            s
            for v in spec["views"]
            for s in v["layers"]
            if s[dimension + "_scale"] == scale["id"] and s.get("visible", True)
        ]
        marks = {m["type"] for s in layers for m in s["marks"]}
        profile, rows = "curve", 0
        if any(
            v.get("display_stack") and any(layer in layers for layer in v["layers"])
            for v in spec["views"]
        ):
            profile = None
        if dimension == "y":
            rows = len(
                {
                    s["condition_key"]
                    for s in layers
                    if "condition_key" in s and "sample_key" not in s
                }
            )
            if any("overview_key" in s for s in layers):
                profile = "overview"
            elif "bar" in marks:
                profile = "bar"
            elif "boxplot" in marks:
                profile = "box"
            elif any({"x_low", "y_low"} <= s["mappings"].keys() for s in layers):
                # Both numeric coordinates use measured limits and physical cap clearance.
                profile = "curve"
            elif "errorbar" in marks or any(s.get("connected") for s in layers):
                profile = "category"
            elif scale.get("quantity") == "offset_heat_flow":
                profile = None
            elif scale.get("quantity") == "phase":
                profile = "phase"
            elif (
                spec.get("publication_spacing")
                and scale.get("quantity") == "norm"
                and values
                and min(values) <= 1 <= max(values) * 1.12
            ):
                values.append(1.0)
        padding = rule.get("padding")
        # A selected thermal ramp ends at measured temperatures. Do not extend a
        # continuous stacked trace into adjacent holds by rounding its frame out.
        if (
            dimension == "x"
            and scale["quantity"] == "temperature"
            and scale["transform"] == "linear"
            and marks == {"line"}
            and padding is None
            and automatic
            and min(values) < max(values)
            and unified(spec.get("rendering_contract"))
            and any(
                "waterfall" in v and any(layer in layers for layer in v["layers"])
                for v in spec["views"]
            )
        ):
            padding = [0.0, 0.0]
        try:
            domain, ticks = numeric_axis(
                values or [endpoints["minimum"], endpoints["maximum"]],
                physical=size.get(dimension) if size else None,
                phase_anchor_fraction=size["phase_anchor_fraction"] if size else 0,
                quantity=scale["quantity"],
                profile=profile if spec.get("publication_spacing") else None,
                rows=rows,
                height=max(
                    1,
                    size["y"][0]
                    if size and len(spec["views"]) > 1
                    else spec["layout"]["height_mm"] - 16.5,
                ),
                transform=scale["transform"],
                dimension=dimension,
                padding=padding,
                **endpoints,
            )
            if (
                size
                and dimension == "y"
                and automatic
                and endpoints["maximum"] is None
                and not rule.get("padding")
            ):
                adjusted = None
                if "top_key" in size:
                    adjusted = key_correction(
                        size, spec, dict(scale, domain=domain), geometries, values
                    )
                elif endpoints["minimum"] is None:
                    adjusted = curve_key_correction(
                        size, spec, dict(scale, domain=domain), geometries
                    )
                if adjusted:
                    domain, ticks = numeric_axis(
                        values,
                        physical=adjusted,
                        phase_anchor_fraction=size["phase_anchor_fraction"],
                        quantity=scale["quantity"],
                        transform=scale["transform"],
                        dimension=dimension,
                        **endpoints,
                    )
        except (ValueError, OverflowError) as exc:
            fail(
                "figure_current_view_domain",
                str(exc),
                "/scales/domain_rule",
                "resolved_endpoints",
                scale_id=scale["id"],
            )
        if (
            dimension == "x"
            and len(ticks) >= 5
            and scale["transform"] == "linear"
            and any(layer.get("facet") == "horizontal" for layer in layers)
        ):
            # Keep the zero anchor on narrow facets. A fixed tick list still wins.
            ticks = ticks[(ticks.index(0) % 2 if 0 in ticks else 0) :: 2]
        if (
            size
            and scale["transform"] == "linear"
            and rule["minimum"]["mode"] == "auto_zero_if_nonnegative"
            and spec["composition"].get("weight_basis") == "plot"
            and len(ticks) > 2
        ):
            span = size[dimension][0]
            if span < 20:
                spacing = 7 if dimension == "x" else 4.2
                from math import ceil

                stride = min(
                    len(ticks) - 1,
                    max(
                        1, ceil(spacing * (domain[1] - domain[0]) / ((ticks[1] - ticks[0]) * span))
                    ),
                )
                ticks = ticks[ticks.index(0) % stride if 0 in ticks else 0 :: stride]
        if clearance := rule.get("auto_headroom"):
            from sciplot_core.plot_layout.physical import expanded_axis

            domain, ticks = expanded_axis(scale, domain, ticks, clearance)
        yield scale, domain, ticks


def _resolve_domains(spec, geometries):
    """Settle a private layout before sealing. Compilation still checks a single step."""
    from copy import deepcopy

    # Only scales and axes are written. Keep geometry and large media payloads shared.
    for _ in range(4):
        previous = deepcopy((spec["scales"], [v["axes"] for v in spec["views"]]))
        _project_domains(spec, geometries)
        if previous == (spec["scales"], [v["axes"] for v in spec["views"]]):
            return validate_figure_spec(spec)
    fail(
        "figure_current_view_domain",
        "Automatic bounds and ticks did not settle for this layout.",
        "/scales/domain_rule",
        "resolved_endpoints",
    )


def _apply_domains(spec: dict[str, Any], geometries: dict[str, list[Geometry]]) -> dict[str, Any]:
    _project_domains(spec, geometries)
    return validate_figure_spec(spec)


def _project_domains(spec, geometries):
    from sciplot_core.plot_layout.physical import couple_axes

    budgets = _budgets(spec)
    ticks_by_scale = {}
    for scale, domain, ticks in _numeric_scales(spec, geometries, budgets):
        scale["domain"] = domain
        ticks_by_scale[scale["id"]] = ticks
    couple_axes(spec, budgets, ticks_by_scale, geometries)
    for view in spec["views"]:
        for axis in view["axes"]:
            if "coupled_x" in axis:
                from sciplot_core.current.coupled_axes import project

                scale = next(s for s in spec["scales"] if s["id"] == axis["scale_id"])
                width = budgets.get(scale["id"], {}).get("x", [spec["layout"]["width_mm"] - 22])[0]
                project(axis, scale, width)
            elif axis["ticks_mode"] == "automatic":
                axis["ticks"] = list(ticks_by_scale[axis["scale_id"]])
            else:
                scale = next(scale for scale in spec["scales"] if scale["id"] == axis["scale_id"])
                outside = [
                    tick
                    for tick in axis["ticks"]
                    if not scale["domain"][0] <= tick <= scale["domain"][1]
                ]
                if outside:
                    fail(
                        "figure_fixed_ticks_domain_conflict",
                        "Current bounds would exclude fixed ticks. Revise the tick list or explicitly restore automatic ticks in this same change.",
                        "/views/axes/ticks",
                        "preserve_fixed_ticks",
                        axis_id=axis["id"],
                        ticks=outside,
                    )
            if view.get("mirror_side") in ("top", "bottom") and axis["side"] == "left":
                # The seam owns a single measured zero, including for manual ticks.
                axis["ticks"] = [v for v in axis["ticks"] if v != 0]
    domains = {s["id"]: s["domain"] for s in spec["scales"]}
    windows = {
        v["id"]: {a["side"]: domains[a["scale_id"]] for a in v["axes"]} for v in spec["views"]
    }
    for view in spec["views"]:
        if "zoom_of" in view:
            outer = windows[view["zoom_of"]]
            for side, (a, b) in windows[view["id"]].items():
                if side == "top":
                    continue
                if not outer[side][0] <= a < b <= outer[side][1]:
                    raise ValueError("Zoom limits must lie inside the parent scale.")


def crossing_warnings(ir: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Additional observations on a sealed render."""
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
                n = sum(
                    any(not (x0 <= x <= x1 and y0 <= y <= y1) for x, y in part.points)
                    and window_intersects(part, sx, sy)
                    for part in parts
                )
                if n:
                    yield dict(code=f"partial_{kind}", semantic_id=layer["id"], primitive_count=n)


def visible_window_intersections(
    spec: dict[str, Any], geometry: dict[str, list[Geometry]]
) -> Iterator[tuple[dict[str, Any], list[bool]]]:
    """Classify each visible layer's primitives against both active axes, in draw order."""
    scales = {scale["id"]: scale for scale in spec["scales"]}
    for view in spec["views"]:
        for layer in view["layers"]:
            if not layer.get("visible", True):
                continue
            inside = [
                window_intersects(item, scales[layer["x_scale"]], scales[layer["y_scale"]])
                for item in geometry[layer["id"]]
            ]
            if not any(inside):
                fail(
                    "figure_empty_visible_layer",
                    "Every visible layer must have drawable geometry intersecting its current window.",
                    "/views/layers",
                    "visible_data",
                    layer_id=layer["id"],
                )
            yield layer, inside


def _viewport_warnings(
    spec: dict[str, Any], geometry: dict[str, list[Geometry]]
) -> list[dict[str, Any]]:
    warnings = []
    limits = {s["id"]: s["domain"] for s in spec["scales"]}
    for layer, inside in visible_window_intersections(spec, geometry):
        key = layer["id"]
        if not all(inside):
            warnings.append(
                dict(
                    code="geometry_outside_current_domain",
                    semantic_id=key,
                    primitive_count=inside.count(False),
                )
            )
        # A continuous line can cross the frame even with every vertex outside.
        # Paired points already report their own primitives. Never double count them.
        if {m["type"] for m in layer["marks"]} == {"line"}:
            x0, x1 = limits[layer["x_scale"]]
            y0, y1 = limits[layer["y_scale"]]
            outside = sum(
                not (x0 <= x <= x1 and y0 <= y <= y1)
                for path, visible in zip(geometry[key], inside, strict=True)
                if visible
                for x, y in path.points
            )
            if outside:
                warnings.append(
                    dict(
                        code="line_vertices_outside_current_domain",
                        semantic_id=key,
                        vertex_count=outside,
                    )
                )
    return warnings
