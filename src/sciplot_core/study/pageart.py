"""Render verified panels directly into one vector page in canvas coordinates."""

from contextlib import ExitStack
import re

from sciplot_core.rendering_contract import contract_value
from sciplot_core.style_values import physical_size_points
from . import canvas, curveart, panelart
from .panelpdf import tiff_300


def validate(aspect, tiles):
    canvas._coordinate(aspect, 0.2, 5)
    if not isinstance(tiles, list) or not 1 <= len(tiles) <= 26:
        raise ValueError("请核对整页分图数量")
    labels = set()
    for tile in tiles:
        if (
            not isinstance(tile, dict)
            or set(tile) != {"label", *canvas.GEOMETRY}
            or not isinstance(tile["label"], str)
            or not re.fullmatch("[a-z]", tile["label"])
            or tile["label"] in labels
        ):
            raise ValueError("请逐一核对分图编号与位置")
        labels.add(tile["label"])
        box = [tile[k] for k in canvas.GEOMETRY]
        accepted = canvas._rect(box)
        if any(abs(a - b) > 5.0001e-8 for a, b in zip(box, accepted, strict=True)):
            raise ValueError("分图范围超出边界")
    canvas.check_overlap(tiles)
    return labels


class _Page(curveart._Document):
    """Use the single-panel drawing functions on a shared Quartz context."""

    def __init__(self, stack, width, height):
        super().__init__(stack, width, height, points=True)
        self.sheet = (width, height)

    def panel(self, tile, recipe, split_y):
        width, height = self.sheet
        self.split_y = split_y
        data = recipe["data"]
        renderer = curveart if "kind" in data else panelart

        def place(stack, w, h):
            self.size = w, h
            box_w, box_h = tile["w"] * width, tile["h"] * height
            factor = min(box_w / w, box_h / h)
            x = tile["x"] * width + (box_w - w * factor) / 2
            y = (1 - tile["y"]) * height - (box_h + h * factor) / 2
            self.draw("TranslateCTM", x, y)
            self.draw("ScaleCTM", factor, factor)
            return self

        self.draw("SaveGState")
        try:
            renderer._paint(
                self.stack,
                place,
                data,
                recipe.get("style", data.get("kind", "mean-sd")),
                tile["label"],
                recipe["aspect"],
                recipe["edits"],
            )
        finally:
            self.draw("RestoreGState")
            self.size = self.sheet

    def text(self, s, x, y, size, **kwargs):
        if self.split_y and kwargs.get("vertical"):
            parts = re.fullmatch(r"([^()]+?)\s*(\([^()]+\))", s)
            if not parts:
                raise ValueError("纵轴标题缺少可独立分行的单位")
            super().text(parts[1], x - 0.36 * size, y, size, **kwargs)
            super().text(parts[2], x + 0.78 * size, y, size, **kwargs)
            return
        super().text(s, x, y, size, **kwargs)


def render_document(aspect, tiles, recipes, *, split_y=(), tiff=False):
    labels = validate(aspect, tiles)
    if (
        type(tiff) is not bool
        or not isinstance(split_y, (tuple, list))
        or any(not isinstance(label, str) for label in split_y)
        or len(set(split_y)) != len(split_y)
        or set(split_y) - labels
        or set(recipes) != labels
    ):
        raise ValueError("请核对整页分图与输出选项")
    width = physical_size_points(
        f"{contract_value('canvas.size_presets')['180x110']['width_mm']}mm"
    )
    with ExitStack() as stack:
        sheet = _Page(stack, width, width / aspect)
        for tile in tiles:
            label = tile["label"]
            recipe = recipes[label]
            if recipe["data"]["target"] != recipe["number"] + label:
                raise ValueError("分图与数据来源不符")
            sheet.panel(tile, recipe, label in split_y)
        pdf = sheet.document()
    return pdf, tiff_300(pdf) if tiff else None
