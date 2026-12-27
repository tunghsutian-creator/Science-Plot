"""Deterministic specimen placement in the final, physical view window."""

from collections import defaultdict, deque
from math import sqrt

from .decorations import PT_MM


def offsets(heights, diameter, limit, *, right=False):
    """Pack open exclusion intervals, retaining tangencies and stable row identity."""
    if heights and min(heights) == max(heights):
        lanes = len(heights) - 1 if right else len(heights) // 2
        step = min(diameter, limit / max(1, lanes))
        return [
            i * step if right else (-1 if i % 2 == 0 else 1) * ((i + 1) // 2) * step
            for i in range(len(heights))
        ]
    placed = deque()
    result = [0.0] * len(heights)
    for i in sorted(range(len(heights)), key=heights.__getitem__):
        y = heights[i]
        while placed and y - placed[0][0] >= diameter:
            placed.popleft()
        intervals = []
        for height, u in placed:
            reach = sqrt(max(0, diameter**2 - (y - height) ** 2))
            intervals.append((u - reach, u + reach))
        # Only the connected component containing zero excludes the centre.
        lo = hi = 0.0
        for start, end in sorted(intervals):
            if start >= hi - 1e-12 and start >= 0:
                break
            if start >= hi - 1e-12 or not hi and not lo:
                lo, hi = start, end
            else:
                hi = max(hi, end)
        if lo < 0 < hi:
            result[i] = hi if right or hi <= -lo else lo
        placed.append((y, result[i]))
    extent = max(map(abs, result), default=0)
    if extent > limit:
        return [x * limit / extent for x in result]
    return result


def diameter_mm(style):
    # Equal-area path circumradius and outward mitre in pen widths. Keep Qt
    # in the worker. Cross/plus use the circumscribed right-angle stroke.
    radius, pen = {
        "circle": (1.0, 0.5),
        "square": (0.886 * sqrt(2), sqrt(0.5)),
        "diamond": (0.886 * 1.414, sqrt(0.5)),
        "triangle": (1.296 * 1.2, 1.0001),
        "triangledown": (1.296 * 1.2, 1.0001),
        "hexagon": (1.099, 1 / sqrt(3)),
        "cross": (1.2952, sqrt(0.5)),
        "plus": (1.1934, sqrt(0.5)),
        "star": (1.6742, 1.6191),
    }[style["marker"]]
    return (
        2 * PT_MM * (radius * style["marker_size_pt"] + pen * style["marker_line_width_pt"]) + 0.15
    )


def project(ir, layer, data):
    """Move only the category channel. Never write projection coordinates to a dataset."""
    from sciplot_core.plot_grammar.mark_geometry import fraction

    view = next(v for v in ir["views"] if layer in v["layers"])
    frame = next(p["plot_mm"] for p in ir["layout"]["panels"] if p["view_id"] == view["id"])
    horizontal = view.get("orientation") == "horizontal_bars"
    key, other = ("y", "x") if horizontal else ("x", "y")
    scales = {s["id"]: s for s in ir["scales"]}
    sx, sy = (scales[layer[k + "_scale"]] for k in (key, other))
    w, h = frame[2:] if not horizontal else frame[2:][::-1]
    slot = w / (sx["domain"][1] - sx["domain"][0])
    sign = -1 if sx["direction"] == "descending" else 1
    style = next(m["style"] for m in layer["marks"] if m["type"] == "point")
    diameter = diameter_mm(style)
    right = layer["point_dodge"] == "beeswarm_right"
    start = layer.get("swarm_start", 0.0)
    limit = max(0.0, slot * (0.5 * layer.get("slot_width", 0.92) - start) - diameter / 2)
    groups = defaultdict(list)
    for i, x in enumerate(data[key]):
        groups[x].append(i)
    signed_height = h if sy["direction"] == "ascending" else -h
    for x, indices in groups.items():
        heights = [signed_height * fraction(data[other][i], sy) for i in indices]
        moves = offsets(heights, diameter, limit, right=right)
        for i, delta in zip(indices, moves, strict=True):
            data[key][i] = x + sign * (start + delta / slot)
