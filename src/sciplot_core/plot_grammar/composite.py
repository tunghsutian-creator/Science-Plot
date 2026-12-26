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
        box[i + 2] = (frame[i + 2] - gap) * wt / sum(weights)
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


def frames(ir, br):

    (panel,) = ir["layout"]["panels"]
    box = panel["plot_mm"]
    domains = [list(s["domain"]) for s in ir["scales"]]
    result = []
    if set(br) - {"axis", "range", "weights"}:
        raise ValueError("Use axis, range and optional weights.")
    i = dimension(br["axis"])
    a, b = interval(br["range"])
    lo, hi = domains[i]
    if not lo < a < b < hi:
        raise ValueError("Both sides of a break need a visible interval.")
    limits = [[lo, a], [b, hi]]
    weights = numbers(br.get("weights", [1, 1]), 2)
    if i:
        weights = weights[::-1]
        limits.reverse()
    for frame, dom in zip(split(box, i, weights, 2.5), limits, strict=True):
        ranges = list(domains)
        ranges[i] = dom
        result.append(dict(box=frame, domains=ranges, split=i))
    return result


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
    units = frames(ir, br)
    (old,) = ir["views"]
    layout = ir["layout"]
    (panel,) = layout["panels"]
    views, panels, scales = [], [], []
    for n, unit in enumerate(units):
        box = unit["box"]
        k = unit["split"]
        suffix = f":segment:{n}" if n else ""
        vid = old["id"] + suffix
        view = deepcopy(old)
        view["id"] = vid
        if n:
            for layer in view["layers"]:
                layer["id"] += suffix
                for mark in layer["marks"]:
                    mark["id"] += suffix
                layer["legend"]["visible"] = False
        cell = list(panel["cell_mm"])
        part = dict(panel, view_id=vid, plot_mm=box, cell_mm=cell)
        if not n:
            part.update(break_axis="xy"[k], base_frame=panel["plot_mm"])
        inner = (("right", "left"), ("bottom", "top"))[k][n]
        view["container"]["frame_sides"][inner] = False
        part[("column", "row")[k]] = n
        end = cell[k] + cell[k + 2] if n else box[k] + box[k + 2]
        if n:
            cell[k] = box[k]
        cell[k + 2] = end - cell[k]
        for j, (a, original) in enumerate(zip(view["axes"], ir["scales"], strict=True)):
            a["view_id"] = vid
            scale = dict(original, domain=unit["domains"][j])
            if "bleed_mm" in part:
                lo, hi = scale["domain"]
                pad = (hi - lo) * part["bleed_mm"] / box[2 + j]
                scale["native_domain"] = [lo - pad, hi + pad]
            if n:
                scale["id"] += suffix
                a["id"] += suffix
                a["scale_id"] = scale["id"]
                for layer in view["layers"]:
                    layer["xy"[j] + "_scale"] = scale["id"]
            scales.append(scale)
            if k == j:
                a.pop("tick_labels", None)
                a.update(
                    ticks=ticks(scale, box[2 + j], False), minor_ticks=[], tick_notation="general"
                )
                a["style"]["minor_ticks_visible"] = False
                if k == j:
                    lo, hi = scale["domain"]
                    pad = (hi - lo) * min(0.19, (4 if j == 0 else 2) / box[2 + j])
                    a["ticks"] = [
                        t
                        for t in a["ticks"]
                        if (n == 0 or (t < hi - pad if j else t > lo + pad))
                        and (n == len(units) - 1 or (t > lo + pad if j else t < hi - pad))
                    ]
            if j != k and n != (1 if k else 0):
                a.update(
                    visible=False,
                    label_visible=False,
                    ticks=[],
                    minor_ticks=[],
                    decorations_visible=False,
                )
                a["style"]["minor_ticks_visible"] = False
            if k == j:
                a["label_visible"] = False
        views.append(view)
        panels.append(part)
    return dict(
        ir,
        layout=dict(layout, panels=panels),
        views=views,
        scales=scales,
        guides=[],
    )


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
        kept = next(
            a["scale_id"] for a in view["axes"] if scales[a["scale_id"]]["dimension"] != br["axis"]
        )
        dim = scales[kept]["dimension"]
        local_scales = {s["id"]: s for s in part["scales"]}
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
                if br["axis"] == "y" and i:
                    continue
                axis = deepcopy(top)
                axis.update(view_id=segment["id"], scale_id=segment["axes"][0]["scale_id"])
                if i:
                    axis.update(id=axis["id"] + f":segment:{i}", label_visible=False)
                if br["axis"] == "x":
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
