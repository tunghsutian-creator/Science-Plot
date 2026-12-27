"""Page-space strip titles and their print clearance boxes."""

from .native_primitives import native_name


def headers(view, panel, layout):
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
                    "Border/width": "0.35pt",
                },
            )
