"""Worker-only native path widget. The reloaded VSZ contains closed drawing operands."""

from contextlib import contextmanager
import json

from PyQt6.QtCore import Qt, QPointF
from PyQt6.QtGui import QColor, QPainterPath, QPen
from veusz import document, setting
from veusz.widgets.plotters import GenericPlotter


@contextmanager
def registered():
    document.thefactory.register(VectorPath)
    try:
        yield
    finally:
        del document.thefactory.regwidgets[VectorPath.typename]


class VectorPath(GenericPlotter):
    typename = "scipath"

    @classmethod
    def addSettings(cls, s):
        super().addSettings(s)
        s.add(setting.Str("geometry", ""))

    def dataDraw(self, painter, axes, posn, cliprect):
        spec = json.loads(self.settings.geometry)
        scale = painter.pixperpt * 72 / 25.4
        path = QPainterPath()
        pts = [QPointF(x * scale, y * scale) for x, y in spec["points"]]
        path.moveTo(pts[0])
        if spec["cubic"]:
            for i in range(1, len(pts), 3):
                path.cubicTo(*pts[i : i + 3])
        else:
            for pt in pts[1:]:
                path.lineTo(pt)
        if spec["fill"]:
            path.closeSubpath()
            color = QColor(spec["fill"])
            color.setAlphaF(spec["opacity"])
            painter.setBrush(color)
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)
        if spec["width"]:
            pen = QPen(QColor(spec["ink"]))
            pen.setWidthF(spec["width"] * painter.pixperpt)
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            if spec["dash"]:
                pen.setDashPattern([3, 2])
            painter.setPen(pen)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPath(path)
