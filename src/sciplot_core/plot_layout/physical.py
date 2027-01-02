"""Page regions in millimetres, independent of measured values and legend lengths."""

from sciplot_core.rendering_contract.registry import contract_value


def template(binding):
    return contract_value("layout.frame", binding)


def regions(frame, canvas, margins, first, with_key, column, *, projection_height=None):
    width, height = canvas["width_mm"], canvas["height_mm"]
    side = None
    if first.get("facet"):
        margins = dict(zip(("left", "top", "right", "bottom"), frame["facet_mm"][:4], strict=True))
    if "key_group" in first:
        if width >= 2 * column and with_key:
            left, top, right, bottom = frame["key_column_mm"]
            side = [
                column + left,
                top,
                width - column - left - right,
                height - top - bottom,
            ]
            margins["right"] += width - column
        elif width < 2 * column:
            margins["right"] = 21
    if "spokes" in first:
        cx, cy, _ = frame["radar_mm"]
        half = 25 if width >= 2 * column else 17
        if projection_height is not None:
            # Preserve the house label allowances. The key takes one column
            # only when visible. Extra width and height can enlarge the disc.
            wide = width >= 2 * column
            key = with_key and "key_group" in first
            slot = width - (column if wide else 21) if key else width
            if side:
                side[0] += slot - column
                side[2] -= slot - column
            if not wide:
                cx, cy, _ = frame["radar_single_mm"]
            reference = column - 21 if key and not wide else column
            if not key:
                cx = column / 2
            return dict(
                left=cx - half,
                right=width - slot + reference - cx - half,
                top=cy - half,
                bottom=projection_height - cy - half,
            ), side
        if "key_group" not in first:
            cx = width / 2
        elif width < 2 * column:
            cx, cy, _ = frame.get("radar_single_mm", [19, cy, 0])
        margins = dict(
            left=cx - half,
            right=width - cx - half,
            top=cy - half,
            bottom=height - cy - half,
        )
    return margins, side


def standard_frame(spec, view):
    """The v5 single Cartesian template has one fixed frame per house grid size."""
    from sciplot_core.rendering_contract.registry import unified

    layout = spec["layout"]
    binding = spec.get("rendering_contract")
    if (
        not unified(binding)
        or spec.get("journal") not in (None, "house")
        or len(spec["composition"]["cells"]) != 1
        or {"placement", "coordinate", "media", "aspect", "axis_break", "continuous", "bubble"}
        & view.keys()
        or any({"spokes", "key_group", "facet"} & layer.keys() for layer in view["layers"])
        or any(
            a["side"] in ("right", "top") or len(a.get("label_lines", [])) > 1 for a in view["axes"]
        )
    ):
        return False
    first, step, last = contract_value("canvas.auto_width_mm", binding)
    height = contract_value("canvas.height_mm", binding)
    return layout["width_mm"] in range(first, last + 1, step) and layout["height_mm"] in (
        height,
        2 * height + 2.5,
    )


def reserve_fixed_grid(fig):
    """Reserve a uniform exponent lane on new fully enumerated categorical grids."""
    spec = fig["spec"]
    layout = spec["layout"]
    if len(spec["views"]) != 1 or {"outer_margins_mm", "resolved_margins_mm"} & layout.keys():
        return
    view = spec["views"][0]
    axes = {axis["side"]: axis for axis in view["axes"]}
    if (
        "tick_labels" not in axes.get("bottom", {})
        or axes.get("left", {}).get("ticks_mode") != "fixed"
        or not axes["left"]["ticks"]
        or "tick_labels" in axes["left"]
    ):
        return
    binding = spec["rendering_contract"]
    canvas = dict(
        width_mm=fig.get("fixed_width_mm", contract_value("canvas.width_mm", binding)),
        height_mm=fig["height_mm"],
    )
    if standard_frame(dict(spec, layout=canvas), view):
        # The same allowance for every magnitude. Freeze it before the first fit
        # so that both the planning and rendering paths use that exact frame.
        margins = [
            contract_value("frame." + side + "_mm", binding)
            for side in ("left", "top", "right", "bottom")
        ]
        margins[0] += 6.0
        layout["resolved_margins_mm"] = {view["id"]: margins}


