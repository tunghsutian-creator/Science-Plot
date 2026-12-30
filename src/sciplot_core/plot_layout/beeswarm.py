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


def _fit_points(style, columns, layer, sy, height, width):
    """Estimate the busiest strip one marker high, on the resolved response scale."""
    from sciplot_core.plot_grammar.mark_geometry import fraction

    groups = defaultdict(list)
    xs, ys = (columns[layer["mappings"][k]]["values"] for k in "xy")
    for x, y in zip(xs, ys, strict=True):
        groups[x].append(height * fraction(y, sy))
    for values in groups.values():
        values.sort()

    for diameter in (None, 1.6, 1.45, 1.3):
        if diameter is not None:
            style.update(marker_size_pt=(diameter - 0.25) / 2, marker_line_width_pt=0.25)
        pitch = diameter_mm(style)
        busiest = 1
        for values in groups.values():
            start = 0
            for end, y in enumerate(values):
                while y - values[start] >= pitch:
                    start += 1
                busiest = max(busiest, end - start + 1)
        # Alternate adjacent observations between the two sides.
        required = 2 * ((busiest + 1) // 2) * pitch
        if required <= width:
            break
    return required


def fit_boxes(layer, dataset, frame, scales, binding):
    """Reserve two side lanes on the resolved view, never in the bound table."""
    from collections import Counter
    from sciplot_core.plot_grammar.mark_geometry import fraction

    point = next((m for m in layer["marks"] if m["type"] == "point"), None)
    if not point:
        return
    boxes = [m for m in layer["marks"] if m["type"] == "boxplot"]
    if not boxes:
        return
    sx, sy = (scales[layer[k + "_scale"]] for k in "xy")
    diameter = diameter_mm(point["style"])
    if "point_dodge" not in layer:
        counts = Counter(dataset["columns"][layer["mappings"]["x"]]["values"])
        # Even a small group can hide a flat box on a shared response axis.
        if not any(
            counts[box["position"]] >= 4
            and abs(fraction(box["summary"]["q3"], sy) - fraction(box["summary"]["q1"], sy))
            * frame[3]
            <= 2 * diameter
            for box in boxes
        ):
            return
        layer["point_dodge"] = "beeswarm"
    unit = frame[2] / (sx["domain"][1] - sx["domain"][0])
    slot = layer.get("slot_width", 0.92)
    room = 2 * diameter
    if layer["box_point_layout"] == "adaptive":
        from sciplot_core.rendering_contract.projection import specimen_style

        style = point["style"]
        default = specimen_style(binding)
        if all(style[k] == default[k] for k in ("marker_size_pt", "marker_line_width_pt")):
            stroke = max(b["style"]["border_width_pt"] for b in boxes) * PT_MM
            # Never narrow the box further than a quarter of the category slot.
            room = _fit_points(
                style, dataset["columns"], layer, sy, frame[3], 0.75 * slot * unit - stroke - 0.2
            )
    for box in boxes:
        stroke = box["style"]["border_width_pt"] * PT_MM
        available = slot - (room + stroke + 0.2) / unit
        box["width_data"] = min(box["width_data"], max(slot / 4, available))


def _packed_wing(heights, diameter, width):
    """Maximise the common lane pitch without changing any response coordinate."""

    # In height order each lane needs to clear only its last occupant.
    # With k lanes the nearest possible repeat is k observations later.
    # More lanes increase vertical clearance but reduce horizontal clearance.
    def clearance(k):
        return min((b - a for a, b in zip(heights, heights[k:], strict=False)), default=diameter)

    low, high = 1, len(heights)
    while low < high:
        mid = (low + high) // 2
        if clearance(mid) < min(diameter, width / mid):
            low = mid + 1
        else:
            high = mid
    lanes = low
    # A dispersed lane order avoids drawing a false diagonal trend in dense data.
    step = (sqrt(5) - 1) / 2
    order = sorted(range(lanes), key=lambda i: i * step % 1)
    return [width * order[i % lanes] / max(1, lanes - 1) for i in range(len(heights))]


def _side_offsets(heights, diameter, start, limit, *, adaptive=False):
    """Alternate neighbours by height, packing outwards without reordering rows."""
    order = sorted(range(len(heights)), key=heights.__getitem__)
    result = [0.0] * len(order)
    start = min(start, limit)
    for parity, sign in enumerate((-1, 1)):
        rows = order[parity::2]
        width = limit - start
        positions = offsets([heights[i] for i in rows], diameter, width, right=True)
        if len(rows) > 2 and max(positions) >= width > 0:
            # Once the band fills, compressing a height-ordered queue draws a false slope.
            # Interleave nearby observations with a deterministic low-discrepancy sequence.
            if adaptive:
                positions = _packed_wing([heights[i] for i in rows], diameter, width)
            else:
                step = (sqrt(5) - 1) / 2
                positions = [width * ((i * step) % 1) for i in range(len(rows))]
        for i, delta in zip(rows, positions, strict=True):
            result[i] = sign * (start + delta)
    return result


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
    boxes = {}
    if layer.get("box_point_layout") in {"auto", "adaptive"}:
        for mark in layer["marks"]:
            if mark["type"] == "boxplot":
                center = mark["position"] + mark.get("category_offset", 0)
                border = mark["style"]["border_width_pt"] * PT_MM
                boxes[center] = (mark["width_data"] * slot + border + diameter) / 2 + 0.1
    groups = defaultdict(list)
    for i, x in enumerate(data[key]):
        groups[x].append(i)
    signed_height = h if sy["direction"] == "ascending" else -h
    for x, indices in groups.items():
        heights = [signed_height * fraction(data[other][i], sy) for i in indices]
        if x in boxes:
            moves = _side_offsets(
                heights, diameter, boxes[x], limit, adaptive=layer["box_point_layout"] == "adaptive"
            )
        else:
            moves = offsets(heights, diameter, limit, right=right)
        for i, delta in zip(indices, moves, strict=True):
            data[key][i] = x + sign * (start + delta / slot)
