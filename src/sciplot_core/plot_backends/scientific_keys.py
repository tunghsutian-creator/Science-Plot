"""Lower compact series keys, point captions and polar grids to measured native nodes."""

from sciplot_core.rendering_contract.registry import capabilities, render_value
from .key_layout import Ink, advance
from sciplot_core.plot_layout.physical import template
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
        positioning="axes",
        xAxis=scale_name(first["x_scale"]),
        yAxis=scale_name(first["y_scale"]),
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
                    **{
                        "Fill/hide": not fill,
                        "Fill/color": color,
                        "Fill/transparency": 82,
                    },
                ),
            )
        )

    for layer in view["layers"]:
        if layer.get("closed") and layer.get("visible", True):
            data = coordinates(ir, layer)
            polygon(
                list(zip(data["x"], data["y"], strict=True)),
                layer["marks"][0]["style"]["marker_color"],
                ir["style_provenance"]["radar:outline"]["line_width_pt"]["value"],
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
                    **line_settings(
                        dict(
                            line_color="#c7cbd0",
                            line_width_pt=render_value("radar.grid_width_pt", ir.get("rendering_contract")),
                        )
                    ),
                ),
            )
        )
    for i in range(1, 5):
        polygon(
            [(x * i / 4, y * i / 4) for x, y in rays(len(first["spokes"]))],
            "#b1b6be",
            render_value("radar.grid_width_pt", ir.get("rendering_contract")),
        )
    return nodes


