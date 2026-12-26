"""Prove containment in printer coordinates for the Veusz SVG paint vocabulary.

Clip paths are emitted in device space, before the local shape transforms. Unknown
geometry, units, transforms or nonrectangular masks always retain their clip.
"""

from functools import lru_cache
from math import hypot, isfinite
import re

from PyQt6.QtGui import QFont, QGuiApplication, QPainterPath, QPainterPathStroker, QTransform
from PyQt6.QtCore import Qt


_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_COMMAND = re.compile(r"([A-Za-z])([^A-Za-z]*)")
_TRANSFORM = re.compile(r"([A-Za-z]+)\(([^()]*)\)")
_EPS = 1e-3


def _numbers(data):
    if _NUMBER.sub("", data).strip(" ,\t\n\r"):
        raise ValueError("Unknown SVG coordinate")
    values = [float(v) for v in _NUMBER.findall(data)]
    if not all(map(isfinite, values)):
        raise ValueError("Nonfinite SVG coordinate")
    return values


@lru_cache(maxsize=512)
def _matrix(data):
    result = QTransform()
    end = 0
    for match in _TRANSFORM.finditer(data):
        if data[end : match.start()].strip(" ,"):
            raise ValueError("Unknown transform")
        end = match.end()
        name, args = match.groups()
        v = _numbers(args)
        transform = QTransform()
        if name == "matrix" and len(v) == 6:
            transform = QTransform(*v)
        elif name == "translate" and len(v) in (1, 2):
            transform.translate(v[0], v[1] if len(v) == 2 else 0)
        elif name == "scale" and len(v) in (1, 2):
            transform.scale(v[0], v[-1])
        elif name == "rotate" and len(v) in (1, 3):
            x, y = v[1:] if len(v) == 3 else (0, 0)
            transform.translate(x, y).rotate(v[0]).translate(-x, -y)
        else:
            raise ValueError("Unsupported transform")
        # Qt maps row vectors, opposite to SVG's column vectors.
        result = transform * result
    if data[end:].strip():
        raise ValueError("Invalid transform list")
    return result


def _path(data):
    """Parse the emitted coordinates, including accumulated relative rounding."""
    path = QPainterPath()
    if not data or data[0] not in "Mm":
        raise ValueError("Missing move")
    for command, coords in _COMMAND.findall(data):
        op = command.upper()
        values = _numbers(coords)
        if op == "Z" and not values:
            path.closeSubpath()
            continue
        n = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "Q": 4}.get(op)
        if not n or not values or len(values) % n:
            raise ValueError("Unsupported path segment")
        for i in range(0, len(values), n):
            v = values[i : i + n]
            pos = path.currentPosition()
            if command.islower():
                v = [
                    value + (pos.y() if j % 2 or op == "V" else pos.x())
                    for j, value in enumerate(v)
                ]
            if op == "M" and not i:
                path.moveTo(*v)
            elif op == "H":
                path.lineTo(v[0], pos.y())
            elif op == "V":
                path.lineTo(pos.x(), v[0])
            elif op == "C":
                path.cubicTo(*v)
            elif op == "Q":
                path.quadTo(*v)
            else:
                path.lineTo(*v)
    return path


def _text(node):
    if QGuiApplication.instance() is None:
        raise ValueError("Cannot measure glyphs without the native GUI runtime")
    path = QPainterPath()
    for part in node if len(node) else (node,):
        attrs = node.attrib | part.attrib
        font = QFont(attrs["font-family"])
        font.setPixelSize(round(10 * float(attrs["font-size"])))
        font.setBold(attrs.get("font-weight") == "bold")
        font.setItalic(attrs.get("font-style") == "italic")
        path.addText(10 * float(attrs["x"]), 10 * float(attrs["y"]), font, part.text or "")
    return QTransform.fromScale(0.1, 0.1).map(path)


def _shape(node):
    def number(key):
        return float(node.get(key, 0))

    path = QPainterPath()
    if node.tag == "path":
        return _path(node.get("d", "").strip())
    if node.tag == "text":
        return _text(node)
    if node.tag in ("rect", "image"):
        path.addRect(number("x"), number("y"), number("width"), number("height"))
    elif node.tag in ("ellipse", "circle"):
        rx, ry = (number("r"),) * 2 if node.tag == "circle" else (number("rx"), number("ry"))
        path.addEllipse(number("cx") - rx, number("cy") - ry, 2 * rx, 2 * ry)
    elif node.tag == "line":
        path.moveTo(number("x1"), number("y1"))
        path.lineTo(number("x2"), number("y2"))
    elif node.tag in ("polygon", "polyline"):
        points = _numbers(node.get("points", ""))
        if len(points) < 4 or len(points) % 2:
            raise ValueError("Invalid point list")
        path.moveTo(*points[:2])
        for i in range(2, len(points), 2):
            path.lineTo(points[i], points[i + 1])
        if node.tag == "polygon":
            path.closeSubpath()
    return path


def rectangle(clip):
    """Require one straight, simple, axis-aligned ring in user space."""
    if (
        clip.tag != "clipPath"
        or len(clip) != 1
        or clip.get("clipPathUnits", "userSpaceOnUse") != "userSpaceOnUse"
        or "transform" in clip.attrib
        or "transform" in clip[0].attrib
    ):
        return None
    item = clip[0]
    if item.tag not in ("path", "rect") or item.attrib.keys() & {"rx", "ry", "clip-path"}:
        return None
    try:
        path = _shape(item)
    except (KeyError, ValueError, OverflowError):
        return None
    if path.elementCount() not in (4, 5):
        return None
    corners = []
    for i in range(path.elementCount()):
        e = path.elementAt(i)
        if i and not e.isLineTo():
            return None
        corners.append((round(e.x, 9), round(e.y, 9)))
    if len(corners) == 5 and corners.pop() != corners[0]:
        return None
    if len(set(corners)) != 4 or any(
        x != u and y != v for (x, y), (u, v) in zip(corners, corners[1:] + corners[:1], strict=True)
    ):
        return None
    return path.boundingRect().adjusted(-_EPS, -_EPS, _EPS, _EPS)


def contained(item, box):
    if box is None:
        return False
    try:
        transform = _matrix(item.get("transform", ""))
        path = _shape(item)
        if path.isEmpty():
            return False
        ink = transform.map(path).boundingRect()
        if item.get("stroke") != "none" and item.tag != "image":
            width = float(item.get("stroke-width", 1))
            miter = item.get("stroke-linejoin") == "miter"
            pad = width if miter or item.get("stroke-linecap", "square") == "square" else width / 2
            x = pad * hypot(transform.m11(), transform.m21())
            y = pad * hypot(transform.m12(), transform.m22())
            ink = ink.adjusted(-x, -y, x, y)
            if miter and width > 0:
                # Acute joins can extend beyond even a full pen width.
                stroke = QPainterPathStroker()
                stroke.setWidth(width)
                stroke.setJoinStyle(Qt.PenJoinStyle.SvgMiterJoin)
                stroke.setMiterLimit(float(item.get("stroke-miterlimit", 4)))
                ink = ink.united(transform.map(stroke.createStroke(path)).boundingRect())
        return box.contains(ink)
    except (KeyError, ValueError, OverflowError):
        return False
