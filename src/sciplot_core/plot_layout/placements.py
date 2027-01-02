"""Place child envelopes in millimetres relative to the parent plotting area."""


class InsetSizeError(ValueError):
    reason_code = "layout_insufficient_plot_space"


def inset_bounds(frame):
    """Non-rectangular domains have free corners in their containing cell."""
    return frame["cell_mm"] if frame.get("inset_bounds") == "cell" else frame["plot_mm"]


def outer_colorbar(view):
    """Keep intersecting aligned axes together and move the scale beyond both."""
    field = view.get("continuous", {})
    return field.get("colorbar_location") == "outer-right" and field.get("colorbar_visible", True)


def inscribe(x, y, w, h, ratio, *, gutter=0):
    """Largest centred physical rectangle with the projected domain's aspect."""
    height = min(h, (w - 2 * gutter) / ratio)
    width = height * ratio
    return [x + (w - width) / 2, y + (h - height) / 2, width, height]


def fit_content(view, frame, multi, *, legacy=False):
    from sciplot_core.plot_grammar.scalar_grids import COLORBAR_RIGHT_MARGIN_MM

    box = frame["plot_mm"]
    if multi and any(
        m["type"] == "scalar_grid" and (legacy or m.get("colorbar_visible", True))
        for layer in view["layers"]
        for m in layer["marks"]
    ):
        # Reserve the complete physical guide budget once, including the
        # ordinary right margin when there is no secondary axis there.
        right = frame["cell_mm"][0] + frame["cell_mm"][2] - box[0] - box[2]
        box[2] -= max(0, COLORBAR_RIGHT_MARGIN_MM - right)
    if view.get("continuous", {}).get(
        "colorbar_visible", "continuous" in view
    ) and not outer_colorbar(view):
        box[2] -= COLORBAR_RIGHT_MARGIN_MM
    if "bubble" in view and view["bubble"].get("visible", True):
        from sciplot_core.plot_grammar.continuous import bubble_width

        box[2] -= bubble_width(view["bubble"])
    if "contour" in view:
        box[2] -= 15
    if view.get("waterfall", {}).get("labels") == "right":
        box[2] -= 16
    if min(box[2:]) <= 0:
        raise InsetSizeError("Insufficient space for the view guides.")
    if media := view.get("media"):
        from math import isclose

        iw, ih = media["intrinsic"]["size"]
        x, y, w, h = box
        width = media.get("width_mm", media.get("height_mm", min(h, w * ih / iw)) * iw / ih)
        height = media.get("height_mm", width * ih / iw)
        if (
            not isclose(width * ih, height * iw, rel_tol=1e-10)
            or width > w + 1e-9
            or height > h + 1e-9
            or min(width, height) <= 0
        ):
            raise InsetSizeError("Media must fit its physical slot at the original aspect ratio.")
        box[:] = [x + (w - width) / 2, y + (h - height) / 2, width, height]
    if view.get("coordinate", {}).get("kind") == "cartesian_3d":
        x, y, w, h = box
        if w < 36 or h < 31:
            raise InsetSizeError("3D axes need a larger panel.")
        box[:] = [x + 14, y + 4, w - 23, h - 16]
        frame["inset_bounds"] = "cell"
    elif coord := view.get("coordinate"):
        # Millimetre allowances for the outward tick and title offsets in
        # coordinate_axes. Keep the projected data domain equilateral/circular.
        kind = coord["kind"]
        ratio = 2 / 3**0.5 if kind == "ternary" else 1
        if "radial_scaling" in coord:
            from sciplot_core.plot_grammar.sectors import bounds

            a, b, u, v = bounds(coord)
            ratio = (u - a) / (v - b)
        gutter, top, bottom = {
            "ternary": (6, 4.5, 9.5),
            "polar": (9, 5.5, 9.5),
            "radar": (16, 6, 6),
        }[kind]
        x, y, w, h = box
        if coord.get("sector_legend"):
            w -= 13
        box[:] = inscribe(x, y + top, w, h - top - bottom, ratio, gutter=gutter)
        frame["inset_bounds"] = "cell"
    if min(box[2:]) < 4 and (
        view.get("coordinate")
        or any(m["type"] == "scalar_grid" for layer in view["layers"] for m in layer["marks"])
    ):
        raise InsetSizeError("Insufficient physical space for the view content and guides.")


def align_cells(frames, views, legacy):
    groups = {}
    for v in views:
        if v["id"] not in frames:
            continue
        box = frames[v["id"]]
        fit_content(v, box, len(views) > 1 and (legacy or len(frames) == 1), legacy=legacy)
        for dim in v.get("align", []):
            (scale,) = {layer[dim + "_scale"] for layer in v["layers"]}
            groups.setdefault((dim, scale), []).append(box["plot_mm"])
    for (dim, _), plots in groups.items():
        i = "xy".index(dim)
        lo = max(p[i] for p in plots)
        hi = min(p[i] + p[i + 2] for p in plots)
        if len(plots) < 2 or hi - lo < 4:
            raise InsetSizeError("Shared axes need overlapping grid spans for alignment.")
        for p in plots:
            p[i], p[i + 2] = lo, hi - lo


def fit_aspect(view, frame, scales):
    """Centre the largest rectangle that satisfies the final locked scale ratio."""
    if "aspect" not in view or scales is None:
        return
    if {"coordinate", "media", "axis_break"} & view.keys():
        raise ValueError("Aspect needs an unbroken Cartesian frame.")
    ratio = view["aspect"]
    if ratio == "equal":
        axes = [scales[view["layers"][0][d + "_scale"]] for d in "xy"]
        if any(s["transform"] != "linear" for s in axes):
            raise ValueError("Equal aspect requires linear axes.")
        dx, dy = (s["domain"][1] - s["domain"][0] for s in axes)
        ratio = dx / dy
    x, y, w, h = frame["plot_mm"]
    frame["plot_mm"] = inscribe(x, y, w, h, ratio)
    if min(frame["plot_mm"][2:]) < 4:
        raise InsetSizeError("Aspect leaves insufficient space for axes.")