def decorations(ir, view, panel, page):
    from .figure_plan import page_label, _legend_point

    layout = ir["layout"]
    width, height = layout["width_mm"], layout["height_mm"]
    px, py, w, h = panel["plot_mm"]
    layers = [s for s in view["layers"] if s.get("visible", True)]
    wide = width >= 120

    guide = next((g for g in ir["guides"] if g.get("view_id") == view["id"]), None)
    legend = guide["style"] if guide else view["panel_label_style"]
    size = legend["font_size_pt"]
    visible = guide and guide["visible"]
    frame = template(ir.get("rendering_contract"))
    preflight = capabilities(ir.get("rendering_contract")).ink_aware
    row = size * 25.4 / 72 * 1.32

    def text(label, x, y, align="left", role="legend", bold=False):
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

    def stroke(x, y, length, color, weight):
        page.append(
            dict(
                type="line",
                path=f"/page1/keyline{len(page)}",
                settings=dict(
                    positioning="relative",
                    mode="point-to-point",
                    xPos=[x / width],
                    yPos=[1 - y / height],
                    xPos2=[(x + length) / width],
                    yPos2=[1 - y / height],
                    **line_settings(dict(line_color=color, line_width_pt=weight)),
                ),
            )
        )

    def symbol(layer, x, y):
        style = layer["marks"][0]["style"]
        # A condition shared across differently shaped samples has a line key.
        peers = keys.get(layer.get("condition_key"), ())
        show_shape = not layer.get("connected") or len({p["marks"][0]["style"]["marker"] for p in peers}) <= 1
        if show_shape and style.get("marker_opacity", 1):
            page.extend(
                _legend_point(layer["id"], style, [x - 1.5, y - 1.5, 3, 3], layout)
            )
        if layer.get("connected"):
            line = next(
                m["style"]
                for series in layers
                for m in series["marks"]
                if m["type"] == "line"
                and m["style"]["line_color"] == style["marker_color"]
            )
            stroke(x - 2.6, y, 5.2, style["marker_color"], line["line_width_pt"])

    def swatch(x, y, dx, color):
        page.append(
            dict(
                type="rect",
                path="/page1/" + native_name("swatch", str(len(page))),
                settings=dict(
                    positioning="relative",
                    xPos=[(x + dx / 2) / width],
                    yPos=[1 - y / height],
                    width=[dx / width],
                    height=[swatch_height / height],
                    **{"Fill/color": color, "Fill/hide": False, "Border/hide": True},
                ),
            )
        )

    scales = {s["id"]: s for s in ir["scales"]}

    keys, groups, overview, formulas = {}, {}, {}, {}
    for layer in sorted(layers, key=lambda s: s.get("key_rank", 0)) if visible else ():
        if "condition_key" in layer:
            keys.setdefault(layer["condition_key"], []).append(layer)
            if "sample_key" in layer:
                formulas[layer["sample_key"]] = layer["marks"][0]["style"]
        if "overview_key" in layer:
            overview.setdefault(layer["overview_key"], layer)
        if "key_group" in layer:
            group = groups.setdefault(layer["key_group"], {})
            group.setdefault(layer.get("sample_key", layer["label"]), layer)
    if label := layers[0].get("corner_label"):
        text(label, px + w - 2, py + 3, "right", role="panel_label", bold=not frame)
    reserved = None
    if keys or overview:
        leading = (
            next(iter(keys.values()))[0] if keys else next(iter(overview.values()))
        )
        kind = leading["marks"][0]["type"]
        if kind == "bar" and any(
            s["marks"][0].get("baseline", 0) > 0 for r in keys.values() for s in r
        ):
            keys = dict(reversed(keys.items()))
        entries = keys or overview
        dx = 7 if kind != "point" else 5.6 if keys else 2.8
        swatch_height = 1.8
        if formulas:
            dx, swatch_height = render_value("legend.formula_swatch_mm", ir.get("rendering_contract"))
            row = max(row, render_value("legend.formula_pitch_mm", ir.get("rendering_contract")))
        def formula_width(labels):
            # Include gaps only between entries, never after the last glyph.
            return sum(advance(k, legend) + 5 for k in labels) - 1
        widths = [dx + 1 + advance(k, legend) for k in entries]
        title = layers[0].get("condition_title", "")
        capacity = w - 4.5
        pair = bool(formulas and len(entries) == 2 and sum(widths) + 2 <= capacity)
        per = len(formulas) or 1
        while (
            per > 1
            and formula_width(sorted(formulas, key=lambda k: advance(k, legend), reverse=True)[:per])
            > capacity
        ):
            per -= 1
        fw = max(
            (
                formula_width(list(formulas)[j : j + per])
                for j in range(0, len(formulas), per)
            ),
            default=0,
        )
        kw = max(sum(widths) + 2 if pair else max(widths), fw, advance(title, legend))
        kh = row * (
            (1 if pair else len(entries)) + ceil(len(formulas) / per) + bool(title)
        )
        preferred = "bottom-right" if formulas else "top-left"
        reserved = Ink(ir, view, panel["plot_mm"]).place(kw, kh, preferred)
        x0, y0, _, _ = reserved
        first_node = len(page)
        cy = y0 + row / 2
        if title:
            text(title, x0, cy)
            cy += row
        for i, name in enumerate(entries):
            x = x0 + (kw - widths[i] if pair and i else 0)
            if kind == "point":
                symbol(keys[name][0] if keys else overview[name], x + dx / 2, cy)
            else:
                span = dx / len(keys[name])
                for j, item in enumerate(keys[name]):
                    style = item["marks"][0]["style"]
                    swatch(
                        x + j * span,
                        cy,
                        span,
                        style.get("fill_color") or style["line_color"],
                    )
            text(name, x + dx + 1, cy)
            if not pair or i:
                cy += row
        for i, (name, style) in enumerate(formulas.items()):
            if not i % per:
                x = x0
            y = cy + (i // per) * row
            stroke(x + 0.2, y, 3.3, style["line_color"], style["line_width_pt"])
            text(name, x + 4, y)
            x += 5 + advance(name, legend)
        page[first_node].update(key_box_mm=reserved, key_view=view["id"])
    polar = frame and wide and groups and layers[0].get("spokes")
    if groups:
        columns = 2 if wide and max(map(len, groups.values())) > 1 else 1
        if polar:
            columns = 2
        # Keep each heading with its data, and balance each category independently.
        n = sum(1 + ceil(len(g) / columns) for g in groups.values())
        dy = min(3.9, (height - 3) / n)
        reserve = layout.get("figure_guide_bounds_mm")
        available = reserve[2] - 3 if reserve else width - (px + w) - 4.2
        column = max(
            available / columns,
            max(advance(k, legend) + 4 for g in groups.values() for k in g),
        )
        x = width - 1.5 - column * columns
        y = (height - dy * (n - 1)) / 2
        gap, symbol_x, label_x = 0, 1.45, 3.4
        if frame and reserve:
            x, top, block, available_height = reserve
            column = block / columns
            if polar:
                inset, baseline, column, dy, group_step = frame["radar_key_mm"]
                x, y = x - frame["key_column_mm"][0] + inset, baseline - size * 25.4 / 72 * .35
                gap, symbol_x, label_x = group_step - dy, 1, 4
            else:
                y = top + (available_height - dy * (n - 1)) / 2
            if (y - dy / 2 < 0 or y + (n-.5)*dy + (len(groups)-1)*gap > height
                    or not polar and dy*n > available_height):
                raise ValueError("Right legend exceeds the fixed rows. Shorten the list or use a taller canvas.")
        start = y - dy / 2
        for name, items in groups.items():
            if preflight and (x < px + w or x + advance(name, legend) > width - 0.5):
                raise ValueError("Shorten the legend or select a wider panel.")
            text(name, x, y, bold=not frame)
            y += dy
            for i, (label, layer) in enumerate(items.items()):
                a, b = x + (i % columns) * column, y + (i // columns) * dy
                if frame and reserve and advance(label, legend) + label_x > column:
                    raise ValueError(f"Legend entry {label!r} exceeds the fixed column. Shorten the label.")
                symbol(layer, a + symbol_x, b)
                text(label, a + label_x, b)
            y += dy * ceil(len(items) / columns) + gap
        page[-1].update(
            key_box_mm=([x, start, column * columns, y-gap-dy/2-start] if frame else
                        [x, y - dy * n - dy / 2, column * columns, dy * n]),
            key_view=view["id"],
            outside=True,
        )
    if spokes := view["layers"][0].get("spokes"):
        cx, cy = px + w / 2, py + h / 2
        radius = w / 2 / scales[layers[0]["x_scale"]]["domain"][1]
        for (x, y), axis in zip(rays(len(spokes)), spokes, strict=True):
            a, b = cx + x * radius, cy - y * radius
            lines = [*wrap(axis["name"], 18), f"({axis['unit']})"]
            unit = row * 0.9
            align = "left" if x > 0.2 else "right" if x < -0.2 else "center"
            tick = f"{axis['outer']:g}"
            tx = a + x * 1.85
            if preflight:
                extent = advance(tick, legend)
                left = tx - extent * {"left": 0, "center": 0.5, "right": 1}[align]
                limit = width - (column * columns + 1.5 if groups and not wide else 0)
                if left < 0.1 or left + extent > limit - 0.1:
                    raise ValueError("Radar outer values exceed their slot. Shorten units or use 120x55.")
                if polar and len(spokes) == 5 and not x and len(lines) > 2:
                    raise ValueError("Shorten the top axis name to fit its fixed radar label slot.")
            text(tick, tx, b - y * 2.15, align, role="tick_label")
            lw = max(advance(line, legend) for line in lines)
            u = max(
                1 + lw / 2,
                min(
                    cx + x * (radius + 6),
                    width - column * columns - lw / 2 - 3
                    if groups
                    else width - lw / 2 - 1,
                ),
            )
            sign = 1 if y >= 0 else -1
            mid = b - sign * (3.7 + len(lines) * unit / 2)
            if abs(x) > 0.8:
                mid = b - sign * (2.1 + len(lines) * unit / 2)
            mid = max(
                1 + unit * len(lines) / 2, min(mid, height - 1 - unit * len(lines) / 2)
            )
            if polar and len(spokes) == 5:
                # Slots are anchored to the five rays, independent of legend text.
                unit, north, side, south = frame["radar_label_mm"]
                u = cx if not x else (cx + x * (radius + (4 if y > 0 else 10)))
                u = max(0.6 + lw / 2, min(u, reserve[0] - 2 - lw / 2 if groups else width - 1 - lw / 2))
                end = north if not x else side if y > 0 else south
                mid = end - (len(lines) - 1) * unit / 2
            for j, line in enumerate(lines):
                text(
                    line,
                    u,
                    mid + (j - (len(lines) - 1) / 2) * unit,
                    "center",
                    role="axis_label",
                )
    if any("point_label" in s for s in layers):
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
        label_ink = Ink(ir, view, panel["plot_mm"]) if frame else None
        label_boxes = [reserved] if reserved else []
        labeled = set()
        for x, y, label in sorted(points, key=lambda point: point[1]):
            if label and label not in labeled:
                labeled.add(label)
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
                    if label_ink:
                        from sciplot_core.foundation.rectangle_geometry import rectangle_distance
                        half = advance(label, legend)/2 + .15
                        rect = [u-half, v-1.15, 2*half, 2.3]
                        edge, gap = label_ink.gaps(rect)
                        if edge < .3 or gap < .3 or any(
                            rectangle_distance([u-half,v-1.15,u+half,v+1.15],[a,b,a+c,b+d]) < .45
                            for a,b,c,d in label_boxes
                        ):
                            continue
                        label_boxes.append(rect)
                        text(label, u, v, "center", role="annotation")
                        break
                    if (
                        px + 2 <= u <= px + w - 2
                        and py + 1.3 <= v <= py + h - 1.3
                        and not (
                            reserved
                            and reserved[0] - 2 < u < reserved[0] + reserved[2] + 2
                            and reserved[1] - 1 < v < reserved[1] + reserved[3] + 1
                        )
                        and all(
                            abs(u - a) > 3.2 or abs(v - b) > 2.4 for a, b in occupied
                        )
                        and all(
                            segment_box_distance(
                                a, b, [u - 1.35, v - 1.12, u + 1.35, v + 1.12]
                            )
                            > 0.2
                            for a, b in segments
                        )
                    ):
                        text(label, u, v, "center", role="annotation")
                        occupied.append((u, v))
                        break
                else:
                    raise ValueError(
                        "No clear position for point label. Enlarge panel or omit point_labels."
                    )
