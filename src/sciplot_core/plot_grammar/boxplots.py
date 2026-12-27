"""Display externally supplied statistics. No statistical estimator runs here."""

from dataclasses import dataclass


@dataclass(frozen=True)
class BoxSummary:
    whisker_low: float
    q1: float
    median: float
    q3: float
    whisker_high: float
    mean: float | None = None


def box_summary(mark):
    box = BoxSummary(**mark["summary"])
    if not box.whisker_low <= box.q1 <= box.median <= box.q3 <= box.whisker_high:
        raise ValueError("Box whiskers and quartiles must be supplied in order.")
    return box


def jitter(xs, width, ys=None, *, span=None):
    """Pack nearby heights in separate lanes without changing row order."""
    from collections import defaultdict, deque
    from heapq import heapify, heappush, heappop

    groups = defaultdict(list)
    for i, x in enumerate(xs):
        groups[x].append(i)
    result = list(xs)
    if ys is None:
        ys = [0] * len(xs)
    reach = (span or max(ys, default=0) - min(ys, default=0)) * 0.045 or 1
    for x, indices in groups.items():
        ordered = sorted(indices, key=ys.__getitem__)
        left, count = 0, 3
        for j, i in enumerate(ordered):
            while ys[i] - ys[ordered[left]] >= reach:
                left += 1
            count = max(count, j - left + 1)
        free = [(abs(lane - (count - 1) / 2), 0, lane) for lane in range(count)]
        heapify(free)
        busy = deque()
        for i in ordered:
            while busy and ys[i] - busy[0][0] >= reach:
                heappush(free, busy.popleft()[1])
            distance, uses, lane = heappop(free)
            result[i] = x + width * 0.78 * (lane / (count - 1) - 0.5)
            busy.append((ys[i], (distance, uses + 1, lane)))
    return result


def specimen_positions(ir, layer, values):
    """Pack sampled heights in final millimetres. Only display x may move."""
    from math import hypot
    from sciplot_core.rendering_contract.registry import render_value
    from .mark_geometry import fraction
    from sciplot_core.plot_layout.decorations import PT_MM

    panel = next(
        p
        for v in ir["views"]
        if layer in v["layers"]
        for p in ir["layout"]["panels"]
        if p["view_id"] == v["id"]
    )
    _, _, w, h = panel["plot_mm"]
    sx, sy = [next(s for s in ir["scales"] if s["id"] == layer[d + "_scale"]) for d in "xy"]
    slot = w / (sx["domain"][1] - sx["domain"][0])
    style = next(m["style"] for m in layer["marks"] if m["type"] == "point")
    diameter = (2 * style["marker_size_pt"] + style["marker_line_width_pt"]) * PT_MM
    boxes = {m["position"]: m for m in layer["marks"] if m["type"] == "boxplot"}
    xs = ir["datasets"][layer["dataset_id"]]["columns"][layer["mappings"]["x"]]["values"]
    result = list(xs)
    for x in dict.fromkeys(xs):
        indices = sorted((i for i, v in enumerate(xs) if v == x), key=values.__getitem__)
        if len(indices) == 1:
            continue
        if x in boxes:
            half = boxes[x]["width_data"] * slot / 2
            limit = min(
                render_value("box.lane_fraction", ir.get("rendering_contract")) * half,
                half - diameter / 2,
            )
        else:
            limit = render_value("specimen.offset_fraction", ir.get("rendering_contract")) * slot
        # Use a mirrored set of slots. At each height take the lane furthest
        # from nearby ink, keeping the original row identity and measured y.
        # Bound the search cost for large groups by reusing balanced lanes.
        n = min(30, len(indices) - 1)
        lanes = []
        placed = []
        for j, i in enumerate(indices):
            if not lanes:
                count = min(n + 1, len(indices) - j)
                lanes = (
                    [max(0, limit) * (2 * k / max(1, count - 1) - 1) for k in range(count)]
                    if count > 1
                    else [0.0]
                )
            y = h * fraction(values[i], sy)
            placed = [(d, v) for d, v in placed if y - v < diameter]

            def score(d, y=y, placed=placed):
                gap = min((hypot(d - u, y - v) for u, v in placed), default=diameter)
                return min(diameter, gap), -abs(d), -d

            offset = max(lanes, key=score)
            lanes.remove(offset)
            placed.append((offset, y))
            result[i] = x + offset / slot
    return result


def half_density(columns):
    """Close each positive run against its centreline, including nonzero tails."""
    from collections import defaultdict

    groups = defaultdict(list)
    for slot, value, weight in zip(
        *(columns[k]["values"] for k in ("x", "y", "density")), strict=True
    ):
        groups[slot].append((value, weight))
    output = dict(x=[], y=[], group_id=[])
    group = 0
    for slot, pairs in groups.items():
        peak = max(weight for _, weight in pairs)
        if peak <= 0 or len(pairs) < 2:
            raise ValueError("Supply at least two values and positive density per sample.")
        anchor = slot - 0.10
        run = []

        def emit(points, anchor=anchor, group=group):
            outline = []
            if points[0][0] != anchor:
                outline.append((anchor, points[0][1]))
            outline.extend(points)
            if points[-1][0] != anchor:
                outline.append((anchor, points[-1][1]))
            for x, y in outline:
                output["x"].append(x)
                output["y"].append(y)
                output["group_id"].append(group)

        for value, weight in pairs:
            if weight == 0 and run and run[-1][0] == anchor:
                run.clear()
            run.append((anchor - 0.34 * weight / peak, value))
            if weight == 0 and len(run) > 1:
                emit(run, group=group)
                group += 1
                run = run[-1:]
        if len(run) > 1:
            emit(run, group=group)
            group += 1
    return output
