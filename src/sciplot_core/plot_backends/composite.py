"""Native Veusz ornaments in data or physical coordinates."""

from math import hypot
from .figure_marks import graph_path, fraction, line_settings
from .native_primitives import native_name


def ornaments(ir, view, panel, graphs, foreground):
    from .figure_plan import page_label

    plan = ir["composite"]
    if "parent_view" in panel:
        return
    frame = panel["plot_mm"]
    x, y, w, h = frame
    layout = ir["layout"]
    width, height = layout["width_mm"], layout["height_mm"]
    scales = [next(s for s in ir["scales"] if s["id"] == a["scale_id"]) for a in view["axes"]]
    parent = graph_path(view["id"])

    def point(pt):
        return x + w * fraction(pt[0], scales[0]), y + h * (1 - fraction(pt[1], scales[1]))

    def stroke(name, a, b, *, dash=False, arrow=False):
        style = dict(
            line_color="#56565A" if dash else "#161616",
            line_width_pt=0.6 if dash or arrow else 0.85,
            line_style="dashed" if dash else "solid",
        )
        foreground.append(
            dict(
                type="line",
                path="/page1/" + native_name("guide", name + view["id"]),
                settings={
                    "positioning": "relative",
                    "mode": "point-to-point",
                    "xPos": [a[0] / width],
                    "yPos": [1 - a[1] / height],
                    "xPos2": [b[0] / width],
                    "yPos2": [1 - b[1] / height],
                    "arrowright": "arrow" if arrow else "none",
                    "arrowSize": "3.5pt",
                    **line_settings(style),
                },
            )
        )

    def rect(name, left, top, right, bottom, outline):
        settings = {
            "positioning": "relative",
            "clip": True,
            "xPos": [(left + right) / 2],
            "yPos": [1 - (top + bottom) / 2],
            "width": [right - left],
            "height": [bottom - top],
            "Fill/hide": outline,
            "Fill/color": "#648DB5",
            "Fill/transparency": 83,
            "Border/hide": not outline,
            "Border/color": "#555555",
            "Border/style": "dashed",
            "Border/width": "0.6pt",
        }
        graphs.append(dict(type="rect", path=parent + "/" + name, settings=settings))

    inset = plan.get("inset")
    if inset and inset.get("highlight", True):
        x1, x2 = [fraction(t, scales[0]) for t in inset["x"]]
        y1, y2 = [fraction(t, scales[1]) for t in inset["y"]]
        rect("zoom", x1, 1 - y2, x2, 1 - y1, True)
    if "axis_break" in plan and view["id"] == "view:main":
        i = "xy".index(plan["axis_break"]["axis"])
        ax = view["axes"][i]
        px, py, pw, ph = ir["base_frame"]
        for j, offset in enumerate([0.42, 1.98]):
            cx, cy = (px, py + h + offset) if i else (px + w + offset, py + ph)
            stroke(f"slash{j}", (cx - 0.62, cy + 1), (cx + 0.62, cy - 1))
        pos = [3.2, py + ph / 2] if i else [px + pw / 2, height - 2.9]
        foreground.append(
            page_label(
                "break-label",
                ax["label"],
                pos,
                dict(ax["style"], align_h="center", align_v="center"),
                layout,
                role="axis_label",
                angle=-90 if i else 0,
            )
        )
    for j, d in enumerate(plan["decorations"]):
        name = f"guide{j}"
        if d["type"] == "annotation":
            p = point(d["at"])
            if not (x <= p[0] <= x + w and y <= p[1] <= y + h):
                continue
            style = dict(view["axes"][0]["style"], align_h="center", align_v="center")
            if "arrow_to" in d:
                q = point(d["arrow_to"])
                dx, dy = q[0] - p[0], q[1] - p[1]
                if not (x <= q[0] <= x + w and y <= q[1] <= y + h and hypot(dx, dy) > 2):
                    raise ValueError("Arrow must stay within one frame and clear its text.")
                t = 2 / hypot(dx, dy)
                stroke(name, (p[0] + t * dx, p[1] + t * dy), q, arrow=True)
                if abs(dx) > abs(dy):
                    style.update(align_h="right" if dx > 0 else "left")
            foreground.append(
                page_label(
                    name + view["id"],
                    d["text"],
                    p,
                    style,
                    layout,
                    role="annotation",
                    view_id=view["id"],
                    allowed=frame,
                )
            )
            continue
        i = "xy".index(d["axis"])
        if d["type"] == "region":
            lo, hi = [fraction(t, scales[i]) for t in d["range"]]
            lo, hi = max(0, lo), min(1, hi)
            if lo < hi:
                rect(name, *([0, 1 - hi, 1, 1 - lo] if i else [lo, 0, hi, 1]), False)
        else:
            t = fraction(d["value"], scales[i])
            if 0 <= t <= 1:
                a, b = (
                    [(x, y + h * (1 - t)), (x + w, y + h * (1 - t))]
                    if i
                    else [(x + w * t, y), (x + w * t, y + h)]
                )
                stroke(name, a, b, dash=True)