def projection(spec, properties, *, view, plot_size=None):
    """Return (axis lengths, low/high insets). Keep explicit per-axis policies intact."""
    if not spec.get("publication_spacing"):
        return None
    layers = [layer for layer in view["layers"] if layer.get("visible", True)]
    if (
        not layers
        or view.get("display_stack")
        and not any(d["type"] == "peak_callout" for d in view.get("decorations", []))
        or "spokes" in layers[0]
    ):
        return None
    marks = {m["type"] for layer in layers for m in layer["marks"]}
    if "scalar_grid" in marks:
        return None

    def value(name):
        return properties[name]

    frame = value("layout.frame")
    from sciplot_core.plot_grammar.house import resolved_layout_input

    layout, margins = resolved_layout_input(spec)
    key = any(g["visible"] for g in spec["guides"])
    first = layers[0]
    margins, _ = regions(frame, layout, margins, first, key, value("canvas.width_mm"))
    from .decorations import extra_title_mm

    for axis in view["axes"]:
        margins[axis["side"]] += extra_title_mm(axis, value("font.size_pt"))
    w = layout["width_mm"] - margins["left"] - margins["right"]
    h = layout["height_mm"] - margins["top"] - margins["bottom"]
    if plot_size:
        w, h = plot_size
    if "aspect" in view and view["aspect"] != "equal":
        h = min(h, w / view["aspect"])
        w = h * view["aspect"]
    x, y = (
        next(s["quantity"] for s in spec["scales"] if s["id"] == first[d + "_scale"]) for d in "xy"
    )
    rows = (
        len({s["condition_key"] for s in layers if "condition_key" in s and "sample_key" not in s})
        if key
        else 0
    )
    row_height = value("legend.font_size_pt") * 25.4 / 72 * 1.32
    reserve = None
    if "bar" in marks:
        top = (
            max(frame["condition_top_mm"], 4.4 + row_height * rows) if rows else frame["bar_top_mm"]
        )
        if "stack_bars" in view:
            from .decorations import guide_metrics

            for guide in spec["guides"]:
                if (
                    guide.get("view_id") == view["id"]
                    and guide["visible"]
                    and guide["type"] == "legend"
                ):
                    entries = [s["legend"] for s in layers if s["legend"]["visible"]]
                    style = {"font_size_pt": value("legend.font_size_pt"), **guide["style"]}
                    _, height, inset = guide_metrics(dict(guide, entries=entries, style=style))
                    top = max(top, height + inset + value("legend.curve_clearance_mm"))
        pad = [0, 0, 0, top]
        if (
            spec["composition"].get("weight_basis") == "plot"
            and view.get("align")
            and "category" not in (x, y)
            and not rows
            and not key
        ):
            # A short numeric frequency axis has no categorical heading lane.
            # Its independent positions still participate in the shared extent.
            horizontal = any(
                m.get("horizontal")
                for layer in layers
                for m in layer["marks"]
                if m["type"] == "bar"
            )
            pad = [0, min(2.0, w * 0.15), 0, 0] if horizontal else [0, 0, 0, min(2.0, h * 0.15)]
    elif "boxplot" in marks:
        pad = frame["box_mm"]
    elif x == "category" or any("point_label" in layer for layer in layers):
        b = frame["category_bottom_mm"]
        pad = [*frame["point_mm"][:2], b, frame["condition_top_mm"] if rows else b]
    elif "overview_key" in first or "key_group" in first:
        pad = frame["comparison_mm"].copy()
        if key and "overview_key" in first:
            count = len({s["overview_key"] for s in layers})
            reserve = (count * row_height, 0, 0)
    elif x == "molar_mass" or y == "distribution":
        pad = frame["peak_mm"]
    elif y in {"offset_heat_flow", "heat_flow"}:
        pad = frame["spectrum_mm"]
    elif x == "thickness_position":
        pad = frame["profile_mm"]
    elif x == "strain" or "point" in marks:
        pad = frame["point_mm"].copy()
    else:
        pad = frame["curve_mm"]
    if rows and "point" in marks:
        reserve = (rows * row_height, *frame["point_correction_mm"])
    pad = list(pad)
    pt = 25.4 / 72
    half_axis = value("axis.line_width_pt") * pt / 2
    for i, dim in enumerate("xy"):
        ink = value("line.width_pt") / 2
        for layer in layers:
            for mark in layer["marks"]:
                style = mark["style"]
                if mark["type"] == "point" and "size" in layer["mappings"]:
                    ink = max(ink, view["bubble"]["size_range_pt"][1] / 2)
                elif mark["type"] == "point":
                    ink = max(
                        ink,
                        style.get(
                            "marker_size_pt",
                            (value("marker.diameter_pt") - value("marker.line_width_pt")) / 2,
                        )
                        + style.get("marker_line_width_pt", value("marker.line_width_pt")) / 2,
                    )
                if mark["type"] == "errorbar":
                    ink = max(
                        ink,
                        (
                            style.get("cap_width_pt", value("errorbar.adapter_cap_width_pt")) / 2
                            if ("y_low" if dim == "x" else "x_low") in layer["mappings"]
                            else 0
                        )
                        + style.get("line_width_pt", value("errorbar.line_width_pt")) / 2,
                    )
                ink = max(ink, style.get("line_width_pt", 0) / 2)
        gap = (
            frame["spectrum_end_mm"]
            if i == 0 and y in {"offset_heat_flow", "heat_flow"}
            else frame["data_gap_mm"]
        )
        for j in (2 * i, 2 * i + 1):
            pad[j] = max(pad[j], half_axis + gap + pt * ink)
    if any("comparison_labels" in layer for layer in layers):
        start, space = (0, 12) if view.get("orientation") == "horizontal_bars" else (2, 7)
        for j in (start, start + 1):
            pad[j] = max(pad[j], space)
    if view.get("reference_track"):
        # A fixed strip above the strongest stick holds the native card title.
        pad[2:] = [0.6, 5.1]
    peaks = [d for d in view.get("decorations", []) if d["type"] == "peak_callout"]
    if peaks:
        headroom = max(d.get("offset_mm", [0, 3.5])[1] for d in peaks)
        pad[3] = max(pad[3], headroom + 3.2 + min(3, len(peaks) - 1) * 3.8)
    bridges = [d for d in view.get("decorations", []) if d["type"] == "bracket"]
    for bridge in bridges:
        pad[3] = max(pad[3], bridge.get("tip_mm", 1.1) + 3.8)
    result = {
        "x": (w, *pad[:2]),
        "y": (h, *pad[2:]),
        "phase_anchor_fraction": frame.get("phase_anchor_fraction", 0),
    }
    if reserve:
        height, below, above = reserve
        # A top legend can use the full width. Leave one physical pen budget
        # around it only if the extrema would actually enter that band.
        threshold = (
            height
            + value("legend.edge_padding_mm")
            + half_axis
            + frame["key_pad_mm"]
            + value("legend.curve_clearance_mm")
            + pt * ink
        )
        result["top_key"] = (threshold, below, above)
    return result


