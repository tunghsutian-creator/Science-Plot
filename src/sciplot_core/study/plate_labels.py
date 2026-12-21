"""One physical label layout for the editor and both vector formats."""

from functools import lru_cache
from io import BytesIO
from math import ceil

from PIL import Image

from sciplot_core.rendering_contract.registry import contract_value

PT = 72 / 25.4
CLEARANCE = 4.25
LEFT_EM = 0.4


def style(doc):
    binding = doc["figures"][0]["spec"]["rendering_contract"] if doc["figures"] else None
    size = contract_value("font.size_pt", binding) + 1
    return dict(
        family=contract_value("font.family", binding),
        size=size,
        left=size * LEFT_EM,
        baseline=size * 1.125,
        offsets={},
    )


def safe_left(png, size):
    """Reserve the ink of up to two lowercase letters (at most 600 slots), including descenders."""
    pixels = 10 / PT  # study previews are 10 pixels per millimetre
    bottom = ceil((size * 1.4 + 2.5) * pixels)
    width = ceil(2 * size * pixels)
    margin = ceil(CLEARANCE * pixels)
    with Image.open(BytesIO(png)) as image:
        strip = image.crop((0, 0, image.width // 2, bottom)).convert("RGBA")
    white = Image.new("RGB", strip.size, "white")
    white.paste(strip, mask=strip.getchannel("A"))
    ink = white.convert("L").point([255 if v < 246 else 0 for v in range(256)])
    columns = ink.getprojection()[0]
    origin = size * LEFT_EM
    start = ceil(origin * pixels)
    for i, hit in enumerate(columns):
        if i >= start + width + margin:
            break
        if hit:
            start = i + 1 + margin
    if start + width + margin > len(columns):
        raise ValueError("左上角没有足够的角标空间，请调整该分图的标题或画幅。")
    return start / pixels if start > ceil(origin * pixels) else origin


@lru_cache(maxsize=256)
def cached_left(path, size):
    return safe_left(path.read_bytes(), size)


def preview(study, state, doc):
    spec = style(doc)
    for name, receipt in state.get("renders", {}).items():
        path = study.meta / "cache" / (receipt["pdf_sha256"] + ".png")
        if path.is_file() and not path.is_symlink():
            left = cached_left(path, spec["size"])
            if left != spec["left"]:
                spec["offsets"][name] = left
    return spec


def position(spec, cell, x, y):
    left = spec["offsets"].get(cell.get("panel"), spec["left"])
    return x + left, y + spec["baseline"]


def layer(spec, labels, width, height):
    """Let Qt embed the contracted bold face and its Unicode mapping."""
    from PyQt6.QtCore import QBuffer, QIODevice, QMarginsF, QPointF, QSizeF
    from PyQt6.QtGui import QFont, QFontInfo, QPageSize, QPainter, QPdfWriter
    from PyQt6.QtWidgets import QApplication

    _app = QApplication.instance() or QApplication([])
    data = QBuffer()
    data.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(data)
    writer.setResolution(720)
    writer.setPageSize(QPageSize(QSizeF(ceil(width), ceil(height)), QPageSize.Unit.Point))
    writer.setPageMargins(QMarginsF())
    font = QFont(spec["family"])
    font.setBold(True)
    font.setPointSizeF(spec["size"])
    info = QFontInfo(font)
    if info.family().casefold() != spec["family"].casefold():
        raise ValueError(f"本机缺少拼版字体 {spec['family']}。")
    painter = QPainter(writer)
    if not painter.isActive():
        raise ValueError("无法生成角标层。")
    painter.setFont(font)
    for text, x, y in labels:
        painter.drawText(QPointF(x * 10, y * 10), text)
    if not painter.end():
        raise ValueError("无法写入角标层。")
    return bytes(data.data())
