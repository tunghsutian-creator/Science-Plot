"""Resolve compound views in the original physical frame without altering any observations."""

from copy import deepcopy
from math import isfinite, log10, ceil, floor
from .domain_values import linear_ticks


def numbers(seq, n):
    if (
        not isinstance(seq, list)
        or len(seq) != n
        or not all(type(x) in (int, float) and isfinite(x) for x in seq)
    ):
        raise ValueError(f"Supply {n} finite coordinates.")
    return seq


def interval(bounds):
    lo, hi = numbers(bounds, 2)
    if lo >= hi:
        raise ValueError("An interval needs increasing endpoints.")
    return lo, hi


def dimension(d):
    if d not in ("x", "y"):
        raise ValueError("Choose x or y.")
    return "xy".index(d)


def split(frame, i, weights, gap):
    numbers(weights, len(weights))
    if min(weights) <= 0:
        raise ValueError("Use positive facet weights.")
    cursor = frame[i]
    for wt in weights:
        box = list(frame)
        box[i] = cursor
        box[i + 2] = (frame[i + 2] - gap * (len(weights) - 1)) * wt / sum(weights)
        if box[i + 2] < 10:
            raise ValueError("Increase panel size for this split.")
        yield box
        cursor += box[i + 2] + gap


def validate_decorations(view, scales, panel):
    h = panel["plot_mm"][3]
    domains = [s["domain"] for s in scales]
    for d in view.get("decorations", []):
        if d["type"] == "iso_line":
            from sciplot_core.plot_layout.decorations import iso_line

            iso_line(d, scales, panel["plot_mm"])
        elif d["type"] == "peak_callout":
            if not d["text"].strip() or "y" not in d and "target_layer" not in d:
                raise ValueError(f"{d['id']} needs text and a target_layer or display y.")
            if d.get("offset_mm", [0, 3.5])[1] <= 0:
                raise ValueError(f"{d['id']} requires positive vertical clearance.")
        elif d["type"] == "bracket":
            from .mark_geometry import fraction

            a, b = interval([d["x1"], d["x2"]])
            tip = d.get("tip_mm", 1.1)
            numbers([d["y"], tip], 2)
            sx, sy = scales
            clearance = (1 - fraction(d["y"], sy)) * h
            if (
                not isinstance(d["text"], str)
                or not d["text"].strip()
                or tip <= 0
                or not domains[0][0] <= a < b <= domains[0][1]
                or not tip + 3.2 <= clearance <= h
            ):
                raise ValueError("Bracket needs visible endpoints, text and physical headroom.")
        elif d["type"] == "annotation":
            numbers(d["at"], 2)
            if not isinstance(d["text"], str) or not d["text"].strip():
                raise ValueError("Supply annotation text.")
            if "arrow_to" in d:
                numbers(d["arrow_to"], 2)
        else:
            dimension(d["axis"])
            if d["type"] == "region":
                interval(d["range"])
            else:
                numbers([d["value"]], 1)


def _segments(frame, scale, spec):
    """Pair the physical reading order with the original, increasing intervals."""
    i = dimension(scale["dimension"])
    if not spec:
        return [(frame, scale["domain"])]
    low, high = scale["domain"]
    gaps = spec["ranges"] if "ranges" in spec else [spec["range"]]
    limits = []
    for bounds in gaps:
        a, b = interval(bounds)
        if not low < a < b < high:
            raise ValueError(
                "Keep each break inside its domain with positive visible intervals in ascending order."
            )
        limits.append([low, a])
        low = b
    limits.append([low, high])
    count = len(limits)
    weights = numbers(spec.get("weights", [1] * count), count)
    if bool(i) != (scale["direction"] == "descending"):
        weights = weights[::-1]
        limits.reverse()
    return list(zip(split(frame, i, weights, 2.5), limits, strict=True))


def ticks(scale, length, compact):
    lo, hi = scale["domain"]
    if scale["transform"] == "log":
        ticks = [10.0**k for k in range(ceil(log10(lo)), floor(log10(hi)) + 1)]
        if len(ticks) < 2:
            ticks = linear_ticks([lo, hi])
    else:
        ticks = linear_ticks([lo, hi])
    step = max(1, ceil(len(ticks) / max(2, min(3 if compact else 6, int(length / 7)))))
    return ticks[::step]


