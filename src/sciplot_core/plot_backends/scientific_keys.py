"""Lower compact series keys, point captions and polar grids to measured native nodes."""

from math import sin, cos, tau, ceil
from textwrap import wrap

from .figure_marks import coordinates, fraction, graph_path, line_settings, scale_name
from .native_primitives import native_name


def rays(n):
    return [(-sin(tau * i / n), cos(tau * i / n)) for i in range(n)]


def radar_grid(ir, view):
    path = graph_path(view["id"])
    first = view["layers"][0]
    axes = dict(
        positioning="axes", xAxis=scale_name(first["x_scale"]), yAxis=scale_name(first["y_scale"])
    )
    nodes = []

    def polygon(points, color, width, fill=False):
        nodes.append(
            dict(
                type="polygon",
                path=path + f"/radar{len(nodes)}",
                settings=dict(
                    axes,
                    xPos=[p[0] for p in points],
                    yPos=[p[1] for p in points],
                    **line_settings(dict(line_color=color, line_width_pt=width)),
                    **{"Fill/hide": not fill, "Fill/color": color, "Fill/transparency": 82},
                ),
            )
        )

    for layer in view["layers"]:
        if layer.get("closed") and layer.get("visible", True):
            data = coordinates(ir, layer)
            polygon(
                list(zip(data["x"], data["y"], strict=True)),
                layer["marks"][0]["style"]["marker_color"],
                0.9,
                True,
            )
    for x, y in rays(len(first["spokes"])):
        nodes.append(
            dict(
                type="line",
                path=path + f"/spoke{len(nodes)}",
                settings=dict(
                    axes,
                    mode="point-to-point",
                    xPos=[0.0],
                    yPos=[0.0],
                    xPos2=[x],
                    yPos2=[y],
                    **line_settings(dict(line_color="#c7cbd0", line_width_pt=0.35)),
                ),
            )
        )
    for i in range(1, 5):
        polygon([(x * i / 4, y * i / 4) for x, y in rays(len(first["spokes"]))], "#b1b6be", 0.35)
    return nodes


