"""Numeric ordinary-axis projection shared by current-view creation and updates."""

import math

from sciplot_core.policy.frame_export import LOG_LABEL_CAPACITY


CURRENT_VIEW_V3 = "current_view_v3"
CURRENT_VIEW_VERSIONS = (CURRENT_VIEW_V3,)


def nonnegative_minimum(values: list[float]) -> float | None:
    """An automatic zero baseline is applicable only to observed nonnegative coordinates."""
    return 0.0 if values and min(values) >= 0.0 else None


def linear_ticks(domain: list[float]) -> list[float]:
    low, high = domain
    magnitude = 10 ** math.floor(math.log10((high - low) / 5))
    step = min(
        (item * magnitude for item in (1, 2, 2.5, 5, 10)),
        key=lambda delta: abs((high - low) / delta - 5),
    )
    first = math.ceil(low / step) * step
    return [first + index * step for index in range(12) if first + index * step <= high]


def numeric_axis(
    values: list[float],
    *,
    transform: str,
    dimension: str,
    minimum: float | None = None,
    maximum: float | None = None,
    padding: list[float] | None = None,
) -> tuple[list[float], list[float]]:
    """Project explicit endpoints or ordinary defaults; never remove an observation."""
    if not values or any(not math.isfinite(value) for value in values):
        raise ValueError("An axis requires finite drawable coordinates.")
    if transform == "linear":
        low, high = min(values), max(values)
        # Leave room for the first and last glyph even if an observation is at zero.
        span = (high - low) or abs(high) or 1.0
        left, right = padding or (0.05, 0.05)
        automatic = [low - span * left, high + span * right]
    elif transform == "log":
        if any(value <= 0 for value in values):
            raise ValueError("Logarithmic drawable coordinates must be positive.")
        from sciplot_core.policy.axis_defaults import log_domain

        automatic = log_domain(values, dimension, padding)
    else:
        raise ValueError("Only linear and log current-view transforms are supported.")
    domain = [
        float(automatic[0] if minimum is None else minimum),
        float(automatic[1] if maximum is None else maximum),
    ]
    if (
        not all(math.isfinite(value) for value in domain)
        or not domain[0] < domain[1]
        or transform == "log"
        and domain[0] <= 0
    ):
        raise ValueError(
            "The current endpoint rules do not produce a finite increasing domain."
        )
    if transform == "linear":
        ticks = linear_ticks(domain)
    else:
        from sciplot_core.policy.axis_defaults import anchored_log_decade_ticks

        decades = anchored_log_decade_ticks(values)
        ticks = [value for value in decades if domain[0] <= value <= domain[1]]
        if len(ticks) < 2:
            # A narrow window may contain no full decade. Label its own
            # rounded ends without stretching the data or changing the window.
            ticks = list(domain)
        elif len(ticks) > LOG_LABEL_CAPACITY[dimension]:
            stride = math.ceil((len(ticks) - 1) / (LOG_LABEL_CAPACITY[dimension] - 1))
            ticks = ticks[::stride]
    return domain, ticks
