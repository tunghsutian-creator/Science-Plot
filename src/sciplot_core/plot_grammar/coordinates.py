"""Map raw measurements into a physical simplex or disk. No statistical normalization."""

from math import isfinite, radians


def direction(degrees, options):
    sign = -1 if options.get("clockwise", False) else 1
    return radians(options.get("origin_deg", 0) + sign * degrees)


def triangular(a, b, c):
    total = a + b + c
    if min(a, b, c) < 0 or total <= 0 or not isfinite(total):
        raise ValueError("A ternary point needs nonnegative components with a positive finite sum.")
    return (b + 0.5 * c) / total, c / total
