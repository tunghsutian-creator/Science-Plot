"""Apply existing axis policies in display units without an absolute zero tolerance."""
from collections.abc import Iterable
from typing import Any
import math

from sciplot_core.policy.axis_defaults import compact_linear_axis as _compact_linear_axis
from sciplot_core.policy.frame_export import DEFAULT_LINEAR_AXIS_PADDING_FRACTION, DEFAULT_LINEAR_TARGET_MAJOR_TICKS


_SMALL_MAGNITUDE = 1e-6


def tiny_coordinates(values: Iterable[float]) -> list[float]:
    """Stop on the first ordinary value instead of materializing every series."""
    small = []
    for value in values:
        if abs(value) >= _SMALL_MAGNITUDE:
            return []
        small.append(value)
    return small if any(small) else []


def _working_unit(values: list[float]) -> float:
    """Keep tiny nonzero ranges away from the legacy absolute tolerance and 12-place rounding."""
    peak = max(map(abs, values), default=0.0)
    if not 0 < peak < _SMALL_MAGNITUDE:
        return 1.0
    return 10.0 ** max(-308, math.floor(math.log10(peak)))


def compact_linear_axis(
    values: Iterable[Any], *, target_major_ticks: int = DEFAULT_LINEAR_TARGET_MAJOR_TICKS,
    padding_fraction: float = DEFAULT_LINEAR_AXIS_PADDING_FRACTION,
) -> tuple[float, float, tuple[float, ...]] | None:
    finite: list[float] = []
    for value in values:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            finite.append(number)
    unit = _working_unit(finite)
    result = _compact_linear_axis((value / unit for value in finite), target_major_ticks=target_major_ticks,
                                  padding_fraction=padding_fraction)
    if result is None or unit == 1.0:
        return result
    low, high, ticks = result
    return low * unit, high * unit, tuple(tick * unit for tick in ticks)


def log_domain(values: list[float], dimension: str, *, legacy: bool = False) -> list[float]:
    """Retain the sealed log-space padding and 1/2/5 bounds across decades."""
    from sciplot_core.studio_render.axis_limits import compute_axis_limits

    unit = 1.0 if legacy else _working_unit(values)
    scaled = [value / unit for value in values]
    limits = compute_axis_limits([scaled], kind="line", x_values=[scaled], xscale="log", yscale="log")
    return [value * unit for value in (limits.xlim if dimension == "x" else limits.ylim)]