def key_correction(size, spec, scale, geometry, values):
    """One vertical adjustment. Only observations beneath an overview key constrain it."""
    from sciplot_core.plot_grammar.mark_geometry import fraction
    from .decorations import text_width_mm

    if scale["direction"] == "descending":
        return None
    length, low, high = size["y"]
    threshold, below, above = size["top_key"]
    peak = max(values)
    layers = [s for v in spec["views"] for s in v["layers"] if s["y_scale"] == scale["id"]]
    if "overview_key" in layers[0]:
        sx = next(s for s in spec["scales"] if s["id"] == layers[0]["x_scale"])
        font = contract_value("legend.font_size_pt", spec["rendering_contract"])
        right = 8.5 + max(text_width_mm(s["overview_key"], font) for s in layers)
        local = [
            y
            for s in layers
            for item in geometry[s["id"]]
            for x, y in item.points
            if size["x"][0] * fraction(x, sx) <= right
        ]
        if not local:
            return None
        peak = max(local)
    if (1 - fraction(peak, scale)) * length >= threshold:
        return None
    bottom = min(values)
    if bottom < peak < max(values):
        ratio = fraction(peak, dict(scale, domain=[bottom, max(values)]))
        threshold = length - low - (length - low - threshold) / ratio
    return length, low + below, max(high + above, threshold + 0.1)


