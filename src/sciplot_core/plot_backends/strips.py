"""Page-space strip and spine titles with their print clearance boxes."""

from sciplot_core.rendering_contract.registry import ink as pen_width
from .native_primitives import native_name


def headers(view, panel, layout, binding=None):
    from .figure_plan import page_label

    info = view["facet_strip"]
    x, y, w, h = panel["plot_mm"]
    style = dict(
        view["panel_label_style"],
        align_h="center",
        align_v="center",
        font_weight="bold",
        font_size_pt=7.5,
    )
    for side in ("top", "right"):
        if side not in info:
            continue
        box = [x, y - 6.9, w, 5.2] if side == "top" else [x + w + 1.7, y, 5.2, h]
        a, b, u, v = box
        cx, cy = a + u / 2, b + v / 2
        key = view["id"] + ":strip:" + side
        node = page_label(
            key,
            info[side],
            [cx, cy],
            style,
            layout,
            role="panel_label",
            view_id=view["id"],
            angle=0 if side == "top" else 90,
            allowed=box,
        )
        node.update(avoid_mm=box, strip=side)
        yield node
        if info["style"] == "bar":
            width, height = layout["width_mm"], layout["height_mm"]
            yield dict(
                type="rect",
                path="/page1/" + native_name("strip", key),
                role="strip_background",
                view_id=view["id"],
                settings={
                    "positioning": "relative",
                    "xPos": [cx / width],
                    "yPos": [1 - cy / height],
                    "width": [u / width],
                    "height": [v / height],
                    "Fill/hide": False,
                    "Fill/color": "#F0F2F5",
                    "Border/hide": False,
                    "Border/color": "#D5D8DE",
                    "Border/width": f"{pen_width(binding, 'guide.line_width_pt', 0.35):g}pt",
                },
            )


def categories(view, panel, layout, scales):
    from .figure_plan import page_label
    from .figure_marks import fraction

    axis = view["axes"][1]
    style = dict(
        axis["style"],
        align_h="center",
        align_v="center",
        font_size_pt=axis["style"].get("tick_font_size_pt", axis["style"]["font_size_pt"]),
    )
    x, y, w, h = panel["plot_mm"]
    gap = next(p["plot_mm"][0] for p in layout["panels"] if p["view_id"] == "view:right") - x - w
    for j, (tick, label) in enumerate(zip(axis["ticks"], axis["tick_labels"], strict=True)):
        center = y + h * (1 - fraction(tick, scales[axis["scale_id"]]))
        box = [x + w + 0.6, y, gap - 1.2, h]
        node = page_label(
            f"{axis['id']}:category:{j}",
            label,
            [x + w + gap / 2, center],
            style,
            layout,
            role="tick_label",
            view_id=view["id"],
            allowed=box,
        )
        node.update(mirror_label=axis["id"], avoid_mm=box)
        yield node
