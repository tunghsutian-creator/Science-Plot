"""Compute categorical bar axis defaults from group means and errors."""

from __future__ import annotations

import math
from typing import Any
from sciplot_core.policy.categorical import (
    CATEGORICAL_BAR_MAX_ERROR_FRACTION,
    CATEGORICAL_BAR_TARGET_MEAN_FRACTION,
    CATEGORICAL_STACK_TARGET_TOTAL_FRACTION,
)
from sciplot_core.studio_render.axis_projection import compact_linear_axis

from sciplot_core.studio_render.models import StudioSeries

from sciplot_core.studio_render.categorical_values import (
    _mean_and_sample_sd,
)


def _categorical_bar_axis_defaults(
    series: list[StudioSeries],
) -> dict[str, Any] | None:
    """Give positive bar charts enough headroom for both means and SD bars."""

    component_stacks = [
        item for item in series if item.presentation_kind == "categorical_components"
    ]
    if component_stacks:
        totals: list[float] = []
        for item in component_stacks:
            values = [
                float(value) for value in item.y_values if math.isfinite(float(value))
            ]
            if len(values) != len(item.y_values) or not values or min(values) < 0.0:
                return None
            totals.append(math.fsum(values))
        compact_axis = compact_linear_axis(
            (
                0.0,
                max(totals) / CATEGORICAL_STACK_TARGET_TOTAL_FRACTION,
            ),
            padding_fraction=0.0,
        )
        if compact_axis is None:
            return None
        _axis_min, axis_max, axis_ticks = compact_axis
        return {
            "y_min": 0.0,
            "y_max": float(axis_max),
            "y_ticks": list(axis_ticks),
        }

    groups: list[tuple[float, float | None]] = []
    for item in series:
        if item.presentation_kind != "categorical_replicates":
            continue
        values = [
            float(value) for value in item.y_values if math.isfinite(float(value))
        ]
        if not values or min(values) < 0.0:
            return None
        mean, error = _mean_and_sample_sd(values)
        groups.append((mean, error))
    if not groups:
        return None
    required_upper = max(
        max(mean for mean, _error in groups) / CATEGORICAL_BAR_TARGET_MEAN_FRACTION,
        max(mean if error is None else mean + error for mean, error in groups)
        / CATEGORICAL_BAR_MAX_ERROR_FRACTION,
    )
    compact_axis = compact_linear_axis((0.0, required_upper), padding_fraction=0.0)
    if compact_axis is None:
        return None
    _axis_min, axis_max, axis_ticks = compact_axis
    return {"y_min": 0.0, "y_max": float(axis_max), "y_ticks": list(axis_ticks)}
