"""One physical label layout for the editor and both vector formats."""

from math import ceil

from sciplot_core.rendering_contract.registry import contract_value

from .composer import ROW_GAP_MM

PT = 72 / 25.4


def style(doc):
    binding = doc["figures"][0]["spec"]["rendering_contract"] if doc["figures"] else None
    size = contract_value("font.size_pt", binding) + 1
    return dict(
        family=contract_value("font.family", binding),
        size=size,
        left=size * 0.4,
        baseline=size,
        gutter_baseline=(size * 0.72 - ROW_GAP_MM * PT) / 2,
        gap_mm=ROW_GAP_MM,
    )


def position(spec, x, y):
    # After the first row the label occupies the inter-row gutter.
    return x + spec["left"], y + (spec["gutter_baseline"] if y else spec["baseline"])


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
        painter.save()
        painter.translate(x * 10, y * 10)
        painter.drawText(QPointF(0, 0), text)
        painter.restore()
    if not painter.end():
        raise ValueError("无法写入角标层。")
    return bytes(data.data())
