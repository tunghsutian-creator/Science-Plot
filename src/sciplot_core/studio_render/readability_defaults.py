"""Apply physical readability defaults to rendering options."""

from __future__ import annotations

from collections.abc import Iterable
import math
from typing import Any

from sciplot_core.policy import (
    TENSILE_AXIS_PADDING_FRACTION,
    DEFAULT_LINEAR_AXIS_PADDING_FRACTION,
    LINEAR_OUTER_PADDING_FRACTION,
    is_removed_outside_legend_position,
    normalize_legend_position,
)

from sciplot_core.studio_render.axis_projection import compact_linear_axis, log_domain, tiny_coordinates
from sciplot_core.studio_render.models import (
    STACKED_TEMPLATE_IDS,
    CATEGORICAL_TEMPLATE_IDS,
    StudioSeries,
)

from sciplot_core.studio_render.domain_defaults import (
    _explicit_render_options,
)

from sciplot_core.studio_render.label_density import (
    _legend_is_dense,
    _wide_size_for_dense_legend,
)

from sciplot_core.studio_render.factor_legend import curve_legend_placement
from sciplot_core.studio_render.legend_placement import (
    _auto_inside_legend_placement, manual_anchor_fraction,
)

from sciplot_core.studio_render.legend_clearance import (
    _reserve_vertical_legend_clearance,
)

from sciplot_core.studio_render.categorical_layout import (
    _categorical_bar_axis_defaults,
)

from sciplot_core.studio_render.template_resolution import (
    _looks_like_wavenumber_axis,
    _looks_like_tensile_axis,
)

from sciplot_core.studio_render.axis_scale import (
    _axis_scale,
)

from sciplot_core.studio_render.value_parsing import (
    _string_list,
)


def compact_mechanical_axis(values: Iterable[object], *, padding_fraction: float) -> tuple[float, float, tuple[float, ...]] | None:
    """The existing symmetrical stress-strain readability policy on exact observations."""
    limits = compact_linear_axis(values, padding_fraction=padding_fraction)
    if limits is None:
        return None
    low, high, ticks = limits
    if len(ticks) >= 2:
        step = min(right - left for left, right in zip(ticks, ticks[1:], strict=False) if right > left)
        edge_step = step / 2.
        low = math.floor(low / edge_step + 1e-12) * edge_step
        high = math.ceil(high / edge_step - 1e-12) * edge_step
        first = math.ceil(low / step - 1e-12)
        last = math.floor(high / step + 1e-12)
        digits = max(12, 1 - math.floor(math.log10(step)))
        ticks = tuple(round(index * step, digits) for index in range(first, last + 1))
    return low, high, ticks