def curve_key_correction(size, spec, scale, geometry):
    """One bounded reserve for an automatic line key with no free edge position."""
    from itertools import pairwise
    from math import ceil
    from sciplot_core.plot_grammar.mark_geometry import fraction, visible_mark
    from .clearance import Clearance
    from .decorations import PT_MM
    from sciplot_core.rendering_contract.native_key_budget import native_key_budget

    layers = [
        s
        for v in spec["views"]
        for s in v["layers"]
        if s["y_scale"] == scale["id"] and s.get("visible", True)
    ]
    keys = [g for g in spec["guides"] if g["visible"] and g["location"] == "inside-best"]
    if (
        len(keys) != 1
        or scale["direction"] == "descending"
        or len(spec["scales"]) != 2
        or any("condition_key" in s or "key_group" in s or "overview_key" in s for s in layers)
        or any(m["type"] not in {"line", "rule"} for s in layers for m in s["marks"])
    ):
        return
    (key,) = keys
    names = [
        key["labels"].get(s["id"], s["legend"]["label"])
        for s in layers
        if s["legend"]["visible"] and (not key["layer_ids"] or s["id"] in key["layer_ids"])
    ]
    if not names:
        return
    binding = spec["rendering_contract"]

    def value(k):
        return contract_value(k, binding)

    frame = value("layout.frame")
    w, (h, low, high) = size["x"][0], size["y"]
    axis = value("axis.line_width_pt") * PT_MM / 2
    edge, gap = value("legend.edge_padding_mm"), value("legend.curve_clearance_mm")
    cols = min(key["columns"], len(names))
    font = key["style"].get("font_size_pt", value("legend.font_size_pt"))
    # A full-cell budget for spaces and punctuation would move data even
    # when the native legend already fits. Only retry for a crowded frame.
    cells = max(sum(0.5 if c in " /.,:;!|il" else 1 for c in n) for n in names)
    kw, kh, _ = native_key_budget(
        label_cells=cells,
        labels=names if "native_layout" in key else None,
        font_size_pt=font,
        columns=cols,
        rows=ceil(len(names) / cols),
        key_length_mm=key["style"].get("key_length_mm", value("legend.key_length_mm")),
        frame_visible=key["style"].get("frame_visible", value("legend.frame_visible")),
        margin_size=key["style"].get("margin_size", value("legend.margin_font_fraction")),
    )
    pad = edge + axis + frame["key_pad_mm"]
    if kw + 2 * pad > w or kh + 2 * pad > h:
        return
    sx = next(s for s in spec["scales"] if s["dimension"] == "x")
    segments = []
    for layer in layers:
        marks = {m["id"]: m for m in layer["marks"]}
        for item in geometry[layer["id"]]:
            mark = marks[item.mark_id]
            if not visible_mark(mark["type"], mark["style"]):
                continue
            r = mark["style"].get("line_width_pt", value("line.width_pt")) * PT_MM / 2
            if item.kind == "horizontal":
                y = h * (1 - fraction(item.points[0][1], scale))
                segments.append((0, y, w, y, r))
            elif item.kind == "vertical":
                x = w * fraction(item.points[0][0], sx)
                segments.append((x, 0, x, h, r))
            else:
                points = (
                    (w * fraction(x, sx), h * (1 - fraction(y, scale))) for x, y in item.points
                )
                segments.extend((*a, *b, r) for a, b in pairwise(points))
    ink = Clearance((0, 0, w, h), frame, axis, edge, gap, segments)
    if ink.gaps(ink.place(kw, kh, "top-right"))[1] >= gap:
        return
    desired = pad + kh + gap + max(seg[-1] for seg in segments) + 0.15
    top = min(high + frame["legend_retry_mm"], desired)
    if high < top < h - low:
        return h, low, top


