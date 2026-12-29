"""Circular vector sectors and true-value tick rings on a common physical radius."""

from sciplot_core.rendering_contract.registry import ink as pen_width
from math import ceil, cos, pi, sin, tan
from sciplot_core.plot_grammar.coordinates import direction
from sciplot_core.plot_grammar.domain_values import linear_ticks
from sciplot_core.plot_grammar.sectors import bounds, partition, radius
from .vector_path import path
from .key_layout import advance


def arc(cx, cy, r, start, stop):
    # At most 30 degrees per cubic. Endpoint position and tangent are exact.
    count = max(1, ceil(abs(stop - start) / (pi / 6)))
    step = (stop - start) / count
    d = r * 4 / 3 * tan(step / 4)
    result = [(cx + r * cos(start), cy - r * sin(start))]
    for i in range(count):
        a, b = start + i * step, start + (i + 1) * step
        x, y = result[-1]
        u, v = cx + r * cos(b), cy - r * sin(b)
        result.extend([(x - d * sin(a), y - d * cos(a)), (u + d * sin(b), v + d * cos(b)), (u, v)])
    return result


def draw(ir, view, panel):
    from .figure_plan import page_label

    coord = view["coordinate"]
    x, y, w, h = panel["plot_mm"]
    left, low, right, top = bounds(coord)
    size = w / (right - left)
    cx, cy = x - left * size, y + top * size
    items = partition(view, ir["datasets"])
    layers = [layer for layer in view["layers"] if layer["visible"]]
    guide = layers[0]
    shapes = []
    captions = []
    base = coord["inner_radius"] * size
    a = coord["start_deg"]
    b = a + coord["span_deg"]
    start, stop = direction(a, coord), direction(b, coord)
    axes = [axis["id"] for axis in view["axes"]]

    def caption(kind, i, text, pos, *, target=axes[0], ink="#171717", align="center", size_pt=6.5):
        style = dict(
            view["axes"][0]["style"],
            align_h=align,
            align_v="center",
            font_size_pt=size_pt,
            color=ink,
            font_weight="normal",
        )
        node = page_label(
            f"{target}:{kind}:{i}",
            text,
            pos,
            style,
            ir["layout"],
            role="tick_label" if target in axes else "legend",
            view_id=view["id"],
            allowed=panel["cell_mm"],
        )
        node.update(
            caption_kind=kind,
            caption_target=target,
            row=i,
            avoid_mm=[*pos, advance(text, style), 2.4],
        )
        if kind == "radial-title":
            node["role"] = "axis_label"
        if kind == "radial":
            node["settings"].update(
                {
                    "Background/hide": False,
                    "Background/color": "#ffffff",
                    "Background/transparency": 10,
                    "margin": "0.5pt",
                }
            )
        captions.append(node)

    def grid(kind, i, pts, width=0.32, cubic=False):
        node = path(
            view,
            guide,
            kind,
            i,
            pts,
            ink="#51565E" if width > 0.4 else "#BDC3CC",
            width=pen_width(ir.get("rendering_contract"), "guide.line_width_pt", width),
            cubic=cubic,
        )
        node["axis_target"] = axes[int(kind == "radial-grid")]
        shapes.append(node)

    # Reserve an angular tick at both endpoints only for an open semicircle.
    step = 30 if size >= 23 else 45
    for i in range(0, coord["span_deg"] + (coord["span_deg"] == 180), step):
        angle = a + i
        t = direction(angle, coord)
        grid("spoke", i, [(cx + r * cos(t), cy - r * sin(t)) for r in (base, size)])
        caption(
            "azimuth", i, f"{angle:g}°", [cx + (size + 4.4) * cos(t), cy - (size + 3.2) * sin(t)]
        )
    if base:
        grid("inner", 0, arc(cx, cy, base, start, stop), 0.45, True)
    limit = coord["radius"]
    ticks = [v for v in linear_ticks([0, limit]) if 0 < v < limit] + [limit]
    prev = size + 6
    for i, value in enumerate(reversed(ticks)):
        r = radius(value, coord) * size
        if prev - r < 3.35:
            continue
        prev = r
        grid("radial-grid", i, arc(cx, cy, r, start, stop), 0.52 if not i else 0.33, True)
        # Print the scale along the central ray, slightly off its stroke.
        t = (start + stop) / 2 if coord["span_deg"] == 180 else pi / 2
        caption(
            "radial",
            i,
            f"{value:.4g}",
            [cx + (r - 1.1) * cos(t) + 2.25 * sin(t), cy - (r - 1.1) * sin(t) + 2.25 * cos(t)],
            target=axes[1],
            size_pt=5.5,
        )
    caption(
        "radial-title",
        0,
        view["axes"][1]["label"],
        [x + w / 2, y + h + 6.4],
        target=axes[1],
        size_pt=7,
    )
    for rank, layer in enumerate(layers):
        style = layer["marks"][0]["style"]
        ink = style["line_color"]
        if coord["sector_legend"]:
            caption(
                "condition",
                rank,
                layer["label"],
                [x + w + 9, y + 3 + rank * 3.8],
                target=layer["id"],
                ink=ink,
                align="left",
            )
        for row, (lo, hi, inner, outer) in enumerate(items[layer["dataset_id"]]):
            if inner == outer:
                continue
            t, u = direction(lo, coord), direction(hi, coord)
            r0, r1 = radius(inner, coord) * size, radius(outer, coord) * size
            pts = arc(cx, cy, r1, t, u)
            back = arc(cx, cy, r0, u, t) if r0 else [(cx, cy)]
            pts.extend((pts[-1], back[0], *back))
            shapes.append(
                path(
                    view,
                    layer,
                    "rose_sector",
                    row,
                    pts,
                    ink=ink,
                    width=style["line_width_pt"],
                    fill=ink,
                    opacity=style["line_opacity"],
                    cubic=True,
                )
            )
    return [*captions, *reversed(shapes)]