def expand_units(ir, br):
    """Every visible Cartesian product has its own clip and invertible scales."""
    (old,) = ir["views"]
    (panel,) = ir["layout"]["panels"]
    frame = panel["plot_mm"]
    breaks = {b["axis"]: b for b in br.get("axes", [br])}
    if len(breaks) != len(br.get("axes", [br])):
        raise ValueError("Do not duplicate a broken axis.")
    xs, ys = [_segments(frame, s, breaks.get(s["dimension"])) for s in ir["scales"]]
    views, panels, scales = [], [], []
    for row, (vertical, ydomain) in enumerate(ys):
        for col, (horizontal, xdomain) in enumerate(xs):
            n = len(views)
            box = [horizontal[0], vertical[1], horizontal[2], vertical[3]]
            suffix = f":segment:{n}" if n else ""
            view = deepcopy(old)
            view["id"] += suffix
            if n:
                view["panel_label"] = None
                for layer in view["layers"]:
                    layer["id"] += suffix
                    for mark in layer["marks"]:
                        mark["id"] += suffix
                    layer["legend"]["visible"] = False
            cell = list(panel["cell_mm"])
            part = dict(panel, view_id=view["id"], plot_mm=box, cell_mm=cell, segment=n)
            if not n:
                part.update(
                    break_axis=next(iter(breaks)),
                    base_frame=frame,
                    break_gaps={
                        axis: [b[i] + b[i + 2] + 1.25 for b, _ in lanes[:-1]]
                        for i, (axis, lanes) in enumerate(zip("xy", (xs, ys), strict=True))
                        if axis in breaks
                    },
                )
            sides = view["container"]["frame_sides"]
            for j, (a, original) in enumerate(zip(view["axes"], ir["scales"], strict=True)):
                dim = "xy"[j]
                index = (col, row)[j]
                last = len((xs, ys)[j]) - 1
                if last:
                    begin, end = (("left", "right"), ("top", "bottom"))[j]
                    edge = cell[j] + cell[j + 2] if index == last else box[j] + box[j + 2]
                    if index:
                        cell[j] = box[j]
                        sides[begin] = False
                    if index != last:
                        sides[end] = False
                    cell[j + 2] = edge - cell[j]
                    part[("column", "row")[j]] = index
                a["view_id"] = view["id"]
                a["id"] += suffix
                scale = dict(original, domain=(xdomain, ydomain)[j], id=original["id"] + suffix)
                if "bleed_mm" in part:
                    lo, hi = scale["domain"]
                    pad = (hi - lo) * part["bleed_mm"] / box[2 + j]
                    scale["native_domain"] = [lo - pad, hi + pad]
                a["scale_id"] = scale["id"]
                for layer in view["layers"]:
                    layer[dim + "_scale"] = scale["id"]
                scales.append(scale)
                if last:
                    if scale["quantity"] == "category":
                        raise ValueError("Axis breaks require a numeric scale.")
                    a.pop("tick_labels", None)
                    a.update(minor_ticks=[], tick_notation="general", label_visible=False)
                    a["style"]["minor_ticks_visible"] = False
                    from .mark_geometry import fraction

                    pad = min(0.19, (4 if j == 0 else 2) / box[2 + j])
                    a["ticks"] = []
                    for tick in ticks(scale, box[2 + j], False):
                        position = fraction(tick, scale)
                        if j:
                            position = 1 - position
                        if (not index or position > pad) and (index == last or position < 1 - pad):
                            a["ticks"].append(tick)
                if (j == 0 and row != len(ys) - 1) or (j == 1 and col):
                    a.update(
                        visible=False,
                        label_visible=False,
                        ticks=[],
                        minor_ticks=[],
                        decorations_visible=False,
                    )
                    a["style"]["minor_ticks_visible"] = False
                    a.pop("tick_labels", None)
            views.append(view)
            panels.append(part)
    return dict(ir, layout=dict(ir["layout"], panels=panels), views=views, scales=scales, guides=[])


