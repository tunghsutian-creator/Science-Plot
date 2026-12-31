"""Native Veusz ornaments in data or physical coordinates."""

from sciplot_core.rendering_contract.registry import ink as pen_width
from math import hypot
from .figure_marks import graph_path, fraction, line_settings
from .native_primitives import native_name


def ornaments(ir, view, panel, graphs, foreground):
    from .figure_plan import page_label

    frame = panel["plot_mm"]
    x, y, w, h = frame
    layout = ir["layout"]
    width, height = layout["width_mm"], layout["height_mm"]
    scales = [
        next(s for s in ir["scales"] if s["id"] == a["scale_id"])
        for a in view["axes"]
        if "coupled_x" not in a
    ]
    parent = graph_path(view["id"])

    def point(pt):
        return x + w * fraction(pt[0], scales[0]), y + h * (1 - fraction(pt[1], scales[1]))

    address = None

    def stroke(name, a, b, *, dash=False, arrow=False, pen=0.85, override=None):
        style = dict(
            line_color="#56565A" if dash else "#161616",
            line_width_pt=pen_width(
                ir.get("rendering_contract"), "guide.line_width_pt", 0.6 if dash or arrow else pen
            ),
            line_style="dashed" if dash else "solid",
        )
        if override:
            style.update({k: override[k] for k in style if k in override})
        foreground.append(
            dict(
                type="line",
                view_id=view["id"],
                decoration_target=address,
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
            "Border/width": f"{pen_width(ir.get('rendering_contract'), 'guide.line_width_pt', 0.6):g}pt",
        }
        graphs.append(
            dict(
                type="rect", path=parent + "/" + name, settings=settings, decoration_target=address
            )
        )

    for i, (xs, ys) in enumerate(view.get("highlights", [])):
        x1, x2 = sorted(fraction(t, scales[0]) for t in xs)
        y1, y2 = sorted(fraction(t, scales[1]) for t in ys)
        if not 0 <= x1 < x2 <= 1 or not 0 <= y1 < y2 <= 1:
            raise ValueError("The inset must zoom into the main axes.")
        rect(f"zoom{i}", x1, 1 - y2, x2, 1 - y1, True)
    if "break_axis" in panel:
        px, py, pw, ph = panel["base_frame"]
        for dim, centers in panel["break_gaps"].items():
            i = "xy".index(dim)
            ax = view["axes"][i]
            for index, middle in enumerate(centers):
                for j, offset in enumerate((-0.62, 0.62)):
                    cx, cy = (px, middle + offset) if i else (middle + offset, py + ph)
                    stroke(f"slash{dim}{index}_{j}", (cx - 0.65, cy + 0.85), (cx + 0.65, cy - 0.85))
                    foreground[-1].update(
                        role="break_slash", axis_target=ax["id"], slash=index * 2 + j
                    )
            pos = [px - 11, py + ph / 2] if i else [px + pw / 2, py + ph + 8]
            foreground.append(
                page_label(
                    ax["id"] + ":break-title",
                    ax["label"],
                    pos,
                    dict(ax["style"], align_h="center", align_v="center"),
                    layout,
                    role="axis_label",
                    angle=-90 if i else 0,
                )
            )
            foreground[-1]["axis_target"] = ax["id"]

    def label(name, text, pos, align="center", angle=0, role="axis_label", size=6):
        style = dict(view["axes"][0]["style"], align_h=align, align_v="center", font_size_pt=size)
        foreground.append(
            page_label(
                view["id"] + ":" + name,
                text,
                pos,
                style,
                layout,
                role=role,
                angle=angle,
                view_id=view["id"],
            )
        )

    if view.get("reference_track"):
        layer = view["layers"][0]
        if layer.get("visible", True):
            label("reference-card", layer["label"], [x + 2.2, y + 2.6], "left", role="annotation")
            foreground[-1].update(
                semantic_id=layer["id"], reference_layer=layer["id"], allowed_bounds_mm=frame
            )
    if "coordinate" in view:
        from .coordinate_axes import grid

        grid(ir, view, frame, graphs, label)
    if "waterfall" in view and view["waterfall"].get("labels") != "inside_baseline":
        right = view["waterfall"].get("labels", "inline") == "right"
        for i, layer in enumerate(view["layers"]):
            if not layer.get("visible", True) or layer["role"] == "guide":
                continue
            curve = ir["display_curves"][layer["marks"][0]["id"]]["curve"]
            px, py = point(
                next(
                    (a, b)
                    for a, b in reversed(list(zip(curve["x"], curve["y"], strict=True)))
                    if None not in (a, b)
                )
            )
            label(
                f"trace-{i}",
                layer["label"],
                [x + w + 1 if right else px - 1, py if right else py - 1.8],
                "left" if right else "right",
            )
    if "color_key" in view and view.get("contour", {}).get("colorbar_visible", True):
        key = view["color_key"]
        levels = key["limits"]
        key_x = x + w + (7.2 if view.get("coordinate", {}).get("kind") == "ternary" else 4)

        def level_y(z):
            return y + h * (levels[-1] - z) / (levels[-1] - levels[0])

        for i, color in enumerate(key["colors"]):
            top, bottom = level_y(levels[i + 1]), level_y(levels[i])
            foreground.append(
                dict(
                    type="rect",
                    path="/page1/" + native_name("swatch", view["id"] + str(i)),
                    view_id=view["id"],
                    role="colorbar",
                    settings={
                        "positioning": "relative",
                        "xPos": [key_x / width],
                        "yPos": [1 - (top + bottom) / (2 * height)],
                        "width": [3 / width],
                        "height": [(bottom - top) / height],
                        "Fill/hide": False,
                        "Fill/color": color,
                        "Border/hide": True,
                    },
                )
            )
        for precision in range(3, 18):
            labels = [f"{v:.{precision}g}" for v in levels]
            if len(set(labels)) == len(levels):
                break
        last = -10
        for i, z in enumerate(levels):
            pos = level_y(z)
            if i and i < len(levels) - 1 and (last - pos < 3.1 or pos - y < 3.1):
                continue
            last = pos
            label(f"scale-{i}", labels[i], [key_x + 2.4, pos], "left", role="colorbar")
        label("scale-title", key["title"], [key_x + 2, y - 2.8], role="colorbar")
    for d in view.get("decorations", []):
        address = f"decoration:{view['id'][5:]}:{d['id']}"
        name = "guide-" + d["id"]
        if d["type"] == "iso_line":
            from sciplot_core.plot_layout.decorations import iso_line
            from .scientific_labels import formula_label

            a, b, pos, angle = iso_line(d, scales, frame)
            stroke(
                name,
                a,
                b,
                override=dict(
                    line_style="dashed",
                    line_color="#7a7f87",
                    line_width_pt=pen_width(
                        ir.get("rendering_contract"), "guide.line_width_pt", 0.5
                    ),
                )
                | d,
            )
            foreground[-1]["iso_segment"] = (a, b)
            if "text" in d:
                label(name, d["text"], pos, angle=angle, role="annotation")
                node = foreground[-1]
                node.update(
                    semantic_id=address,
                    decoration_target=address,
                    allowed_bounds_mm=frame,
                    iso_label=d["text"],
                )
                node["settings"]["label"] = formula_label(d["text"])
                node["settings"]["Text/color"] = d.get("line_color", "#7a7f87")
            continue
        if d["type"] == "peak_callout":
            placement = view.get("peak_callouts", {}).get(d["id"])
            if placement is None:
                continue
            guide = d.get("guide", "tick")
            stroke(
                name,
                *placement["leader_mm"],
                dash=guide == "drop_dashed",
                arrow=guide == "arrow",
                pen=0.6,
            )
            label(name, d["text"], placement["label_mm"], role="annotation")
            foreground[-1].update(
                semantic_id=address, decoration_target=address, allowed_bounds_mm=frame
            )
            continue
        if d["type"] == "bracket":
            left, base = point([d["x1"], d["y"]])
            right, _ = point([d["x2"], d["y"]])
            top = base - d.get("tip_mm", 1.1)
            stroke(name + "a", (left, base), (left, top), pen=0.8)
            stroke(name + "b", (left, top), (right, top), pen=0.8)
            stroke(name + "c", (right, top), (right, base), pen=0.8)
            label(name, d["text"], [(left + right) / 2, top - 1.45], role="annotation")
            foreground[-1].update(
                decoration_target=address,
                bracket_mm=[min(left, right), top, abs(right - left), base - top],
            )
            continue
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
            foreground[-1]["decoration_target"] = address
            continue
        i = "xy".index(d["axis"])
        if d["type"] == "region":
            lo, hi = sorted(fraction(t, scales[i]) for t in d["range"])
            lo, hi = max(0, lo), min(1, hi)
            if lo < hi:
                rect(name, *([0, 1 - hi, 1, 1 - lo] if i else [lo, 0, hi, 1]), False)
                if "label" in d:
                    mid = (lo + hi) / 2
                    pos = [x + w / 2, y + h * (1 - mid)] if i else [x + mid * w, y + h - 2.5]
                    label(name, d["label"], pos, role="annotation")
                    foreground[-1]["decoration_target"] = address