def scale_budgets(spec, properties):
    """A shared domain must leave enough physical room in every participating frame."""
    sizes = {}
    if len(spec["views"]) > 1 or "bubble" in spec["views"][0] or "continuous" in spec["views"][0]:
        from sciplot_core.plot_grammar.house import resolved_layout_input
        from .solver import solve_layout
        from .decorations import VISIBLE_POLICIES
        from .placements import insert_children

        layout, margins = resolved_layout_input(spec)
        frames = solve_layout(
            {**spec["composition"], **layout},
            [v for v in spec["views"] if "placement" not in v],
            [],
            [],
            panel_margins_mm=margins,
            secondary_axis_policy=spec.get("axis_layout_policy"),
            axis_defaults={
                "tick_length_pt": properties["axis.major_tick_length_pt"],
                "font_size_pt": properties["font.size_pt"],
            },
            resolved_margins_mm=spec["layout"].get("resolved_margins_mm"),
        )
        insert_children(
            frames,
            spec["views"],
            resolved_margins_mm=spec["layout"].get("resolved_margins_mm"),
            legacy=spec.get("axis_layout_policy") not in VISIBLE_POLICIES,
        )
        sizes = {p["view_id"]: p["plot_mm"][2:] for p in frames["panels"]}
    budgets = {}
    for view in spec["views"]:
        size = projection(spec, properties, view=view, plot_size=sizes.get(view["id"]))
        if not size:
            continue
        for axis in view["axes"]:
            key = axis["scale_id"]
            dim = "x" if axis["side"] in {"bottom", "top"} else "y"
            if key not in budgets:
                budgets[key] = dict(size)
            else:
                a, b = budgets[key][dim], size[dim]
                budgets[key][dim] = (min(a[0], b[0]), max(a[1], b[1]), max(a[2], b[2]))
    return budgets


def couple_axes(spec, budgets, ticks, geometries):
    """Expand automatic scales symmetrically. Shared or locked scales keep their domains."""
    from collections import Counter
    from sciplot_core.plot_grammar.domain_values import linear_ticks
    from sciplot_core.plot_grammar.mark_geometry import extent_values

    scales = {s["id"]: s for s in spec["scales"]}
    counts = Counter(
        a["scale_id"] for v in spec["views"] for a in v["axes"] if "coupled_x" not in a
    )
    for view in spec["views"]:
        if view.get("aspect") != "equal":
            continue
        axes = []
        for dim in "xy":
            ids = {layer[dim + "_scale"] for layer in view["layers"]}
            if len(ids) != 1:
                raise ValueError("Equal aspect needs a single pair of axes.")
            s = scales[ids.pop()]
            if s["transform"] != "linear":
                raise ValueError("Equal aspect requires linear axes.")
            low, high = s["domain"]
            if any(
                not low <= v <= high
                for layer in view["layers"]
                if layer.get("visible", True)
                for v in extent_values(geometries[layer["id"]], dim)
            ):
                raise ValueError("Equal aspect limits exclude measurements.")
            axes.append(s)
        if any(s["id"] not in budgets for s in axes):
            continue
        w, h = (budgets[s["id"]][s["dimension"]][0] for s in axes)
        dx, dy = (s["domain"][1] - s["domain"][0] for s in axes)
        scale, span = (axes[0], dy * w / h) if w / dx > h / dy else (axes[1], dx * h / w)
        if counts[scale["id"]] > 1 or any(
            scale["domain_rule"][k]["mode"] == "fixed" for k in ("minimum", "maximum")
        ):
            continue
        lo, hi = scale["domain"]
        gap = max(0, (span - (hi - lo)) / 2)
        scale["domain"] = [lo - gap, hi + gap]
        ticks[scale["id"]] = linear_ticks(scale["domain"])


