"""Angular partitions and radial coordinates. No binning of raw observations."""

from itertools import pairwise
from math import cos, degrees, isfinite, pi, sin, sqrt
from .coordinates import direction

EPS = 1e-9


def bounds(coord):
    """Extrema of a disk slice, including the centre and all enclosed cardinal rays."""
    t = direction(coord["start_deg"], coord)
    stop = direction(coord["start_deg"] + coord["span_deg"], coord)
    lo, hi = sorted([t, stop])
    rays = [lo, hi] + [
        i * pi / 2
        for i in range(int(lo * 2 / pi) - 1, int(hi * 2 / pi) + 2)
        if lo <= i * pi / 2 <= hi
    ]
    x = [0] + [cos(a) for a in rays]
    y = [0] + [sin(a) for a in rays]
    return tuple(round(v, 14) for v in (min(x), min(y), max(x), max(y)))


def radius(value, coord):
    base = coord["inner_radius"]
    ratio = value / coord["radius"]
    if coord["radial_scaling"] == "area":
        return sqrt(base * base + (1 - base * base) * ratio)
    return base + (1 - base) * ratio


def _bins(cols, coord):
    rad = coord["unit"] == "rad"
    unit = "rad" if rad else "°"
    for k in ("x", "theta_high", "sector_width", "y"):
        if k not in cols:
            continue
        col = cols[k]
        if any(v is None or not isfinite(v) for v in col["values"]):
            raise ValueError("Bind a finite value for every sector.")
        if k != "y" and col["unit"] not in ("", "°" if k == "sector_width" else unit):
            raise ValueError("Angular units differ from the declared polar coordinate.")
    if any(v < 0 for v in cols["y"]["values"]):
        raise ValueError("Sector responses must be nonnegative.")
    span = coord["span_deg"]
    start = coord["start_deg"]
    stop = start + span

    def angles(name):
        return [degrees(v) if rad else v for v in cols[name]["values"]]

    theta = angles("x")
    if "theta_high" in cols:
        pairs = list(zip(theta, angles("theta_high"), strict=True))
        if any(a < start - EPS or b > stop + EPS for a, b in pairs):
            raise ValueError("Sector edges fall outside the angular domain.")
    else:
        if any(t < start - EPS or t > stop + EPS for t in theta):
            raise ValueError("Sector centres fall outside the angular domain.")
        ordered = sorted(theta)
        gaps = [b - a for a, b in pairwise(ordered)]
        if span == 360:
            gaps.append(ordered[0] + 360 - ordered[-1])
        width = coord.get("width_deg", min(gaps, default=span))
        widths = cols["sector_width"]["values"] if "sector_width" in cols else [width] * len(theta)
        pairs = [(t - w / 2, t + w / 2) for t, w in zip(theta, widths, strict=True)]
    parts = []
    for a, b in pairs:
        if not EPS < b - a <= span + EPS or not isfinite(a + b):
            raise ValueError("Use positive sector widths within the angular span.")
        if span == 180 and (a < start - EPS or b > stop + EPS):
            raise ValueError("A sector crosses the half-circle boundary.")
        # A full disk permits a centred bin across its periodic seam.
        if a < start - EPS:
            parts.extend([(a + 360, stop), (start, b)])
        elif b > stop + EPS:
            parts.extend([(a, stop), (start, b - 360)])
        else:
            parts.append((a, b))
    if any(b > c + EPS for (_, b), (c, _) in pairwise(sorted(parts))):
        raise ValueError("Overlapping angular sectors.")
    return pairs


def partition(view, data, *, refresh=False):
    coord = view["coordinate"]
    layers = view["layers"]
    for layer in layers:
        marks = layer["marks"]
        if (
            len(marks) != 1
            or marks[0]["type"] != "line"
            or not 0 < marks[0]["style"].get("line_opacity", 0) <= 0.45
        ):
            raise ValueError("Use one non-opaque sector layer per condition.")
    bins = {}
    baselines = {}
    for layer in layers:
        key = layer["dataset_id"]
        cols = data[key]["columns"]
        pairs = _bins(cols, coord)
        if bins and pairs != next(iter(bins.values())):
            raise ValueError("Use the same ordered angular bins for every condition.")
        bins[key] = pairs
        baselines[key] = cols["y"]["values"]
    totals = [0.0] * len(next(iter(bins.values())))
    maximum = 0
    result = {}
    for rank, layer in enumerate(layers):
        key = layer["dataset_id"]
        result[key] = []
        for i, (interval, value) in enumerate(zip(bins[key], baselines[key], strict=True)):
            a, b = interval
            if coord["position"] == "stacked":
                low = totals[i]
                totals[i] += value
                high = totals[i]
            else:
                delta = (b - a) / len(layers)
                a, b = a + rank * delta, a + (rank + 1) * delta
                low, high = 0, value
            maximum = max(maximum, high)
            result[key].append((a, b, low, high))
    if coord["auto_radius"]:
        expected = maximum or 1
        if refresh:
            coord["radius"] = expected
        elif coord["radius"] != expected:
            raise ValueError("Incorrect automatic radial scale for the bound measurements.")
    if not isfinite(maximum) or maximum > coord["radius"] or coord["radius"] <= 0:
        raise ValueError("The radial domain must contain all sector responses.")
    return result


def positions(items, coord):
    x, y, u, v = bounds(coord)
    for a, b, _, high in items:
        t = direction((a + b) / 2, coord)
        r = radius(high, coord)
        yield 2 * (r * cos(t) - x) / (u - x) - 1, 2 * (r * sin(t) - y) / (v - y) - 1