def expand_instances(ir, spec):
    """Use the same segment geometry for standalone and embedded breaks."""
    logical = {v["id"]: v for v in spec["views"]}
    scales = {s["id"]: s for s in ir["scales"]}
    panels = {p["view_id"]: p for p in ir["layout"]["panels"]}
    instances, boxes = [], []
    sections = {}
    for view in ir["views"]:
        key = view["id"]
        panel = panels[key]
        validate_decorations(
            view, [scales[a["scale_id"]] for a in view["axes"] if "coupled_x" not in a], panel
        )
        br = logical.get(key, {}).get("axis_break")
        if not br:
            instances.append(view)
            boxes.append(panel)
            continue
        top = next((a for a in view["axes"] if "coupled_x" in a), None)
        axes = [a for a in view["axes"] if "coupled_x" not in a]
        if len(axes) != 2:
            raise ValueError("A break requires one horizontal and one vertical scale.")
        local = [deepcopy(scales[a["scale_id"]]) for a in axes]
        for scale in local:
            scale["id"] += ":" + key
        branch = deepcopy(dict(view, axes=axes))
        for axis, scale in zip(branch["axes"], local, strict=True):
            axis["scale_id"] = scale["id"]
            for layer in branch["layers"]:
                layer[scale["dimension"] + "_scale"] = scale["id"]
        part = expand_units(
            dict(
                ir,
                views=[branch],
                guides=[],
                scales=local,
                layout=dict(ir["layout"], panels=[panel]),
            ),
            br,
        )
        # Only the broken dimension gets new scale identities. The orthogonal
        # domain still belongs to every explicitly linked cell.
        broken = {b["axis"] for b in br.get("axes", [br])}
        local_scales = {s["id"]: s for s in part["scales"]}
        for original in axes:
            kept = original["scale_id"]
            dim = scales[kept]["dimension"]
            if dim in broken:
                continue
            for segment in part["views"]:
                for a in segment["axes"]:
                    if local_scales[a["scale_id"]]["dimension"] == dim:
                        a["scale_id"] = kept
                for layer in segment["layers"]:
                    layer[dim + "_scale"] = kept
        if top:
            from sciplot_core.current.coupled_axes import project

            for i, (segment, frame) in enumerate(
                zip(part["views"], part["layout"]["panels"], strict=True)
            ):
                if frame["plot_mm"][1] != panel["plot_mm"][1]:
                    continue
                axis = deepcopy(top)
                axis.update(view_id=segment["id"], scale_id=segment["axes"][0]["scale_id"])
                if i:
                    axis.update(id=axis["id"] + f":segment:{i}", label_visible=False)
                if "x" in broken:
                    scale = local_scales[axis["scale_id"]]
                    if "ticks" in top["coupled_x"]:
                        lo, hi = scale["domain"]
                        visible = [
                            float(t)
                            for x, t in zip(top["ticks"], top["tick_labels"], strict=True)
                            if lo <= x <= hi
                        ]
                        if not visible:
                            continue
                        axis["coupled_x"]["ticks"] = visible
                    project(axis, scale, frame["plot_mm"][2])
                    axis["minor_ticks"] = (
                        [
                            (a + b) / 2
                            for a, b in zip(axis["ticks"], axis["ticks"][1:], strict=False)
                        ]
                        if axis["coupled_x"]["transform"] == "affine"
                        else []
                    )
                segment["axes"].append(axis)
        sections[key] = part["layout"]["panels"]
        scales.update(local_scales)
        instances.extend(part["views"])
        boxes.extend(part["layout"]["panels"])
    for child in boxes:
        candidates = sections.get(child.get("parent_view"))
        if candidates:
            x, y, w, h = child["cell_mm"]
            for panel in candidates:
                a, b, u, v = panel["plot_mm"]
                if x >= a and y >= b and x + w <= a + u and y + h <= b + v:
                    child["parent_view"] = panel["view_id"]
                    break
            else:
                raise ValueError(
                    f"{child['view_id']} crosses a break. Place the full inset inside one segment."
                )
    for guide in ir["guides"]:
        owner = guide.get("anchor_view")
        if owner in sections:
            segment = (
                max(sections[owner], key=lambda p: p["plot_mm"][0])
                if guide["location"].endswith("right")
                else sections[owner][0]
            )
            guide["anchor_view"] = segment["view_id"]
    used = {a["scale_id"] for v in instances for a in v["axes"]}
    ir.update(
        views=instances,
        layout=dict(ir["layout"], panels=boxes),
        scales=[s for k, s in scales.items() if k in used],
    )
    return ir