def expanded_axis(scale, domain, ticks, clearance):
    """Apply a measured bound after automatic fitting without converting it to a lock."""
    from sciplot_core.plot_grammar.domain_values import linear_ticks, numeric_axis

    result = list(domain)
    for i, key in enumerate(("minimum", "maximum")):
        if key in clearance and scale["domain_rule"][key]["mode"] == "auto":
            result[i] = (max if i else min)(domain[i], clearance[key])
    if result == domain:
        return domain, ticks
    if scale["transform"] == "log":
        return numeric_axis(
            result,
            transform="log",
            dimension=scale["dimension"],
            minimum=result[0],
            maximum=result[1],
        )
    return result, linear_ticks(result)


def crowded_keys(spec, measured, *, retry=False):
    """Reflow only automatic curve keys after native packing and edge search."""
    for guide in spec["guides"]:
        if not guide["visible"] or guide.get("location") != "inside-best":
            continue
        key = guide.get("view_id")
        gap = measured.get(key, {}).get("data_mm")
        target = contract_value("legend.curve_clearance_mm", spec["rendering_contract"])
        if gap is None or gap >= (target if retry else 1.0):
            continue
        view = next(v for v in spec["views"] if v["id"] == key)
        layers = [
            s for s in view["layers"] if s.get("visible", True) and s["role"] == "measurement"
        ]
        if not layers or not any(m["type"] == "line" for s in layers for m in s["marks"]):
            continue
        if len({s["y_scale"] for s in layers}) != 1 or "coordinate" in view:
            continue
        scale = next(s for s in spec["scales"] if s["id"] == layers[0]["y_scale"])
        wrap = (
            guide.get("native_layout") == "auto"
            and guide["columns"] == 1
            and measured[key].get("columns", 1) == 1
        )
        if not wrap and scale["domain_rule"]["maximum"]["mode"] != "auto":
            continue
        yield dict(
            code="crowded_curve_key",
            guide_id=guide["id"],
            wrap_width_mm=2 * measured[key]["rect_mm"][2] if wrap else None,
            view_id=key,
            scale_id=scale["id"],
            edge="bottom" if scale["direction"] == "descending" else "top",
            deficit_mm=target - gap,
        )


def next_bound(scale, length, deficit, edge, *, fine=False):
    """Invert the measured gap in projected coordinates. Limit one step to 35%."""
    from math import ceil, floor, log10
    from sciplot_core.plot_grammar.domain_values import linear_ticks

    lo, hi = scale["domain"]
    log = scale["transform"] == "log"
    if log:
        lo, hi = log10(lo), log10(hi)
    span = hi - lo
    extra = span * min(0.35, deficit / max(length - deficit, 0.01))
    ticks = linear_ticks([lo, hi])
    unit = ticks[1] - ticks[0] if len(ticks) >= 2 else span / 5
    if fine:
        unit /= 4
    if edge == "maximum":
        target = min(hi + 0.35 * span, ceil((hi + extra) / unit) * unit)
    else:
        target = max(lo - 0.35 * span, floor((lo - extra) / unit) * unit)
    return 10**target if log else target


def facet_bounds(i, n, ir):
    frame = template(ir.get("rendering_contract"))
    if frame:
        w = ir["layout"]["panels"][0]["plot_mm"][2]
        gap = frame["facet_mm"][4] / w
        tile = (1 - gap * (n - 1)) / n
        if tile * w < 15:
            needed = 15 * n + frame["facet_mm"][4] * (n - 1)
            raise ValueError(
                f"{n} profile labels need {needed:g} mm of plot width, have {w:g} mm. "
                f"Increase panel width by at least {needed - w:g} mm or use fewer facets."
            )
        start = i * (tile + gap)
        return start, min(1.0, start + tile)
    gap = 0.09 / (n - 1)
    start = i * (0.91 / n + gap)
    return start, start + 0.91 / n


def profile_window(ir, xs, domain):
    """Restrict new horizontal bands to their own sampled interval."""
    from .decorations import physical_projection

    if not physical_projection(ir):
        return domain
    low, high = max(domain[0], xs[0]), min(domain[1], xs[-1])
    if low >= high:
        raise ValueError(
            f"Profile span [{xs[0]:g}, {xs[-1]:g}] has no width inside x limits {domain}."
        )
    return low, high
