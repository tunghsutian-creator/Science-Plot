"""Strict, unsmoothed extrema on the measured sequence, never a sorted trace."""

from collections.abc import Iterator, Sequence
import math
from typing import Any

METHOD = "strict_discrete_interior_extremum_v1"
POLARITIES = ("maximum", "minimum")


class PeakInputError(ValueError):
    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


def finite_coordinate(value: Any) -> bool:
    return isinstance(value, int | float) and math.isfinite(value)


def peak_bounds(window: Any, polarity: str) -> tuple[float, float]:
    if polarity not in POLARITIES:
        raise PeakInputError("invalid_peak_polarity", "Choose maximum or minimum.")
    if not isinstance(window, dict) or set(window) != {"min", "max", "unit"} or not isinstance(window["unit"], str):
        raise PeakInputError("invalid_peak_window", "Window needs min, max and unit.")
    low, high = window["min"], window["max"]
    try:
        valid = all(not isinstance(value, bool) and finite_coordinate(value) for value in (low, high))
    except OverflowError:
        valid = False
    if not valid or low >= high:
        raise PeakInputError("invalid_peak_window", "Window bounds must be finite and increasing.")
    return low, high


def observed_extrema(x: Sequence[Any], y: Sequence[Any], window: tuple[float, float],
                     polarity: str) -> Iterator[int]:
    """Keep observed adjacency and order; disqualify plateaus, gaps and ends."""
    if len(x) != len(y):
        raise PeakInputError("invalid_peak_data", "Paired curve lengths differ.")
    prior_x = None
    direction = 0
    consecutive = 0
    sign = 1 if polarity == "maximum" else -1
    low, high = window
    for index, (a, b) in enumerate(zip(x, y, strict=True)):
        if not (finite_coordinate(a) and finite_coordinate(b)):
            consecutive = 0
            continue
        if prior_x is not None:
            step = (a > prior_x) - (a < prior_x)
            if step == 0 or direction and step != direction:
                _reject_unordered(x, y, duplicate=step == 0)
            direction = step
        prior_x = a
        consecutive += 1
        if (consecutive >= 3 and low <= x[index - 1] <= high
                and sign * y[index - 1] > max(sign * y[index - 2], sign * b)):
            yield index - 1


def _reject_unordered(x: Sequence[Any], y: Sequence[Any], *, duplicate: bool) -> None:
    # Preserve the established duplicate diagnosis even on an already invalid
    # non-monotone curve (including a duplicate later in the sequence).
    if not duplicate:
        seen = set()
        for a, b in zip(x, y, strict=True):
            if finite_coordinate(a) and finite_coordinate(b):
                if a in seen:
                    duplicate = True
                    break
                seen.add(a)
    if duplicate:
        raise PeakInputError("ambiguous_anchor", "Duplicate x coordinates require an explicit scientific selection.")
    raise PeakInputError("invalid_peak_data", "Peak detection requires a monotonic observed x trace.")
