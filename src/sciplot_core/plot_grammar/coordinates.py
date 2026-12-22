"""Map raw measurements into a physical simplex or disk. No statistical normalization."""

from math import cos, sin, isfinite, radians
from .domain_values import linear_ticks


def direction(degrees, options):
    sign = -1 if options.get("clockwise", False) else 1
    return radians(options.get("origin_deg", 0) + sign * degrees)


def triangular(a, b, c):
    total = a + b + c
    if min(a, b, c) < 0 or total <= 0 or not isfinite(total):
        raise ValueError("A ternary point needs nonnegative components with a positive finite sum.")
    return (b + 0.5 * c) / total, c / total


def projected(data, plan):
    out = {}
    polar = plan["coordinate"] == "polar"
    if polar:
        opt = plan["polar"]
        bound = {ds["columns"]["x"]["unit"] for ds in data.values()}
        if len(bound) != 1 or not bound <= {"", "rad", "°"}:
            raise ValueError("Use a consistent angular unit in degrees or radians.")
        unit = bound.pop()
        angle_unit = opt.get("unit", "rad" if unit == "rad" else "deg")
        if unit and (unit == "rad") != (angle_unit == "rad"):
            raise ValueError("Polar angle unit disagrees with the measurement column.")
        peak = max(max(ds["columns"]["y"]["values"]) for ds in data.values())
        radius = opt.get("radius")
        if radius is None:
            ticks = linear_ticks([0, peak]) if peak > 0 else []
            if len(ticks) < 2:
                raise ValueError("Give a positive radial extent.")
            step = ticks[1] - ticks[0]
            from math import ceil

            radius = ceil(peak / step) * step
        if not isfinite(radius) or radius <= 0 or peak > radius:
            raise ValueError("The polar radius must contain all observations.")
        plan["radius"] = radius
    for key, ds in data.items():
        cols = ds["columns"]
        X, Y = (cols[k]["values"] for k in "xy")
        if polar:
            if min(Y) < 0:
                raise ValueError("Negative radii are not supported.")
            from math import degrees

            angles = [direction(degrees(t) if angle_unit == "rad" else t, opt) for t in X]
            points = [
                (r * cos(t) / radius, r * sin(t) / radius) for t, r in zip(angles, Y, strict=True)
            ]
        else:
            if len({cols[k]["unit"] for k in ("x", "y", "c")}) != 1:
                raise ValueError("Ternary components need the same unit.")
            points = [
                triangular(a, b, c) for a, b, c in zip(X, Y, cols["c"]["values"], strict=True)
            ]
        display = {**cols}
        for i, k in enumerate("xy"):
            display[k] = dict(cols[k], values=[p[i] for p in points])
        out[key] = dict(ds, columns=display)
    return out
