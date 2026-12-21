"""Policies for automatic, data-dependent bounds and ticks."""

from collections.abc import Iterable
import math

from .frame_export import LOG_NEAR_DECADE_RATIO


# Padding fractions are measured in decades. Round outward, keeping the
# collected range independent of the response quantity and the input units.
LOG_PADDING = {"x": (0.05, 0.08), "y": (0.06, 0.12)}


def log_domain(
    values: list[float],
    dimension: str,
    padding: list[float] | None = None,
    *,
    compact=True,
    unified=True,
) -> list[float]:
    left, right = padding or LOG_PADDING[dimension]
    low, high = math.log10(min(values)), math.log10(max(values))
    span = high - low
    lo = low - (span * left if span else 0.08)
    hi = high + (span * right if span else 0.08)

    compact = compact and dimension == "y"
    if compact and padding is None and span:
        delta = span * 0.085 if unified else min(0.18, span * 0.08)
        lo, hi = low - delta, high + delta

    # Explicit fractions are exact in log space; house rounding is automatic only.
    if padding is not None and span:
        return [10**lo, 10**hi]

    def snap(value: float, upper: bool) -> float:
        power = math.floor(value)
        mantissa = 10 ** (value - power)
        factors = (1, 2, 5, 10) if not compact else (1, 1.25, 1.6, 2, 2.5, 3.2, 4, 5, 6.25, 8, 10)
        f = (
            next(x for x in factors if x >= mantissa)
            if upper
            else max(x for x in factors if x <= mantissa)
        )
        return float(f"{f}e{power}")

    return [snap(lo, False), snap(hi, True)]


def anchored_log_decade_ticks(values: Iterable[object]) -> tuple[float, ...]:
    """Return labeled decades that visibly bracket positive log-scale data."""

    positive: list[float] = []
    for value in values:
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number) and number > 0:
            positive.append(number)
    if not positive:
        return ()
    minimum = min(positive)
    maximum = max(positive)
    lower_exponent = math.floor(math.log10(minimum))
    lower_decade = 10.0**lower_exponent
    if minimum / lower_decade > 5.0:
        lower_exponent += 1
    upper_exponent = math.ceil(math.log10(maximum))
    if upper_exponent > lower_exponent:
        preceding_decade = 10.0 ** (upper_exponent - 1)
        if maximum / preceding_decade <= LOG_NEAR_DECADE_RATIO:
            upper_exponent -= 1
    ticks = [10.0**exponent for exponent in range(lower_exponent, upper_exponent + 1)]
    if len(ticks) == 1 and maximum > minimum:
        only = ticks[0]
        ticks = [only / 10.0, only] if only >= maximum else [only, only * 10.0]
    return tuple(ticks)
