"""Apply baseline, stacking, and template-specific series transformations."""

from __future__ import annotations

import math
import sys



def _finite_values(values: tuple[float, ...]) -> list[float]:
    return [float(value) for value in values if math.isfinite(value)]


def _quantile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return float(ordered[lower])
    weight = position - lower
    return float(ordered[lower] * (1.0 - weight) + ordered[upper] * weight)


def _robust_peak_height(values: list[float]) -> float:
    if not values:
        return 1.0
    span = _quantile(values, 0.99) - _quantile(values, 0.01)
    if math.isclose(span, 0.0):
        span = max(values) - min(values)
    if math.isclose(span, 0.0):
        span = max(abs(max(values)), 1.0) * 0.15
    return max(float(span), sys.float_info.epsilon)


def _nice_ceiling(value: float) -> float:
    if not math.isfinite(value) or value <= 0.0:
        return 1.0
    exponent = math.floor(math.log10(value))
    base = 10.0**exponent
    for multiplier in (1.0, 2.0, 5.0, 10.0):
        candidate = multiplier * base
        if candidate >= value - 1e-12:
            return float(candidate)
    return float(10.0 * base)


def stack_display_responses(
    responses: list[tuple[float, ...]],
) -> list[tuple[float, ...]]:
    """Numeric display projection, without source or style mutation."""
    if len(responses) <= 1:
        return responses

    prepared: list[tuple[float, ...]] = []
    peak_heights: list[float] = []
    lower_guards: list[float] = []
    for response in responses:
        finite = _finite_values(response)
        q01 = _quantile(finite, 0.01) if finite else 0.0
        shifted = tuple(
            y_value - q01 if math.isfinite(y_value) else y_value
            for y_value in response
        )
        shifted_finite = _finite_values(shifted)
        lower_guards.append(max(0.0, -min(shifted_finite)) if shifted_finite else 0.0)
        peak = _robust_peak_height(finite)
        prepared.append(shifted)
        peak_heights.append(peak)

    peak = max(max(peak_heights), sys.float_info.epsilon)
    series_count = len(responses)
    min_gap = 0.25 * peak
    padding = 0.10 * peak
    lower_guard = max(lower_guards) if lower_guards else 0.0
    required_span = (
        series_count * peak
        + (series_count - 1) * min_gap
        + 2.0 * padding
        + lower_guard
    )
    y_span = _nice_ceiling(required_span)
    gap = (y_span - series_count * peak - 2.0 * padding - lower_guard) / max(
        series_count - 1, 1
    )
    step = peak + max(gap, min_gap)
    floor = padding + lower_guard

    stacked: list[tuple[float, ...]] = []
    for index, shifted in enumerate(prepared):
        offset = floor + index * step
        stacked.append(tuple(y_value + offset for y_value in shifted))
    return stacked
