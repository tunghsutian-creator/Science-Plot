"""Numeric ordinary-axis projection shared by current-view creation and updates."""

import math

from sciplot_core.policy.frame_export import LOG_LABEL_CAPACITY


CURRENT_VIEW_V3 = "current_view_v3"
CURRENT_VIEW_VERSIONS = (CURRENT_VIEW_V3,)


def nonnegative_minimum(values: list[float]) -> float | None:
    """An automatic zero baseline is applicable only to observed nonnegative coordinates."""
    return 0.0 if values and min(values) >= 0.0 else None


def _linear_step(low: float, high: float) -> float:
    magnitude = 10 ** math.floor(math.log10((high - low) / 5))
    return min(
        (item * magnitude for item in (1, 2, 2.5, 5, 10)),
        key=lambda delta: abs((high - low) / delta - 5),
    )


def linear_ticks(domain: list[float]) -> list[float]:
    low, high = domain
    step = _linear_step(low, high)
    eps = step * 1e-9
    first = math.ceil((low - eps) / step) * step
    digits = max(0, 4 - math.floor(math.log10(step)))
    ticks = []
    for index in range(12):
        value = first + index * step
        if first - eps <= value <= high + eps:
            tick = min(high, max(low, round(value, digits))) or 0.0
            if not ticks or tick > ticks[-1]:
                ticks.append(tick)
    return ticks


def publication_bounds(low, high, profile, rows, height, minimum, unified):
    """Reserve a fraction of the final plotting height, including any in-frame key."""
    span = (high - low) or abs(high) or 1.0
    margin = {"box": 0.12, "phase": 0.16, "category": 0.12, "bar": 0.12}.get(
        profile, 0.075
    )
    bottom = 0 if minimum is not None else margin
    top = max(margin, min(0.55, (1.55 + rows * 3.55) / height)) if rows else margin
    if unified:
        if profile == "overview":
            bottom, top = 0.065, 0.34
        elif profile == "curve":
            bottom = 0 if minimum is not None else 0.10
            top = 0.10
        if rows:
            # Two margins, the axis stroke and the complete legend row boxes.
            top = max(top, min(0.55, (4.15 + 3.08 * rows) / height))
    if minimum is not None and high > minimum:
        span = high - minimum
    room = span / (1 - bottom - top)
    a, b = low - bottom * room, high + top * room
    if unified and profile == "bar" and minimum == 0 and high > 0:
        quantum = _linear_step(0, b) / 4
        return [0, float(f"{math.ceil(b / quantum - 1e-9) * quantum:.12g}")], None
    if profile == "bar" and minimum == 0 and high > 0:
        # Choose both the step and the upper bound so the last tick lands on the frame.
        unit = 10 ** math.floor(math.log10(b / 5))
        options = [
            (n * step * unit, n)
            for n in range(3, 8)
            for step in (
                0.8,
                1,
                1.25,
                1.5,
                2,
                2.5,
                3,
                4,
                5,
                6,
                7.5,
                8,
                10,
                12,
                12.5,
                15,
            )
            if n * step * unit >= b * (0.98 if rows else 1 - 1e-10)
        ]
        end, count = min(
            options, key=lambda item: abs(item[0] / b - 1) + 0.018 * abs(item[1] - 5)
        )
        return [0, end], [float(f"{end * i / count:.12g}") for i in range(count + 1)]
    step = _linear_step(a, b)
    quantum = step / 5

    def snap(value, sign):
        v = sign * value
        major = math.ceil(v / step - 1e-10) * step
        rounded = (
            major
            if major - v <= room * 0.043
            else math.ceil(v / quantum - 1e-10) * quantum
        )
        return float(f"{sign * rounded:.14g}")

    return [snap(a, -1), snap(b, 1)], None


def numeric_axis(
    values: list[float],
    *,
    transform: str,
    dimension: str,
    minimum: float | None = None,
    maximum: float | None = None,
    padding: list[float] | None = None,
    profile=None,
    rows=0,
    height=40,
    unified=True,
) -> tuple[list[float], list[float]]:
    """Project explicit endpoints or ordinary defaults; never remove an observation."""
    if not values or any(not math.isfinite(value) for value in values):
        raise ValueError("An axis requires finite drawable coordinates.")
    aligned = None
    if transform == "linear":
        low, high = min(values), max(values)
        # Leave room for the first and last glyph even if an observation is at zero.
        span = (high - low) or abs(high) or 1.0
        if profile and padding is None and maximum is None:
            automatic, aligned = publication_bounds(
                low, high, profile, rows, height, minimum, unified
            )
        else:
            left, right = padding or (0.05, 0.05)
            automatic = [low - span * left, high + span * right]
    elif transform == "log":
        if any(value <= 0 for value in values):
            raise ValueError("Logarithmic drawable coordinates must be positive.")
        from sciplot_core.policy.axis_defaults import log_domain

        if profile == "category" and padding is None:
            # A connected categorical series has few points and often a top key.
            padding = (0.16, 0.20 if rows else 0.16)
        automatic = log_domain(
            values, dimension, padding, compact=bool(profile), unified=unified
        )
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
        ticks = aligned or linear_ticks(domain)
        if unified and profile == "phase" and 30 <= domain[1] - domain[0] <= 115:
            ticks = list(
                range(
                    math.ceil(domain[0] / 15) * 15,
                    math.floor(domain[1] / 15) * 15 + 1,
                    15,
                )
            )
    else:
        ticks = _log_ticks(domain, domain, dimension)
        if (
            unified
            and dimension == "y"
            and len(ticks) == 2
            and 1.25 <= math.log10(domain[1] / domain[0]) <= 2.55
        ):
            ticks = sorted(
                set(ticks)
                | {
                    5 * 10.0**i
                    for i in range(
                        math.floor(math.log10(domain[0])),
                        math.ceil(math.log10(domain[1])),
                    )
                    if domain[0] <= 5 * 10.0**i <= domain[1]
                }
            )
    return domain, ticks


def _log_ticks(domain, anchors, dimension, *, keep_last=True):
    from sciplot_core.policy.axis_defaults import anchored_log_decade_ticks

    decades = anchored_log_decade_ticks(anchors)
    ticks = [value for value in decades if domain[0] <= value <= domain[1]]
    if len(ticks) < 2:
        # A narrow window may contain no full decade. Label its own
        # ends without stretching the data or changing the window.
        return list(domain)
    if len(ticks) > LOG_LABEL_CAPACITY[dimension]:
        stride = math.ceil((len(ticks) - 1) / (LOG_LABEL_CAPACITY[dimension] - 1))
        return [*ticks[:-1:stride], ticks[-1]] if keep_last else ticks[::stride]
    return ticks


def previous_auto_ticks(domain, values, scale):
    """Exact replay for verifying a previously sealed figure. Never used to author ticks."""
    if scale["transform"] == "log":
        return _log_ticks(domain, values, scale["dimension"], keep_last=False)
    low, high = domain
    step = _linear_step(low, high)
    first = math.ceil(low / step) * step
    return [first + i * step for i in range(12) if first + i * step <= high]
