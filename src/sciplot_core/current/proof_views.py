"""Bounded PNG views of the actual single-page trial PDFs."""

from contextlib import ExitStack
import math
from pathlib import Path
import re

from PyQt6.QtCore import QRect, QSize, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter
from PyQt6.QtPdf import QPdfDocument, QPdfDocumentRenderOptions
from PyQt6.QtWidgets import QApplication


def _region(page, width, box):
    """Map millimetres to pixels in displayed page orientation."""
    pw, ph = page.width(), page.height()
    if not (0 < pw <= 14400 and 0 < ph <= 14400):
        raise ValueError("Invalid PDF page size.")
    x, y, w, h = 0, 0, pw, ph
    if box is not None:
        if not (
            isinstance(box, (list, tuple))
            and len(box) == 4
            and all(type(v) in (int, float) and 0 <= v <= 5080 for v in box)
        ):
            raise ValueError("Expected box [left, top, width, height] in mm.")
        x, y, w, h = (v * 72 / 25.4 for v in box)
        # Qt exports nominal mm sizes rounded to the nearest whole PDF point.
        if x >= pw or y >= ph or x + w > pw + 0.5 or y + h > ph + 0.5:
            raise ValueError("Box outside PDF page.")
        w, h = min(w, pw - x), min(h, ph - y)
    if w <= 0 or h <= 0 or max(pw, ph) * width > 65536 * w:
        raise ValueError("Box too small. Enlarge the area or reduce width.")
    scale = width / w
    size = QSize(width, round(h * scale))
    if not 1 <= size.height() <= 2048:
        raise ValueError("View height must be 1–2048 px.")
    opts = QPdfDocumentRenderOptions()
    if box is not None:
        # Render only this tile. Qt 6.11 treats QRect.right/bottom as exclusive
        # PDF coordinates, so pass the far edges, not the last pixel indices.
        opts.setScaledSize(QSize(round(pw * scale), round(ph * scale)))
        opts.setScaledClipRect(
            QRect(round(x * scale), round(y * scale), width + 1, size.height() + 1)
        )
    return size, opts


def make_view(
    inputs: list[tuple[str, Path]], output: Path, *, width: int = 720, box=None
) -> dict:
    """Render one unlabelled crop or a labelled grid, sharing one width budget."""
    if not 1 <= len(inputs) <= 6 or type(width) is not int or not 128 <= width <= 2048:
        raise ValueError("Provide 1–6 PDFs and width 128–2048 px.")
    labels = [name for name, _ in inputs]
    if not all(
        isinstance(s, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,23}", s)
        for s in labels
    ) or len(set(labels)) != len(labels):
        raise ValueError("Use unique short ASCII labels (1–24 characters).")

    _app = QApplication.instance() or QApplication([])
    columns, gap, header = 1, 0, 0
    font = QFont("Arial")
    if len(inputs) > 1:
        gap, header = 8, 24
        font.setPixelSize(14)
        font.setBold(True)
        metrics = QFontMetrics(font)
        minimum = max(128, max(map(metrics.horizontalAdvance, labels)) + 16)
        columns = min(
            2 if len(inputs) in (2, 4) else 3, (width + gap) // (minimum + gap)
        )
        if not columns:
            raise ValueError("Increase width or shorten the labels.")
    tile = (width + gap) // columns - gap

    with ExitStack() as stack:
        pages = []
        rows = [0] * math.ceil(len(inputs) / columns)
        for i, (label, path) in enumerate(inputs):
            pdf = QPdfDocument(None)
            stack.callback(pdf.close)
            if pdf.load(str(path)) != QPdfDocument.Error.None_ or pdf.pageCount() != 1:
                raise ValueError(f"Expected a single-page PDF for {label}.")
            size, opts = _region(pdf.pagePointSize(0), tile, box)
            pages.append((label, pdf, size, opts))
            row = i // columns
            rows[row] = max(rows[row], header + size.height())

        height = sum(rows) + gap * (len(rows) - 1)
        if height > 2048:
            raise ValueError(
                "Sheet exceeds 2048 px high. Reduce width or split the set."
            )
        image = QImage(width, height, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        try:
            painter.setFont(font)
            painter.setPen(QColor("#193752"))
            for i, (label, pdf, size, opts) in enumerate(pages):
                row, col = divmod(i, columns)
                x, y = col * (tile + gap), sum(rows[:row]) + gap * row
                if header:
                    painter.fillRect(x, y, tile, header, QColor("#e8eff6"))
                    painter.drawText(
                        QRect(x + 8, y, tile - 16, header),
                        Qt.AlignmentFlag.AlignVCenter,
                        label,
                    )
                part = pdf.render(0, size, opts)
                if part.isNull():
                    raise ValueError(f"Cannot render {label}.")
                painter.drawImage(x, y + header, part)
        finally:
            painter.end()
        if not image.save(str(output), "PNG"):
            raise ValueError("Cannot write PNG view.")
    return {"width": width, "height": height}
