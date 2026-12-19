"""Display-only extent estimation for stacked curves."""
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
