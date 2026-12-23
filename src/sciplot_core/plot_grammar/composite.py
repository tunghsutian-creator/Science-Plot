"""Resolve compound views in the original physical frame without altering any observations."""

from copy import deepcopy
from math import isfinite, log10, ceil, floor
from .domain_values import linear_ticks, publication_bounds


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


def frames(ir):
    plan = ir["composite"]
    (panel,) = ir["layout"]["panels"]
    (logical,) = ir["views"]
    box = panel["plot_mm"]
    x, y, w, h = box
    ids = [layer["binding_id"] for layer in logical["layers"]]
    domains = [list(s["domain"]) for s in ir["scales"]]
    for d in plan["decorations"]:
        if d["type"] == "bracket":
            from .mark_geometry import fraction

            a, b = interval([d["x1"], d["x2"]])
            tip = d.get("tip_mm", 1.1)
            numbers([d["y"], tip], 2)
            sx, sy = ir["scales"]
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
    main = dict(box=box, ids=ids, domains=domains)
    if "inset" in plan:
        inset = plan["inset"]
        if (
            set(inset) - {"x", "y", "position", "box", "highlight", "container"}
            or {"position", "box"} <= inset.keys()
        ):
            raise ValueError("Choose inset position or a normalized box.")
        from .schema import container_schema
        from sciplot_core.plot_document.validation import validate_wire

        validate_wire(inset.get("container", {}), container_schema(), code="figure_inset_container")
        position = inset.get("position", "top-right")
        if position not in {"top-right", "bottom-right", "top-left", "bottom-left"}:
            raise ValueError("Choose an inset corner.")
        from sciplot_core.rendering_contract.registry import render_value

        edge = render_value("legend.edge_padding_mm", ir.get("rendering_contract"))
        # Reserve room for the complete axes, including the outward tick labels.
        inner_h = min(0.34, 0.5 - (6 + edge) / h)
        rect = inset.get(
            "box",
            [
                1 - 0.32 - (edge + 2.3) / w if "right" in position else (edge + 9) / w,
                (edge + 2) / h if "top" in position else 1 - inner_h - (edge + 5) / h,
                0.32,
                inner_h,
            ],
        )
        a, b, p, q = numbers(rect, 4)
        if min(a, b) < 0 or a + p > 1 or b + q > 1 or w * p < 12 or h * q < 9:
            raise ValueError("Inset must fit inside the physical plot.")
        windows = [inset[k] for k in "xy"]
        for limits, (lo, hi) in zip(windows, domains, strict=True):
            left, right = interval(limits)
            if not lo <= left < right <= hi:
                raise ValueError("The inset must zoom into the main axes.")
        return [
            main,
            dict(box=[x + w * a, y + h * b, w * p, h * q], ids=ids, domains=windows, nested=True),
        ]
    result = []
    if "axis_break" in plan:
        br = plan["axis_break"]
        if set(br) - {"axis", "range", "weights"}:
            raise ValueError("Use axis, range and optional weights.")
        i = dimension(br["axis"])
        a, b = interval(br["range"])
        lo, hi = domains[i]
        if not lo < a < b < hi:
            raise ValueError("Both sides of a break need a visible interval.")
        scale = ir["scales"][i]
        if scale["transform"] == "linear":
            data = [
                v
                for ds in ir["datasets"].values()
                for key, col in ds["columns"].items()
                if key.startswith(br["axis"])
                for v in col["values"]
                if v is not None
            ]
            if min(data) < a and "minimum" in plan["auto_bounds"]:
                lo = max(lo, min(data) - 0.12 * (a - min(data)))
            if max(data) > b and "maximum" in plan["auto_bounds"]:
                hi = min(hi, max(data) + 0.12 * (max(data) - b))
        limits = [[lo, a], [b, hi]]
        weights = numbers(br.get("weights", [1, 1]), 2)
        if i:
            weights = weights[::-1]
            limits.reverse()
        for frame, dom in zip(split(box, i, weights, 2.5), limits, strict=True):
            ranges = list(domains)
            ranges[i] = dom
            result.append(dict(box=frame, ids=ids, domains=ranges, split=i))
    elif "stack" in plan:
        stack = plan["stack"]
        i = 1 - dimension(stack["share"])
        facets = stack["facets"]
        if (
            set(stack) != {"share", "facets"}
            or len(facets) < 2
            or sorted(k for f in facets for k in f["layers"]) != sorted(ids)
        ):
            raise ValueError("Partition all bindings into distinct facets.")
        weights = [f.get("weight", 1) for f in facets]
        layers = {layer["binding_id"]: layer for layer in logical["layers"]}
        for f, frame in zip(facets, split(box, i, weights, 0), strict=True):
            if not f["layers"] or set(f) - {"layers", "weight", "label", "unit"}:
                raise ValueError("Give each facet layers, optional weight and label.")
            ranges = list(domains)
            dim = "xy"[i]
            cols = [ir["datasets"][layers[j]["dataset_id"]]["columns"] for j in f["layers"]]
            values = [
                v
                for row in cols
                for k, col in row.items()
                if k == dim or k.startswith(dim + "_")
                for v in col["values"]
                if v is not None
            ]
            bars = dim == "y" and any(
                mark["type"] == "bar" for j in f["layers"] for mark in layers[j]["marks"]
            )
            if bars:
                values.append(0)
            lo, hi = min(values), max(values)
            if ir["scales"][i]["transform"] == "log":
                if bars:
                    raise ValueError("A bar facet requires a linear zero baseline.")
                lo, hi = log10(lo), log10(hi)
                pad = (hi - lo or 1) * 0.1
                ranges[i] = [10 ** (lo - pad), 10 ** (hi + pad)]
            else:
                ranges[i] = publication_bounds(
                    lo,
                    hi,
                    "bar" if bars else "curve",
                    0,
                    frame[3],
                    0 if bars and lo == 0 else None,
                    True,
                )[0]
            result.append(
                dict(
                    box=frame,
                    ids=f["layers"],
                    domains=ranges,
                    split=i,
                    label=f["label"],
                    unit=f["unit"],
                )
            )
    else:
        return [main]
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