def _apply_readability_render_defaults(
    render_options: dict[str, Any],
    *,
    request: dict[str, Any],
    axis_info: dict[str, Any],
    series: list[StudioSeries],
    template_id: str,
) -> dict[str, Any]:
    updated = dict(render_options)
    explicit_options = _explicit_render_options(request)
    label_mode = str(updated.get("series_label_mode") or "legend").strip().casefold()
    raw_legend_position = updated.get("legend_position")
    legend_position = normalize_legend_position(raw_legend_position)
    autofixes = _string_list(updated.get("_autofixes_applied"))
    temperature_axis_text = " ".join(
        str(value or "")
        for value in (
            request.get("rule_id"),
            updated.get("x_metric"),
            updated.get("x_label_override"),
            axis_info.get("x_label"),
        )
    ).casefold()

    def coordinates(axis: str) -> Iterable[float]:
        return (v for item in series for v in (item.x_values if axis == "x" else item.y_values)
                if math.isfinite(v))

    def compact(axis: str, reason: str, *, padding: float = DEFAULT_LINEAR_AXIS_PADDING_FRACTION,
                mechanical: bool = False, nonnegative_zero: bool = False) -> None:
        if _axis_scale(updated, axis) != "linear" or any(
            f"{axis}_{field}" in explicit_options for field in ("min", "max", "ticks")
        ):
            return
        solver = compact_mechanical_axis if mechanical else compact_linear_axis
        limits = solver(coordinates(axis), padding_fraction=padding)
        if limits is None:
            return
        low, high, ticks = limits
        if nonnegative_zero and all(value >= 0.0 for value in coordinates(axis)):
            low, ticks = 0.0, tuple(value for value in ticks if value >= 0.0)
        updated.update({f"{axis}_min": low, f"{axis}_max": high, f"{axis}_ticks": list(ticks)})
        autofixes.append(reason)

    rule_id = str(request.get("rule_id") or "").strip()
    if template_id not in CATEGORICAL_TEMPLATE_IDS:
        if rule_id == "tensile_curve" or _looks_like_tensile_axis(axis_info):
            for axis in ("x", "y"):
                compact(axis, "tensile_two_sided_axis_whitespace",
                        padding=TENSILE_AXIS_PADDING_FRACTION, mechanical=True)
        for axis in ("x", "y"):
            if any(f"{axis}_{field}" in updated or f"{axis}_{field}" in explicit_options
                   for field in ("min", "max", "ticks")):
                continue
            if values := tiny_coordinates(coordinates(axis)):
                if _axis_scale(updated, axis) == "log":
                    if min(values) > 0:
                        updated[f"{axis}_min"], updated[f"{axis}_max"] = log_domain(values, axis)
                else:
                    compact(axis, "small_coordinates_axis_compacted", padding=LINEAR_OUTER_PADDING_FRACTION)
    if "temperature" in temperature_axis_text:
        compact("x", "temperature_axis_compacted")
    if rule_id == "tga_curve":
        compact("y", "tga_mass_axis_compacted")
    if rule_id == "gpc_sec_chromatogram":
        compact("x", "gpc_molar_mass_axis_compacted")
        compact("y", "gpc_distribution_axis_compacted", nonnegative_zero=True)
    if is_removed_outside_legend_position(raw_legend_position):
        updated["legend_position"] = "auto"
        for key in (
            "legend_horz_position",
            "legend_vert_position",
            "legend_horz_manual",
            "legend_vert_manual",
        ):
            updated.pop(key, None)
        autofixes.append("legend_outside_removed")

    if template_id in STACKED_TEMPLATE_IDS:
        if updated.get("stack_peak_envelope") is True:
            compact("y", "stack_full_peak_envelope_axis", padding=0.08)
        if _looks_like_wavenumber_axis(axis_info):
            from sciplot_core.studio_render.spectral_axis_display import spectral_y_ticks

            updated["show_y_ticks"] = spectral_y_ticks(request, series_count=len(series))
            y_label = str(
                updated.get("y_label_override") or axis_info.get("y_label") or ""
            ).strip()
            if (
                len(series) == 1
                and str(updated.get("baseline") or "none").casefold() == "none"
            ):
                updated.setdefault("show_single_series_label", True)
                updated.setdefault("series_label_offset_fraction", 0.018)
                updated.setdefault("series_label_vertical_align", "bottom")
                compact("y", "single_spectrum_y_axis_compacted")
                autofixes.append("single_spectrum_raw_y_scale")
            elif len(series) > 1:
                # Stacking is a presentation transform, not the measured
                # quantity. Keep the scientific axis name unchanged instead
                # of appending implementation language such as "(offset)".
                if "transmittance" in y_label.casefold():
                    updated["y_label_override"] = "Transmittance (%)"
                elif "absorbance" in y_label.casefold():
                    updated["y_label_override"] = "Absorbance"
        if label_mode in {"inline", "edge", "auto"} and (
            len(series) > 1 or updated.get("show_single_series_label") is True
        ):
            updated.setdefault("series_label_offset_fraction", 0.018)
            updated.setdefault("series_label_vertical_align", "bottom")
            autofixes.append("direct_label_offset")
        if autofixes:
            updated["_autofixes_applied"] = sorted(set(autofixes))
        return updated
    if template_id in CATEGORICAL_TEMPLATE_IDS:
        from sciplot_core.studio_render.source_group_series import source_group_key_visible

        if source_group_key_visible(series, axis_info.get("source_bindings"), updated, request=request):
            placement = _auto_inside_legend_placement(series, updated, template_id=template_id)
            updated, placement = _reserve_vertical_legend_clearance(updated, request=request,
                series=series, template_id=template_id, placement=placement, source_bindings=axis_info.get("source_bindings"))
            updated["_legend_placement_diagnostics"] = placement
            updated["legend_position"] = str(placement["position"])
            updated["legend_horz_position"] = updated["legend_vert_position"] = "manual"
            updated["legend_horz_manual"], updated["legend_vert_manual"] = manual_anchor_fraction(placement)
        if (
            template_id == "bar"
            and _axis_scale(updated, "y") == "linear"
            and not {"y_min", "y_max", "y_ticks"} & explicit_options.keys()
        ):
            bar_axis = _categorical_bar_axis_defaults(series)
            if bar_axis is not None:
                updated.update(bar_axis)
                autofixes.append("categorical_bar_mean_and_error_headroom")
        from sciplot_core.studio_render.segmented_legend_clearance import ordinary_grouped_summary, segmented_legend_placement

        if ordinary_grouped_summary(request, template_id=template_id):
            placement = segmented_legend_placement(series, updated, request=request, template_id=template_id,
                source_bindings=axis_info.get("source_bindings"))
            updated, placement = _reserve_vertical_legend_clearance(updated, request=request,
                series=series, template_id=template_id, placement=placement, source_bindings=axis_info.get("source_bindings"))
            updated["_legend_placement_diagnostics"] = placement
            if "axis_reserve" in placement:
                autofixes.append("segmented_summary_legend_axis_reserve_top")
        if autofixes:
            updated["_autofixes_applied"] = sorted(set(autofixes))
        return updated

    if legend_position in {"", "auto"} and label_mode in {"", "auto", "legend"}:
        if _legend_is_dense(series) and "size" not in explicit_options:
            updated["size"] = _wide_size_for_dense_legend(series)
            autofixes.append("legend_auto_widened_inside")
        if "categorical_binding" in request:
            from sciplot_core.studio_render.categorical_legend import categorical_legend_placement

            placement = categorical_legend_placement(series, updated, request=request, template_id=template_id)
        else:
            placement = curve_legend_placement(series, updated, template_id=template_id,
                factor_labels=not axis_info.get("source_bindings"))
        updated, placement = _reserve_vertical_legend_clearance(
            updated,
            request=request,
            series=series,
            template_id=template_id,
            placement=placement,
        )
        position = str(placement["position"])
        updated["legend_position"] = position
        updated["series_label_mode"] = "legend"
        updated["_legend_placement_diagnostics"] = placement
        if isinstance(placement.get("axis_reserve"), dict):
            autofixes.append(
                f"legend_axis_reserve_{placement['axis_reserve']['side']}"
            )
        updated["legend_horz_position"] = "manual"
        updated["legend_vert_position"] = "manual"
        updated["legend_horz_manual"], updated["legend_vert_manual"] = manual_anchor_fraction(placement)
        placement["manual_anchor_fraction"] = {
            "x": round(float(updated["legend_horz_manual"]), 6),
            "y": round(float(updated["legend_vert_manual"]), 6),
        }
        autofixes.append("legend_corner_edge_reclaimed")
        autofixes.append(f"legend_auto_{position}")
    elif ("categorical_binding" in request and template_id == "point_line"
          and legend_position in {"upper_left", "upper_right", "lower_left", "lower_right"}
          and label_mode in {"", "auto", "legend"}):
        from sciplot_core.studio_render.categorical_legend import categorical_legend_placement

        placement = categorical_legend_placement(
            series, updated, request=request, template_id=template_id, position=legend_position)
        updated, placement = _reserve_vertical_legend_clearance(updated, request=request,
            series=series, template_id=template_id, placement=placement)
        updated["_legend_placement_diagnostics"] = placement
        if isinstance(placement.get("axis_reserve"), dict):
            autofixes.append(f"legend_axis_reserve_{placement['axis_reserve']['side']}")

    if autofixes:
        updated["_autofixes_applied"] = sorted(set(autofixes))
    return updated
