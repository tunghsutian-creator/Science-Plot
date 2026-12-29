"""Physical coordinates for native paths and individually measured editable text."""

from sciplot_core.rendering_contract.registry import ink as pen_width
from math import ceil

from sciplot_core.plot_grammar.record_plot import validate
from sciplot_core.plot_layout.decorations import text_width_mm
from sciplot_core.rendering_contract.projection import tint
from sciplot_core.rendering_contract import contract_value

from .vector_path import path


class Canvas:
    def __init__(self, ir, view, panel):
        self.view = view
        self.layer = view["layers"][0]
        self.info = view["record_plot"]
        self.frame = panel["plot_mm"]
        self.layout = ir["layout"]
        self.shapes = []
        self.labels = []
        self.binding = ir["rendering_contract"]
        self.palette = contract_value("palette.colors", ir["rendering_contract"])

    def swatch(self, index):
        cycle, pos = divmod(index, len(self.palette))
        base = self.palette[pos]
        return tint(base, 0.65 * cycle / (cycle + 1)) if cycle else base

    def legend(self, kind, colors):
        """Place a compact key under the plot and return the remaining physical height."""
        left, top, width, height = self.frame
        if not colors:
            return height
        key_width = max([18, *[text_width_mm(s, 7) + 9 for s in colors]])
        per_row = max(1, min(len(colors), int(width // key_width)))
        available = height - 5.5 * ceil(len(colors) / per_row)
        for i, (s, color) in enumerate(colors.items()):
            row, col = divmod(i, per_row)
            count = min(per_row, len(colors) - row * per_row)
            x = left + width / 2 + (col - (count - 1) / 2) * key_width - text_width_mm(s, 7) / 2
            y = top + available + 3 + row * 5.5
            self.trace(
                kind + "-key",
                i,
                [(x - 4.7, y), (x - 0.8, y)],
                ink=color,
                width=pen_width(self.binding, "line.width_pt", 1.35),
            )
            self.caption(kind, i, s, x + 0.5, y, align="left", role="legend")
        return available

    def trace(self, part, i, points, *, axis=False, **style):
        node = path(self.view, self.layer, part, i, points, **style)
        if axis:
            node["axis_target"] = self.view["axes"][1]["id"]
        self.shapes.append(node)

    def caption(
        self, kind, row, text, x, y, *, role="annotation", align="center", bold=False, size=7
    ):
        from .figure_plan import page_label

        layer = self.layer["id"]
        style = dict(
            self.view["axes"][0]["style"],
            align_v="center",
            align_h=align,
            font_size_pt=size,
            font_weight="bold" if bold else "normal",
            color="#202833",
        )
        node = page_label(
            f"{layer}:{kind}:{row}",
            text,
            [x, y],
            style,
            self.layout,
            role=role,
            view_id=self.view["id"],
            allowed=self.frame,
        )
        node.update(caption_kind=kind, caption_target=layer, row=row, avoid_mm=self.frame)
        self.labels.append(node)


def draw(ir, view, panel):
    canvas = Canvas(ir, view, panel)
    if not canvas.layer["visible"]:
        return []
    raw, geometry = validate(view, ir["datasets"])
    if canvas.info["kind"] == "alluvial_flow":
        from .alluvial import draw_flow

        unit = ir["datasets"][canvas.layer["dataset_id"]]["columns"]["y"]["unit"]
        draw_flow(canvas, raw, geometry, unit)
    else:
        from .parallel import draw_profiles

        draw_profiles(canvas, raw, geometry)
    return [*canvas.labels, *reversed(canvas.shapes)]