def bleed_mm(view):
    return max(
        0.35,
        *(
            0.5
            * (
                m["style"].get("marker_size_pt", 0)
                + m["style"].get("marker_line_width_pt", 0)
                + m["style"].get("line_width_pt", 0)
            )
            * 25.4
            / 72
            for layer in view["layers"]
            for m in layer["marks"]
        ),
    )


def expand_units(ir):
    """Resolve one logical frame into audited instances before the only IR seal."""
    if "composite" not in ir:
        return ir
    from .isolines import paths

    if "paths" in ir["composite"]:
        ir = dict(ir)
        ir["vector_paths"] = paths(ir)
    units = frames(ir)
    (old,) = ir["views"]
    layout = ir["layout"]
    (panel,) = layout["panels"]
    views, panels, scales, guides = [], [], [], []
    for n, unit in enumerate(units):
        nested = unit.get("nested", False)
        box = unit["box"]
        k = unit.get("split")
        suffix = ":zoom" if nested else f":segment:{n}" if n else ""
        vid = old["id"] + suffix
        view = deepcopy(old)
        by_binding = {item["binding_id"]: item for item in view["layers"]}
        view.update(id=vid, layers=[by_binding[j] for j in unit["ids"]])
        if n and (nested or "axis_break" in ir["composite"]):
            for layer in view["layers"]:
                layer["id"] += suffix
                for mark in layer["marks"]:
                    mark["id"] += suffix
                layer["legend"]["visible"] = False
        cell = list(panel["cell_mm"])
        part = dict(panel, view_id=vid, plot_mm=box, cell_mm=cell)
        if nested:
            px, py, pw, ph = panel["plot_mm"]
            bx, by, bw, bh = box
            left = max(px, bx - 9)
            top = max(py, by - 2)
            part.update(
                parent_view=old["id"],
                cell_mm=[
                    left,
                    top,
                    min(px + pw, bx + bw + 3) - left,
                    min(py + ph, by + bh + 5) - top,
                ],
            )
            options = ir["composite"]["inset"].get("container", {})
            view["container"] = dict(
                background=options.get("background", "canvas"),
                frame_sides={
                    **dict.fromkeys(("bottom", "left", "right", "top"), True),
                    **options.get("frame_sides", {}),
                },
            )
        if k is not None:
            if "axis_break" in ir["composite"]:
                if not n:
                    part.update(break_axis="xy"[k], base_frame=panel["plot_mm"])
                # An interior cut has neither a perpendicular axis nor a frame.
                inner = (("right", "left"), ("bottom", "top"))[k][n]
                view["container"]["frame_sides"][inner] = False
            part[("column", "row")[k]] = n
            end = cell[k] + cell[k + 2] if n == len(units) - 1 else box[k] + box[k + 2]
            if n:
                cell[k] = box[k]
            cell[k + 2] = end - cell[k]
        if "coordinate" in ir["composite"]:
            part["bleed_mm"] = bleed_mm(view)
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
            if nested or k == j:
                a.pop("tick_labels", None)
                a.update(
                    ticks=ticks(scale, box[2 + j], nested), minor_ticks=[], tick_notation="general"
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
            if nested:
                a["label_visible"] = False
                a["style"].update(minor_ticks_visible=False)
            if k is not None and j != k and n != (len(units) - 1 if k else 0):
                a.update(label_visible=False, ticks=[], minor_ticks=[], decorations_visible=False)
                a["style"]["minor_ticks_visible"] = False
                if "axis_break" in ir["composite"]:
                    a["visible"] = False
            if k == j and "axis_break" in ir["composite"]:
                a["label_visible"] = False
            if k == j and unit.get("label"):
                scale["unit"] = unit["unit"]
                for layer in view["layers"]:
                    for name, col in ir["datasets"][layer["dataset_id"]]["columns"].items():
                        if name.startswith("xy"[j]):
                            col["unit"] = unit["unit"]
                a["label"] = unit["label"]
                a.pop("label_runs", None)
        if not nested and ("axis_break" not in ir["composite"] or n == 0):
            for guide in ir["guides"]:
                if not guide["visible"]:
                    continue
                ids = {layer["id"] for layer in view["layers"]}
                entries = [entry for entry in guide["entries"] if entry["layer_id"] in ids]
                if entries:
                    guides.append(
                        dict(guide, id=guide["id"] + f":{n}", view_id=vid, entries=entries)
                    )
        views.append(view)
        panels.append(part)
    return dict(
        ir,
        layout=dict(layout, panels=panels),
        views=views,
        scales=scales,
        guides=guides,
    )


def expand_instances(ir, spec):
    """Use the same segment geometry for standalone and embedded breaks."""
    if "composite" in ir:
        ir = expand_units(ir)
    logical = {v["id"]: v for v in spec["views"]}
    scales = {s["id"]: s for s in ir["scales"]}
    panels = {p["view_id"]: p for p in ir["layout"]["panels"]}
    instances, boxes = [], []
    sections = {}
    for view in ir["views"]:
        key = view["id"]
        panel = panels[key]
        br = logical.get(key, {}).get("axis_break")
        if not br:
            instances.append(view)
            boxes.append(panel)
            continue
        if len(view["axes"]) != 2:
            raise ValueError("A break requires one horizontal and one vertical scale.")
        local = [deepcopy(scales[a["scale_id"]]) for a in view["axes"]]
        for scale in local:
            scale["id"] += ":" + key
        branch = deepcopy(view)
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
                composite=dict(axis_break=br, decorations=[], auto_bounds=[]),
                layout=dict(ir["layout"], panels=[panel]),
            )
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