def inset_padding(rule):
    default = 1.5 if "size_mm" in rule else 2.6
    return rule.get("padding_mm", rule.get("resolved_padding_mm", default))


def insert_children(layout, views, scales=None, resolved_margins_mm=None, *, legacy=False):
    frames = {p["view_id"]: p for p in layout["panels"]}
    align_cells(frames, views, legacy)
    for v in views:
        if v["id"] in frames:
            fit_aspect(v, frames[v["id"]], scales)
    children = {v["id"]: v for v in views if "placement" in v}
    while children:
        count = len(children)
        for key, view in list(children.items()):
            rule = view["placement"]
            parent = rule["parent_view"]
            if parent not in frames:
                continue
            px, py, pw, ph = inset_bounds(frames[parent])
            boxed = "box" in rule or "box_mm" in rule
            if len({"box", "box_mm", "size_mm"} & rule.keys()) > 1 or (
                boxed and ("anchor" in rule or "padding_mm" in rule)
            ):
                raise ValueError(
                    "Choose one inset box or an anchor with optional size_mm and padding_mm."
                )
            # Keep the saved, dimensioned placement defaults for v4 replays.
            compact = "zoom_of" in view and not boxed and "size_mm" not in rule
            default = [9, 2, 3, 6] if compact else [13, 2, 2, 10]
            left, top, right, bottom = rule.get(
                "margins_mm", (resolved_margins_mm or {}).get(key, default)
            )
            if any("coupled_x" in a and a["visible"] for a in view["axes"]):
                if "margins_mm" not in rule:
                    top = max(top, bottom, 12)
            if not boxed:
                gap = inset_padding(rule)
                if "size_mm" in rule:
                    w, h = rule["size_mm"]
                elif "anchor" in rule:
                    # Resolve only missing dimensions, keeping room for actual axes.
                    reserve = 2 * rule.get("padding_mm", 2.6)
                    w = min(pw - reserve, max(30 if compact else 36, left + right + 12))
                    h = min(ph - reserve, max(16 if compact else 24, top + bottom + 8))
                else:
                    raise ValueError("Declare one inset box, box_mm, size_mm or anchor.")
                anchor = rule.get("anchor", "bottom-right")
                if anchor == "auto":
                    # A newly added view may be fitted before the first native trial.
                    anchor = rule.get("resolved_anchor", CORNERS[0])
                x = pw - w - gap if anchor.endswith("right") else gap
                y = ph - h - gap if anchor.startswith("bottom") else gap
            elif "box" in rule:
                x, y, w, h = [k * v for k, v in zip(rule["box"], (pw, ph, pw, ph), strict=True)]
            else:
                x, y, w, h = rule["box_mm"]
            if min(x, y) < -1e-8 or x + w > pw + 1e-8 or y + h > ph + 1e-8:
                raise InsetSizeError(f"{key} lies outside {parent} at the selected physical size.")
            if min(left, top, right, bottom) < 0 or min(w - left - right, h - top - bottom) < 4:
                raise ValueError(f"{key} leaves insufficient space for its axes.")
            frames[key] = dict(
                view_id=key,
                row=frames[parent]["row"],
                column=frames[parent]["column"],
                parent_view=parent,
                z_order=rule.get("z_order", 0),
                cell_mm=[px + x, py + y, w, h],
                plot_mm=[px + x + left, py + y + top, w - left - right, h - top - bottom],
                suppressed_axis_ids=[],
                panel_label_mm=None,
            )
            fit_content(view, frames[key], True, legacy=legacy)
            fit_aspect(view, frames[key], scales)
            del children[key]
        if count == len(children):
            raise ValueError("Unresolved inset placement.")
    layout["panels"] = list(frames.values())
    return layout


def paint_order(ir):
    panels = ir["layout"]["panels"]
    by_id = {v["id"]: v for v in ir["views"]}

    def branch(parent):
        for p in sorted(
            (p for p in panels if p.get("parent_view") == parent), key=lambda p: p.get("z_order", 0)
        ):
            yield by_id[p["view_id"]]
            yield from branch(p["view_id"])

    return reversed(list(branch(None)))


CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")


def candidates(spec):
    """Explore complete, collision-free sibling permutations within eight native probes."""
    groups = {}
    for view in spec["views"]:
        rule = view.get("placement", {})
        if rule.get("anchor") == "auto":
            groups.setdefault(rule["parent_view"], []).append(view["id"])
    largest = max(map(len, groups.values()), default=0)
    if largest > 4:
        raise ValueError("At most four automatic corners per parent. Use explicit inset boxes.")
    rounds = [
        (0, 3, 1, 2),
        (1, 2, 0, 3),
        (2, 0, 3, 1),
        (3, 1, 2, 0),
        (3, 0, 2, 1),
        (2, 1, 3, 0),
        (0, 1, 2, 3),
        (3, 2, 1, 0),
    ]
    return [
        {key: CORNERS[order[j]] for siblings in groups.values() for j, key in enumerate(siblings)}
        for order in rounds[: (8 if largest > 1 else 4 if largest else 1)]
    ]


def resolve(spec, choice):
    for view in spec["views"]:
        if view["id"] in choice:
            view["placement"]["resolved_anchor"] = choice[view["id"]]
