"""Place native segment captions and connectors in physical plot space."""

from itertools import pairwise

from sciplot_core.plot_grammar.mark_geometry import fraction, coordinates
from sciplot_core.plot_layout.decorations import PT_MM
from sciplot_core.style_values import error_contrast
from .figure_marks import graph_path, scale_name
from .key_layout import advance
from .native_primitives import native_name

CLEARANCE_MM = 1.2


def _caption(ir, view, frame, layer, bar, row, segment, tip, scales, error_low):
    from .figure_plan import page_label

    if bar.get("horizontal"):
        x, y, w, h = frame
        sx, sy = scales
        center = segment["x"]
        left, right = sorted(x + w * fraction(v, sx) for v in (segment["base"], tip))
        top, bottom = sorted(
            y + h * (1 - fraction(center + sign * bar["width_data"] / 2, sy)) for sign in (-1, 1)
        )
        style = dict(
            view["axes"][0]["style"],
            color="#111111",
            font_weight="normal",
            font_size_pt=6.0,
            align_h="center",
            align_v="center",
        )
        margin = CLEARANCE_MM + bar["style"]["border_width_pt"] * PT_MM / 2
        if (
            right - left < advance(segment["text"], style) + 2 * margin
            or bottom - top < 6 * PT_MM * 1.15 + 2 * margin
        ):
            return None
        label = page_label(
            f"{layer['id']}:segment:{row}",
            segment["text"],
            [(left + right) / 2, (top + bottom) / 2],
            style,
            ir["layout"],
            role="annotation",
            view_id=view["id"],
            allowed=[
                left + margin,
                top + margin,
                right - left - 2 * margin,
                bottom - top - 2 * margin,
            ],
        )
        label.update(segment_target=layer["id"], row=row)
        return label
    sx, sy = scales
    x, y, w, h = frame

    def paper_y(v):
        return y + h * (1 - fraction(v, sy))

    center = segment["x"]
    half = bar["width_data"] / 2
    left, right = sorted(x + w * fraction(center + s * half, sx) for s in (-1, 1))
    top, bottom = sorted(map(paper_y, (segment["base"], tip)))
    if left < x or right > x + w or top < y or bottom > y + h:
        return None
    fill = bar["style"]
    pen = fill["border_width_pt"] * PT_MM / 2
    text = segment["text"]
    ink = "#111111"
    if error_contrast(ir["figure"]["background_color"], fill, ink, 4.5)["reverse"]:
        ink = "#ffffff"
    style = dict(
        view["axes"][0]["style"],
        color=ink,
        font_weight="normal",
        font_size_pt=6.0,
        align_h="center",
        align_v="center",
    )
    height = bottom - top
    width = right - left
    margin = CLEARANCE_MM + pen
    if (
        height < style["font_size_pt"] * PT_MM * 1.15 + 2 * margin
        or width < advance(text, style) + 2 * margin
    ):
        return None
    if (
        error_low is not None
        and paper_y(error_low) >= (bottom + top) / 2 - margin - 0.6 * style["font_size_pt"] * PT_MM
    ):
        return None
    label = page_label(
        f"{layer['id']}:segment:{row}",
        text,
        [(left + right) / 2, (top + bottom) / 2],
        style,
        ir["layout"],
        role="annotation",
        view_id=view["id"],
        allowed=[left + pen, top + margin, width - 2 * pen, height - 2 * margin],
    )
    label.update(segment_target=layer["id"], row=row)
    return label


def ornaments(ir, view, panel, graphs, foreground):
    settings = view["stack_bars"]
    scales = {s["id"]: s for s in ir["scales"]}
    groups = {}
    error_lows = {}
    for layer in view["layers"]:
        if "stack_component" not in layer:
            continue
        data = coordinates(ir, layer)
        bar = layer["marks"][0]
        for row, segment in enumerate(bar["stack_rows"]):
            tip = segment["tip"]
            x = segment["x"]
            groups.setdefault(layer["stack_component"], {})[x] = (layer, bar, row, segment, tip)
            if "y_low" in data:
                error_lows[x] = data["y_low"][row]
    for slots in groups.values():
        if settings["segment_labels"] == "auto":
            for x, (layer, bar, row, segment, tip) in slots.items():
                axes = [scales[layer[d + "_scale"]] for d in "xy"]
                label = _caption(
                    ir,
                    view,
                    panel["plot_mm"],
                    layer,
                    bar,
                    row,
                    segment,
                    tip,
                    axes,
                    error_lows.get(x),
                )
                if label:
                    foreground.append(label)
        if not settings["ribbons"]:
            continue
        for a, b in pairwise(slots[k] for k in sorted(slots)):
            layer, bar, row, lo, tip = a
            _, other, _, hi, end = b
            if lo["base"] == tip and hi["base"] == end:
                continue
            left = lo["x"] + bar["width_data"] / 2
            right = hi["x"] - other["width_data"] / 2
            ident = f"{layer['id']}:ribbon:{row}"
            graphs.append(
                dict(
                    type="polygon",
                    path=graph_path(view["id"]) + "/" + native_name("ribbon", ident),
                    view_id=view["id"],
                    semantic_id=ident,
                    role="ribbon",
                    settings={
                        "positioning": "axes",
                        "xAxis": scale_name(layer["x_scale"]),
                        "yAxis": scale_name(layer["y_scale"]),
                        ("yPos" if bar.get("horizontal") else "xPos"): [left, right, right, left],
                        ("xPos" if bar.get("horizontal") else "yPos"): [
                            lo["base"],
                            hi["base"],
                            end,
                            tip,
                        ],
                        "Fill/color": bar["style"]["fill_color"],
                        "Fill/hide": False,
                        "Fill/transparency": 80,
                        "Line/hide": True,
                    },
                )
            )


def audit(nodes, observations, report):
    """Confirm the reserved gap from measured Veusz glyph bounds at publication DPI."""
    allowed = {n["semantic_id"]: n["allowed_bounds_mm"] for n in nodes if "segment_target" in n}
    if not allowed:
        return
    gaps = {}
    for item in observations:
        key = item["semantic_id"]
        if key not in allowed:
            continue
        _, top, _, height = allowed[key]
        _, y, _, h = item["bounds_mm"]
        gap = CLEARANCE_MM + min(y - top, top + height - y - h)
        if gap < CLEARANCE_MM:
            report["hard"].append(dict(code="stack_label_clearance", semantic_id=key, gap_mm=gap))
        gaps[key] = gap
    for key in allowed.keys() - gaps.keys():
        report["hard"].append(dict(code="expected_text_not_measured", semantic_id=key))
    report["stack_label_clearance_mm"] = gaps
