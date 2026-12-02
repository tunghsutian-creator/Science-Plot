"""Descriptive summaries, shared by canonical evidence and native box geometry."""

from dataclasses import dataclass


def sample_quantile(ordered: list[float], p: float) -> float:
    """Linear interpolation at (n - 1) * p, matching the mechanical contract."""
    index = (len(ordered) - 1) * p
    low = int(index)
    fraction = index - low
    return ordered[low] * (1.0 - fraction) + ordered[min(low + 1, len(ordered) - 1)] * fraction


@dataclass(frozen=True)
class BoxSummary:
    minimum: float
    q1: float
    median: float
    q3: float
    maximum: float
    whisker_low: float
    whisker_high: float


def box_summary(values: list[float]) -> BoxSummary:
    ordered = sorted(values)
    q1, median, q3 = (sample_quantile(ordered, p) for p in (.25, .5, .75))
    twice = 1.5 * (q3 - q1)
    # Observations on either actual fence are not outliers. Veusz calculate=True
    # uses an exclusive upper bound, so the archive artist receives these values.
    within = [value for value in ordered if q1 - twice <= value <= q3 + twice]
    return BoxSummary(ordered[0], q1, median, q3, ordered[-1], within[0], within[-1])

