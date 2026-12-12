"""Build the categorical contract for replicate distributions."""

from __future__ import annotations

import math
from typing import Any
from sciplot_core.policy.current_categorical_geometry import CATEGORICAL_BOX_FILL_FRACTION, categorical_bar_slot_scale
from sciplot_core.policy import DEFAULT_PALETTE_PRESET, UNIFIED_LINE_WIDTH_PT, UNIFIED_MARKER_SIZE_PT
from sciplot_core.policy.categorical import (
    CATEGORICAL_BAR_FILL_TRANSPARENCY,
    CATEGORICAL_BAR_LINE_WIDTH_PT,
    CATEGORICAL_BOX_FILL_TRANSPARENCY,
    CATEGORICAL_BOX_LINE_WIDTH_PT,
    CATEGORICAL_ERROR_CAP_TO_BAR_RATIO,
    CATEGORICAL_GROUPED_BAR_WIDTH_FRACTION,
    DEFAULT_CATEGORICAL_SUMMARY,
    MIN_BOX_REPLICATES,
    categorical_box_native_fill_scale,
    categorical_component_fill_color,
    categorical_fill_color,
    categorical_keyline_color,
)
from sciplot_core.policy.render_options import normalize_categorical_summary
from sciplot_core.studio_render.models import (
    StudioPreparationBlocked,
    StudioSeries,
)
from sciplot_core.studio_render.categorical_values import (
    _mean_and_sample_sd,
)
from sciplot_core.studio_render.categorical_groups import (
    _grouped_bar_identity,
    source_group_width_fraction,
)
from sciplot_core.studio_render.template_resolution import (
    _quantile,
)


