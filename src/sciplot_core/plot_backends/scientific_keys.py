"""Lower compact series keys, point captions and polar grids to measured native nodes."""

from sciplot_core.rendering_contract.registry import render_value
from .key_layout import Ink, advance
from sciplot_core.plot_layout.decorations import physical_projection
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
                            line_width_pt=render_value(
                                "radar.grid_width_pt", ir.get("rendering_contract")
                            ),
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


class _PanelKeys:
    """Draw one view's native keys and captions against the same physical frame."""

    def __init__(self, ir, view, panel, page):
        self.ir, self.view, self.panel, self.page = ir, view, panel, page
        self.layout = self.ir["layout"]
        self.width, self.height = self.layout["width_mm"], self.layout["height_mm"]
        self.layers = [s for s in self.view["layers"] if s.get("visible", True)]
        self.wide = self.width >= 120

        guide = next((g for g in self.ir["guides"] if g.get("view_id") == self.view["id"]), None)
        self.legend = guide["style"] if guide else self.view["panel_label_style"]
        self.size = self.legend["font_size_pt"]
        visible = guide and guide["visible"]
        self.frame = template(self.ir.get("rendering_contract"))
        self.row = self.size * 25.4 / 72 * 1.32
        self.scales = {s["id"]: s for s in self.ir["scales"]}

        self.keys, self.groups, self.overview, self.formulas = {}, {}, {}, {}
        for layer in sorted(self.layers, key=lambda s: s.get("key_rank", 0)) if visible else ():
            if "condition_key" in layer:
                self.keys.setdefault(layer["condition_key"], []).append(layer)
                if "sample_key" in layer:
                    self.formulas[layer["sample_key"]] = layer["marks"][0]["style"]
            if "overview_key" in layer:
                self.overview.setdefault(layer["overview_key"], layer)
            if "key_group" in layer:
                group = self.groups.setdefault(layer["key_group"], {})
                group.setdefault(layer.get("sample_key", layer["label"]), layer)
        self.polar = self.frame and self.wide and self.groups and self.layers[0].get("spokes")
        self.reserved = None
        self.group_width = 0

    def text(self, label, x, y, align="left", role="legend", bold=False):
        from .figure_plan import page_label

        style = dict(
            self.view["panel_label_style"],
            font_size_pt=self.size,
            font_weight="bold" if bold else "normal",
            align_h=align,
            align_v="center",
        )
        self.page.append(
            page_label(
                f"caption:{self.view['id']}:{len(self.page)}",
                label,
                [x, y],
                style,
                self.layout,
                role=role,
                view_id=self.view["id"],
                allowed=self.panel["plot_mm"] if role == "annotation" else self.panel["cell_mm"],
            )
        )

    def stroke(self, x, y, length, color, weight):
        self.page.append(
            dict(
                type="line",
                path=f"/page1/keyline{len(self.page)}",
                settings=dict(
                    positioning="relative",
                    mode="point-to-point",
                    xPos=[x / self.width],
                    yPos=[1 - y / self.height],
                    xPos2=[(x + length) / self.width],
                    yPos2=[1 - y / self.height],
                    **line_settings(dict(line_color=color, line_width_pt=weight)),
                ),
            )
        )

    def symbol(self, layer, x, y):
        from .figure_plan import _legend_point

        style = layer["marks"][0]["style"]
        # A condition shared across differently shaped samples has a line key.
        peers = self.keys.get(layer.get("condition_key"), ())
        show_shape = (
            not layer.get("connected")
            or len({p["marks"][0]["style"]["marker"] for p in peers}) <= 1
        )
        if show_shape and style.get("marker_opacity", 1):
            self.page.extend(
                _legend_point(
                    layer["id"],
                    style,
                    [x - 1.5, y - 1.5, 3, 3],
                    self.layout,
                    self.ir.get("rendering_contract"),
                )
            )
        if layer.get("connected"):
            # A sparse or hidden group can leave isolated points with no path.
            line = next(
                (
                    m["style"]
                    for series in self.layers
                    for m in series["marks"]
                    if m["type"] == "line" and m["style"]["line_color"] == style["marker_color"]
                ),
                None,
            )
            if line:
                self.stroke(x - 2.6, y, 5.2, style["marker_color"], line["line_width_pt"])

    def swatch(self, x, y, dx, color, swatch_height):
        self.page.append(
            dict(
                type="rect",
                path="/page1/" + native_name("swatch", str(len(self.page))),
                settings=dict(
                    positioning="relative",
                    xPos=[(x + dx / 2) / self.width],
                    yPos=[1 - y / self.height],
                    width=[dx / self.width],
                    height=[swatch_height / self.height],
                    **{"Fill/color": color, "Fill/hide": False, "Border/hide": True},
                ),
            )
        )

    def _bubbles(self, key):
        from sciplot_core.plot_grammar.continuous import diameter, bubble_width
        from sciplot_core.plot_layout.decorations import PT_MM

        px, py, w, h = self.panel["plot_mm"]
        x = (
            px
            + w
            + (
                16
                if self.view.get("continuous", {}).get(
                    "colorbar_visible", "continuous" in self.view
                )
                else 2.5
            )
        )
        if self.view.get("coordinate", {}).get("kind") == "cartesian_3d":
            x += 6.5
        width = bubble_width(key)
        span = key["size_range_pt"][1] * PT_MM
        labels = key["size_ticks"]
        pitch = max(span + 1.3, self.row + 0.75)
        title = wrap(key["title"], max(6, int(width / 1.5)), break_long_words=False)
        height = len(title) * self.row + len(labels) * pitch + 1
        if height > h:
            raise ValueError("The calibrated size legend needs a taller panel or fewer ticks.")
        top = py + (h - height) / 2
        y = top + self.row / 2
        first = len(self.page)
        for line in title:
            self.text(line, x, y)
            y += self.row
        y += 1 + (pitch - self.row) / 2
        for v in labels:
            d = diameter(key, v) * PT_MM
            self.page.append(
                dict(
                    type="ellipse",
                    view_id=self.view["id"],
                    role="legend",
                    path="/page1/" + native_name("bubble", str(len(self.page))),
                    settings=dict(
                        positioning="relative",
                        xPos=[(x + span / 2) / self.width],
                        yPos=[1 - y / self.height],
                        width=[d / self.width],
                        height=[d / self.height],
                        **{"Fill/color": "#575e66", "Fill/hide": False, "Border/hide": True},
                    ),
                )
            )
            self.text(f"{v:g}", x + span + 1.3, y)
            y += pitch
        self.page[first].update(
            key_box_mm=[x, top, width - 2, height], key_view=self.view["id"], outside=True
        )
        for node in self.page[first:]:
            node["scale_guide"] = "size"

    def _vector(self, key):
        layer, mark = next(
            (layer, mark)
            for layer in self.layers
            for mark in layer["marks"]
            if mark["type"] == "segment"
        )
        scale = self.scales[layer["x_scale"]]
        lo, hi = scale["domain"]
        frame = self.panel["plot_mm"]
        length = key["length"] * layer.get("vector_scale", 1) * frame[2] / (hi - lo)
        head = mark.get("head_length_mm", 1.8)
        half = mark.get("head_width_mm", 1.2) / 2
        if length <= head:
            raise ValueError("Choose a vector_key longer than the physical arrowhead.")
        ink = Ink(self.ir, self.view, frame)
        width = max(length, advance(key["label"], self.legend)) + 1
        height = self.row + 2 * half + 1.6
        avoid = [
            p["cell_mm"] for p in self.layout["panels"] if p.get("parent_view") == self.view["id"]
        ]
        box = ink.place(width, height, key["location"], avoid=avoid)
        edge, gap = ink.gaps(box)
        if edge < ink.edge or gap < ink.gap:
            raise ValueError(
                "No clear space for the vector_key. Reduce its length or expand the frame."
            )
        x, y, w, _ = box
        first = len(self.page)
        cx = x + w / 2
        self.text(key["label"], cx, y + self.row / 2, "center")
        cy = y + self.row + half + 1
        color = "#30343a"
        self.stroke(cx - length / 2, cy, length, color, mark["style"]["line_width_pt"])
        tip = cx + length / 2
        self.page.append(
            dict(
                type="polygon",
                path="/page1/" + native_name("vector", self.view["id"]),
                settings=dict(
                    positioning="relative",
                    xPos=[a / self.width for a in (tip, tip - head, tip - head)],
                    yPos=[1 - b / self.height for b in (cy, cy - half, cy + half)],
                    **{"Line/hide": True, "Fill/hide": False, "Fill/color": color},
                ),
            )
        )
        self.page[first].update(key_box_mm=box, key_view=self.view["id"])
        for node in self.page[first:]:
            node.update(scale_guide="vector", view_id=self.view["id"], role="legend")

    def draw(self):
        if "vector_key" in self.view:
            self._vector(self.view["vector_key"])
        if "bubble" in self.view and self.view["bubble"].get("visible", True):
            self._bubbles(self.view["bubble"])
        px, py, w, _ = self.panel["plot_mm"]
        if label := self.layers[0].get("corner_label"):
            self.text(
                label,
                px + w - 2,
                py + 3,
                "right",
                role="panel_label",
                bold=not self.frame,
            )
        if self.keys or self.overview:
            self._inside(w)
        if self.groups:
            self._outside(px + w)
        if spokes := self.view["layers"][0].get("spokes"):
            self._radar(spokes)
        if any("point_label" in layer for layer in self.layers):
            self._captions()

    def _formula_rows(self, capacity):
        # Reserve a gap between adjacent labels only. Fit the widest row
        # without changing the formula order in the printed key.
        widths = [advance(label, self.legend) + 5 for label in self.formulas]
        widest = sorted(widths, reverse=True)
        per = len(widths) or 1
        while per > 1 and sum(widest[:per]) - 1 > capacity:
            per -= 1
        width = max(
            (sum(widths[j : j + per]) - 1 for j in range(0, len(widths), per)),
            default=0,
        )
        return per, width

    def _inside(self, w):
        leading = (
            next(iter(self.keys.values()))[0] if self.keys else next(iter(self.overview.values()))
        )
        kind = leading["marks"][0]["type"]
        if kind == "bar" and any(
            s["marks"][0].get("baseline", 0) > 0 for r in self.keys.values() for s in r
        ):
            self.keys = dict(reversed(self.keys.items()))
        entries = self.keys or self.overview
        dx = 7 if kind != "point" else 5.6 if self.keys else 2.8
        swatch_height = 1.8
        if self.formulas:
            dx, swatch_height = render_value(
                "legend.formula_swatch_mm", self.ir.get("rendering_contract")
            )
            self.row = max(
                self.row,
                render_value("legend.formula_pitch_mm", self.ir.get("rendering_contract")),
            )

        widths = [dx + 1 + advance(k, self.legend) for k in entries]
        title = self.layers[0].get("condition_title", "")
        capacity = w - 4.5
        pair = bool(self.formulas and len(entries) == 2 and sum(widths) + 2 <= capacity)
        per, fw = self._formula_rows(capacity)
        kw = max(sum(widths) + 2 if pair else max(widths), fw, advance(title, self.legend))
        kh = self.row * (
            (1 if pair else len(entries)) + ceil(len(self.formulas) / per) + bool(title)
        )
        preferred = "bottom-right" if self.formulas else "top-left"
        self.reserved = Ink(self.ir, self.view, self.panel["plot_mm"]).place(kw, kh, preferred)
        x0, y0, _, _ = self.reserved
        first_node = len(self.page)
        cy = y0 + self.row / 2
        if title:
            self.text(title, x0, cy)
            cy += self.row
        for i, name in enumerate(entries):
            x = x0 + (kw - widths[i] if pair and i else 0)
            self._entry_symbol(name, kind, x, cy, dx, swatch_height)
            self.text(name, x + dx + 1, cy)
            if not pair or i:
                cy += self.row
        for i, (name, style) in enumerate(self.formulas.items()):
            if not i % per:
                x = x0
            y = cy + (i // per) * self.row
            self.stroke(x + 0.2, y, 3.3, style["line_color"], style["line_width_pt"])
            self.text(name, x + 4, y)
            x += 5 + advance(name, self.legend)
        self.page[first_node].update(key_box_mm=self.reserved, key_view=self.view["id"])

    def _entry_symbol(self, name, kind, x, cy, dx, swatch_height):
        if kind == "point":
            self.symbol(
                self.keys[name][0] if self.keys else self.overview[name],
                x + dx / 2,
                cy,
            )
        else:
            span = dx / len(self.keys[name])
            for j, item in enumerate(self.keys[name]):
                style = item["marks"][0]["style"]
                self.swatch(
                    x + j * span,
                    cy,
                    span,
                    style.get("fill_color") or style["line_color"],
                    swatch_height,
                )

    def _outside(self, plot_right):
        columns = 2 if self.wide and max(map(len, self.groups.values())) > 1 else 1
        if self.polar:
            columns = 2
        # Keep each heading with its data, and balance each category independently.
        n = sum(1 + ceil(len(g) / columns) for g in self.groups.values())
        dy = min(3.9, (self.height - 3) / n)
        reserve = self.layout.get("figure_guide_bounds_mm")
        available = reserve[2] - 3 if reserve else self.width - (plot_right) - 4.2
        column = max(
            available / columns,
            max(advance(k, self.legend) + 4 for g in self.groups.values() for k in g),
        )
        x = self.width - 1.5 - column * columns
        y = (self.height - dy * (n - 1)) / 2
        gap, symbol_x, label_x = 0, 1.45, 3.4
        if self.frame and reserve:
            x, top, block, available_height = reserve
            column = block / columns
            if self.polar:
                inset, baseline, column, dy, group_step = self.frame["radar_key_mm"]
                x, y = (
                    x - self.frame["key_column_mm"][0] + inset,
                    baseline - self.size * 25.4 / 72 * 0.35,
                )
                gap, symbol_x, label_x = group_step - dy, 1, 4
                if physical_projection(self.ir):
                    y += (
                        self.panel["plot_mm"][1]
                        + self.panel["plot_mm"][3] / 2
                        - self.frame["radar_mm"][1]
                    )
            else:
                y = top + (available_height - dy * (n - 1)) / 2
            if (
                y - dy / 2 < 0
                or y + (n - 0.5) * dy + (len(self.groups) - 1) * gap > self.height
                or not self.polar
                and dy * n > available_height
            ):
                raise ValueError(
                    "Right legend exceeds the fixed rows. Shorten the list or use a taller canvas."
                )
        start = y - dy / 2
        for name, items in self.groups.items():
            if x < plot_right or x + advance(name, self.legend) > self.width - 0.5:
                raise ValueError("Shorten the legend or select a wider panel.")
            self.text(name, x, y, bold=not self.frame)
            y += dy
            for i, (label, layer) in enumerate(items.items()):
                a, b = x + (i % columns) * column, y + (i // columns) * dy
                if self.frame and reserve and advance(label, self.legend) + label_x > column:
                    raise ValueError(
                        f"Legend entry {label!r} exceeds the fixed column. Shorten the label."
                    )
                self.symbol(layer, a + symbol_x, b)
                self.text(label, a + label_x, b)
            y += dy * ceil(len(items) / columns) + gap
        self.page[-1].update(
            key_box_mm=(
                [x, start, column * columns, y - gap - dy / 2 - start]
                if self.frame
                else [x, y - dy * n - dy / 2, column * columns, dy * n]
            ),
            key_view=self.view["id"],
            outside=True,
        )
        self.group_width = column * columns

    def _radar(self, spokes):
        px, py, w, h = self.panel["plot_mm"]
        reserve = self.layout.get("figure_guide_bounds_mm")
        cx, cy = px + w / 2, py + h / 2
        radius = w / 2 / self.scales[self.layers[0]["x_scale"]]["domain"][1]
        fixed = self.polar and len(spokes) == 5 and not physical_projection(self.ir)
        for (x, y), axis in zip(rays(len(spokes)), spokes, strict=True):
            a, b = cx + x * radius, cy - y * radius
            lines = [*wrap(axis["name"], 18), f"({axis['unit']})"]
            unit = self.row * 0.9
            align = "left" if x > 0.2 else "right" if x < -0.2 else "center"
            tick = f"{axis['outer']:g}"
            tx = a + x * 1.85
            extent = advance(tick, self.legend)
            left = tx - extent * {"left": 0, "center": 0.5, "right": 1}[align]
            limit = self.width - (self.group_width + 1.5 if self.groups and not self.wide else 0)
            if left < 0.1 or left + extent > limit - 0.1:
                raise ValueError(
                    f"Radar {axis['name']} tick {tick} needs "
                    f"{max(0.1 - left, left + extent - limit + 0.1):.2f} mm more horizontal clearance."
                )
            if fixed and not x and len(lines) > 2:
                raise ValueError("Shorten the top axis name to fit its fixed radar label slot.")
            self.text(tick, tx, b - y * 2.15, align, role="tick_label")
            lw = max(advance(line, self.legend) for line in lines)
            right = self.width - self.group_width - 3 if self.groups else self.width - 1
            if reserve and physical_projection(self.ir):
                right = reserve[0] - 2
            u = max(1 + lw / 2, min(cx + x * (radius + 6), right - lw / 2))
            sign = 1 if y >= 0 else -1
            mid = b - sign * (3.7 + len(lines) * unit / 2)
            if abs(x) > 0.8:
                mid = b - sign * (2.1 + len(lines) * unit / 2)
            mid = max(
                1 + unit * len(lines) / 2,
                min(mid, self.height - 1 - unit * len(lines) / 2),
            )
            if fixed:
                # Slots are anchored to the five rays, independent of legend text.
                unit, north, side, south = self.frame["radar_label_mm"]
                u = cx if not x else (cx + x * (radius + (4 if y > 0 else 10)))
                u = max(
                    0.6 + lw / 2,
                    min(
                        u,
                        reserve[0] - 2 - lw / 2 if self.groups else self.width - 1 - lw / 2,
                    ),
                )
                end = north if not x else side if y > 0 else south
                mid = end - (len(lines) - 1) * unit / 2
            for j, line in enumerate(lines):
                self.text(
                    line,
                    u,
                    mid + (j - (len(lines) - 1) / 2) * unit,
                    "center",
                    role="axis_label",
                )

    def _caption_geometry(self):
        px, py, w, h = self.panel["plot_mm"]
        points = []
        segments = []
        for layer in self.layers:
            cols = coordinates(self.ir, layer)
            prev = None
            for a, b in zip(cols["x"], cols["y"], strict=True):
                x = px + w * fraction(a, self.scales[layer["x_scale"]])
                y = py + h * (1 - fraction(b, self.scales[layer["y_scale"]]))
                if prev and any(m["type"] == "line" for m in layer["marks"]):
                    segments.append((prev, (x, y)))
                prev = x, y
                if px <= x <= px + w and py <= y <= py + h:
                    points.append((x, y, layer.get("point_label")))
        return points, segments

    def _captions(self):
        px, py, w, h = self.panel["plot_mm"]
        from sciplot_core.foundation.rectangle_geometry import segment_box_distance

        points, segments = self._caption_geometry()
        occupied = [(x, y) for x, y, _ in points]
        label_ink = Ink(self.ir, self.view, self.panel["plot_mm"]) if self.frame else None
        label_boxes = [self.reserved] if self.reserved else []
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
                        from sciplot_core.foundation.rectangle_geometry import (
                            rectangle_distance,
                        )

                        half = advance(label, self.legend) / 2 + 0.15
                        rect = [u - half, v - 1.15, 2 * half, 2.3]
                        edge, gap = label_ink.gaps(rect)
                        if (
                            edge < 0.3
                            or gap < 0.3
                            or any(
                                rectangle_distance(
                                    [u - half, v - 1.15, u + half, v + 1.15],
                                    [a, b, a + c, b + d],
                                )
                                < 0.45
                                for a, b, c, d in label_boxes
                            )
                        ):
                            continue
                        label_boxes.append(rect)
                        self.text(label, u, v, "center", role="annotation")
                        break
                    if (
                        px + 2 <= u <= px + w - 2
                        and py + 1.3 <= v <= py + h - 1.3
                        and not (
                            self.reserved
                            and self.reserved[0] - 2 < u < self.reserved[0] + self.reserved[2] + 2
                            and self.reserved[1] - 1 < v < self.reserved[1] + self.reserved[3] + 1
                        )
                        and all(abs(u - a) > 3.2 or abs(v - b) > 2.4 for a, b in occupied)
                        and all(
                            segment_box_distance(a, b, [u - 1.35, v - 1.12, u + 1.35, v + 1.12])
                            > 0.2
                            for a, b in segments
                        )
                    ):
                        self.text(label, u, v, "center", role="annotation")
                        occupied.append((u, v))
                        break
                else:
                    raise ValueError(
                        "No clear position for point label. Enlarge panel or omit point_labels."
                    )


def decorations(ir, view, panel, page):
    _PanelKeys(ir, view, panel, page).draw()