def decorations(ir, view, panel, page):
    from .figure_plan import page_label, _legend_point

    layout = ir["layout"]
    width, height = layout["width_mm"], layout["height_mm"]
    px, py, w, h = panel["plot_mm"]
    layers = [s for s in view["layers"] if s.get("visible", True)]
    wide = width >= 120

    def text(label, x, y, align="left", size=5.5, role="legend", bold=False):
        style = dict(
            view["panel_label_style"],
            font_size_pt=size,
            font_weight="bold" if bold else "normal",
            align_h=align,
            align_v="center",
        )
        page.append(
            page_label(
                f"caption:{view['id']}:{len(page)}",
                label,
                [x, y],
                style,
                layout,
                role=role,
                view_id=view["id"],
                allowed=panel["plot_mm"] if role == "annotation" else panel["cell_mm"],
            )
        )

    def symbol(layer, x, y):
        m = layer["marks"][0]
        style = m["style"]
        if m["type"] == "bar":
            page.append(
                dict(
                    type="rect",
                    path="/page1/" + native_name("swatch", layer["id"]),
                    settings=dict(
                        positioning="relative",
                        xPos=[x / width],
                        yPos=[1 - y / height],
                        width=[3 / width],
                        height=[1.8 / height],
                        **{"Fill/color": style["fill_color"], "Fill/hide": False, "Border/hide": True},
                    ),
                )
            )
        else:
            page.extend(_legend_point(layer["id"], style, [x - 1.5, y - 1.5, 3, 3], layout))

    keys = [s for s in layers if "condition_key" in s]
    for i, layer in enumerate(keys):
        x = px + w * (i + 0.5) / len(keys)
        symbol(layer, x - 3, py / 2)
        text(layer["condition_key"], x - 0.5, py / 2, size=6)
    groups = {}
    for layer in layers:
        if "key_group" in layer:
            groups.setdefault(layer["key_group"], []).append(layer)
    if groups:
        rows = [entry for g in groups for entry in [(g, None), *((s["label"], s) for s in groups[g])]]
        columns = 2 if wide and len(rows) > 14 else 1
        half = ceil(len(rows) / columns)
        split = (
            min(
                [
                    i
                    for i, (_, layer) in enumerate(rows)
                    if not layer and i and max(i, len(rows) - i) <= 14
                ],
                key=lambda i: abs(i - half),
                default=half,
            )
            if columns == 2
            else half
        )
        n = max(split, len(rows) - split)
        dy = min(4.5, (height - 3) / n)
        for i, (name, layer) in enumerate(rows):
            x = width - (46 if wide else 19) + (i >= split) * 23
            y = height / 2 + dy * ((i - split if i >= split else i) - (n - 1) / 2)
            if layer:
                symbol(layer, x + 1.6, y)
            text(name, x + (4 if layer else 0), y, bold=not layer, size=5.3 if wide else 4.6)
    if spokes := view["layers"][0].get("spokes"):
        for (x, y), axis in zip(rays(len(spokes)), spokes, strict=True):
            cx, cy = px + w / 2, py + h / 2
            text(
                f"{axis['outer']:g}",
                cx + x * (w / 2 + 2),
                cy - y * (h / 2 + 2),
                "center",
                4.8,
                role="tick_label",
            )
            lines = [*wrap(axis["name"], 18), f"({axis['unit']})"]
            size = 5.4 if wide else 4.5
            for j, line in enumerate(lines):
                side = abs(x) > 0.8
                u = cx + x * (w / 2 + (6 if wide else 2.5))
                v = cy - y * (h / 2 + 8.7)
                if side:
                    v = cy - y * h / 2 - (6.5 if y >= 0 else -6.5)
                text(
                    line,
                    u,
                    v + (j - (len(lines) - 1) / 2) * size * 0.41,
                    "center",
                    size,
                    role="axis_label",
                )
    if any("point_label" in s for s in layers):
        scales = {s["id"]: s for s in ir["scales"]}
        from sciplot_core.foundation.rectangle_geometry import segment_box_distance

        points = []
        segments = []
        for layer in layers:
            cols = coordinates(ir, layer)
            prev = None
            for a, b in zip(cols["x"], cols["y"], strict=True):
                x = px + w * fraction(a, scales[layer["x_scale"]])
                y = py + h * (1 - fraction(b, scales[layer["y_scale"]]))
                if prev and any(m["type"] == "line" for m in layer["marks"]):
                    segments.append((prev, (x, y)))
                prev = x, y
                if px <= x <= px + w and py <= y <= py + h:
                    points.append((x, y, layer.get("point_label")))
        occupied = [(x, y) for x, y, _ in points]
        for x, y, label in points:
            if label:
                for dx, dy in [
                    (0, -3),
                    (0, 3),
                    (-4, 0),
                    (4, 0),
                    (-4, -3),
                    (4, -3),
                    (-4, 3),
                    (4, 3),
                    (0, -6),
                    (0, 6),
                    (-4, -6),
                    (4, -6),
                    (-6, 0),
                    (6, 0),
                ]:
                    u, v = x + dx, y + dy
                    if (
                        px + 2 <= u <= px + w - 2
                        and py + 1.3 <= v <= py + h - 1.3
                        and all(abs(u - a) > 3.2 or abs(v - b) > 2.4 for a, b in occupied)
                        and all(
                            segment_box_distance(a, b, [u - 1.35, v - 1.12, u + 1.35, v + 1.12]) > 0.2
                            for a, b in segments
                        )
                    ):
                        text(label, u, v, "center", 5, role="annotation")
                        occupied.append((u, v))
                        break
                else:
                    raise ValueError(
                        "No clear position for point label. Enlarge panel or omit point_labels."
                    )