def _replicate_distribution_contract(
    series: list[StudioSeries],
    *,
    template_id: str,
    render_options: dict[str, Any],
    source_bindings: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    categorical = [
        item
        for item in series
        if item.presentation_kind
        in {"categorical_replicates", "categorical_grouped_replicates"}
    ]
    if not categorical:
        return None
    grouped_bar = any(
        item.presentation_kind == "categorical_grouped_replicates"
        for item in categorical
    )
    if grouped_bar and (
        template_id != "bar"
        or any(
            item.presentation_kind != "categorical_grouped_replicates"
            for item in categorical
        )
    ):
        raise StudioPreparationBlocked(
            "grouped_replicates_require_bar",
            "Grouped categorical replicates are supported only by the bar template.",
        )
    grouped_condition_labels: list[str] = []
    if grouped_bar:
        for item in categorical:
            condition = source_bindings[item.x_name]["condition"] if source_bindings else _grouped_bar_identity(item.label)[1]
            if condition not in grouped_condition_labels:
                grouped_condition_labels.append(condition)
    summary_statistic = normalize_categorical_summary(
        render_options.get("summary_statistic") or DEFAULT_CATEGORICAL_SUMMARY
    )
    raw_only = summary_statistic == "raw_only" and template_id in {"box", "box_strip"}
    box_fill_fraction = float(
        render_options.get(
            "_categorical_box_fill_fraction",
            CATEGORICAL_BOX_FILL_FRACTION,
        )
    )
    group_width = source_group_width_fraction(categorical, source_bindings) if source_bindings else None
    if group_width is not None:
        box_fill_fraction = min(box_fill_fraction, group_width)
    category_slot_width_mm = float(
        render_options.get("_categorical_slot_width_mm") or 0.0
    )
    box_width_mm = float(render_options.get("_categorical_box_width_mm") or 0.0)
    box_native_fill_scale = float(
        render_options.get("_categorical_box_native_fill_scale")
        or categorical_box_native_fill_scale(category_count=len(categorical))
    )
    marker_diameter_mm = 2.0 * UNIFIED_MARKER_SIZE_PT * 25.4 / 72.0
    groups: list[dict[str, Any]] = []
    for index, item in enumerate(categorical, start=1):
        binding = (source_bindings or {}).get(item.x_name)
        sample_label = binding["sample"] if binding else item.label
        condition_label: str | None = binding["condition"] if binding else None
        condition_index = 0
        if grouped_bar and not binding:
            sample_label, condition_label = _grouped_bar_identity(item.label)
        if grouped_bar:
            if condition_label is None:
                raise ValueError("A grouped bar requires its original condition fact.")
            condition_index = grouped_condition_labels.index(condition_label)
        values = [
            float(value) for value in item.y_values if math.isfinite(float(value))
        ]
        bar_statistics: dict[str, float | str | None] = {}
        if template_id == "bar":
            mean, error = _mean_and_sample_sd(values)
            bar_statistics = {
                "bar_mean": mean,
                "bar_error": error,
                "bar_error_statistic": "sd",
            }
        position = float(
            item.category_position if item.category_position is not None else index
        )
        eligible = (
            summary_statistic == "median_iqr" and len(values) >= MIN_BOX_REPLICATES
        )
        statistics: dict[str, Any] = {}
        if not raw_only:
            q1 = _quantile(values, 0.25)
            median = _quantile(values, 0.5)
            q3 = _quantile(values, 0.75)
            inside_iqr_count = sum(q1 <= value <= q3 for value in values)
            statistics = {
                "inside_iqr_count": inside_iqr_count,
                "inside_iqr_fraction": inside_iqr_count / len(values),
                "descriptive_statistics": {"minimum": min(values), "q1": q1,
                                           "median": median, "q3": q3, "maximum": max(values)},
            }
        raw_point_half_spread = max(
            (
                abs(float(value) - position)
                for value in item.x_values
                if math.isfinite(float(value))
            ),
            default=0.0,
        )
        raw_point_band_fraction = 2.0 * raw_point_half_spread
        groups.append(
            {
                "label": item.label,
                **({"source_binding": dict(binding)} if binding else {}),
                "sample_label": sample_label,
                "condition_label": condition_label,
                "condition_index": condition_index,
                "color": item.color,
                "fill_color": (
                    item.color
                    if template_id == "bar" and "line.color" in item.encoding_provenance.request_bound_fields
                    else categorical_component_fill_color(
                        item.color,
                        component_index=(
                            len(grouped_condition_labels) - 1 - condition_index if grouped_bar else 1
                        ),
                        component_count=len(grouped_condition_labels) if grouped_bar else 2,
                    )
                    if template_id == "bar"
                    else categorical_fill_color(item.color)
                ),
                "keyline_color": categorical_keyline_color(item.color),
                "position": position,
                "y_name": item.y_name,
                "raw_values": values,
                "replicate_count": len(values),
                "raw_point_half_spread": raw_point_half_spread,
                "raw_point_band_fraction": raw_point_band_fraction,
                "raw_point_band_width_mm": (
                    raw_point_band_fraction * category_slot_width_mm
                ),
                "raw_point_box_width_ratio": (
                    raw_point_band_fraction / box_fill_fraction
                    if box_fill_fraction > 0.0
                    else 0.0
                ),
                "raw_points_within_box_width": (
                    raw_point_half_spread <= box_fill_fraction * 0.5 + 1e-12
                ),
                "raw_marker_glyphs_within_box_width": (
                    raw_point_band_fraction * category_slot_width_mm
                    + marker_diameter_mm
                    <= box_width_mm + 1e-12
                ),
                **statistics,
                "boxplot_eligible": eligible,
                "summary_status": (
                    "bar_error"
                    if template_id == "bar"
                    else "boxplot"
                    if eligible
                    else "raw_only"
                    if summary_statistic == "raw_only"
                    else "insufficient_replicates"
                ),
                **bar_statistics,
                "raw_points_visible": (
                    template_id == "box_strip"
                    or summary_statistic == "raw_only"
                    or len(values) < MIN_BOX_REPLICATES
                ),
            }
        )
    categories = {
        group["source_binding"]["category"] if source_bindings else group["sample_label"]
        for group in groups
    }
    bar_width = group_width if group_width is not None else (
        CATEGORICAL_GROUPED_BAR_WIDTH_FRACTION / max(len(grouped_condition_labels) - 1, 1)
    )
    bar_width *= categorical_bar_slot_scale(len(categories))
    if template_id == "bar" and not grouped_bar and group_width is None:
        lower, upper = render_options.get("x_min"), render_options.get("x_max")
        if lower is not None and upper is not None:
            # Trim outer whitespace without widening the bars when the category axis is cropped.
            bar_width *= min(1.0, (float(upper) - float(lower)) / len(categories))
    return {
        "kind": "sciplot_categorical_replicate_contract",
        "version": 2,
        "presentation_kind": (
            "raw_points"
            if raw_only
            else "grouped_bar_error"
            if grouped_bar
            else "bar_error"
            if template_id == "bar"
            else "box_strip"
            if template_id == "box_strip"
            else "box"
        ),
        "summary_statistic": "arithmetic_mean" if template_id == "bar" else summary_statistic,
        "minimum_box_replicates": MIN_BOX_REPLICATES,
        "summary_calculation": "none" if raw_only else "template_statistics",
        "quartile_method": None if raw_only else "linear_interpolation_at_(n_minus_1)_times_p",
        "box_definition": None if raw_only else "q1_to_q3_middle_50_percent_interval",
        "box_whisker_mode": None if raw_only else "1.5IQR",
        "mean_marker_visible": False,
        **({"bar_error_statistic": "sd"} if template_id == "bar" else {}),
        "condition_labels": grouped_condition_labels,
        "condition_count": len(grouped_condition_labels),
        "sample_color_binding": ("categorical_root_by_sample" if grouped_bar else None),
        "condition_tone_binding": (
            "ordered_opaque_lightness_within_sample" if grouped_bar else None
        ),
        "native_veusz_boxplot": summary_statistic == "median_iqr"
        and template_id != "bar"
        and any(group["boxplot_eligible"] for group in groups),
        "raw_values_preserved": True,
        "raw_replicate_count": sum(group["replicate_count"] for group in groups),
        "visual_style": {
            "palette_policy": (
                "sample_roots_with_condition_tones"
                if grouped_bar
                else "light_sample_tones" if template_id == "bar" else "relaxed_multi_category"
            ),
            "palette_preset": str(
                render_options.get("palette_preset") or DEFAULT_PALETTE_PRESET
            ),
            "box_fill_mode": "series_color",
            "box_fill_transparency": CATEGORICAL_BOX_FILL_TRANSPARENCY,
            "box_fill_fraction": box_fill_fraction,
            "box_native_fill_scale": box_native_fill_scale,
            "box_width_policy": "fixed_fraction_of_category_slot",
            "category_count": len(categories),
            "category_slot_width_mm": category_slot_width_mm,
            "box_width_mm": box_width_mm,
            "raw_marker_diameter_mm": marker_diameter_mm,
            "raw_point_band_policy": (
                "min(box_ratio_log2_replicates,box_width_minus_one_marker_diameter)"
            ),
            "raw_point_position_policy": "stable_hash_shuffled_even_slots",
            "raw_point_layout": str(
                render_options.get("_categorical_raw_point_layout") or "fixed"
            ),
            "box_line_mode": str(render_options.get("box_line_mode") or "series_color"),
            "raw_point_color_mode": "series_color",
            "raw_point_alpha": float(render_options.get("marker_alpha", 0.80)),
            "box_line_width_pt": CATEGORICAL_BOX_LINE_WIDTH_PT,
            "bar_width_fraction": bar_width,
            "bar_outline_visible": False,
            "native_barfill": 1.0 if grouped_bar else bar_width,
            "bar_fill_transparency": CATEGORICAL_BAR_FILL_TRANSPARENCY,
            "bar_line_width_pt": CATEGORICAL_BAR_LINE_WIDTH_PT,
            "error_cap_to_bar_ratio": CATEGORICAL_ERROR_CAP_TO_BAR_RATIO,
            "error_line_width_pt": UNIFIED_LINE_WIDTH_PT,
        },
        "groups": groups,
        "insufficient_replicate_groups": [
            group["label"]
            for group in groups
            if group["summary_status"] == "insufficient_replicates"
        ],
    }
