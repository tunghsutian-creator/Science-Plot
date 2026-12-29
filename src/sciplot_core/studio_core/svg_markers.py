"""Restore closed Qt marker contours in the semantic SVG stream."""

from functools import lru_cache
import re
import xml.etree.ElementTree as ET

FORMAT = "5"


def current(raw):
    return f'data-sciplot-svg="{FORMAT}"'.encode() in raw[:512]


@lru_cache(maxsize=256)
def closed_marker(path):
    # Qt closes polygons with a final line back to the start. Veusz emits
    # relative coordinates, losing the join and leaving two square end caps.
    if not re.fullmatch(r"m[-.,0-9]+(?:[lc][-.,0-9]+){3,}", path):
        return path
    moves = re.split("[lc]", path)[1:]
    ends = [tuple(map(float, move.split(",")[-2:])) for move in moves]
    # Each relative coordinate has been rounded to two decimal places.
    if any(abs(sum(axis)) > 0.005 * len(ends) for axis in zip(*ends, strict=True)):
        return path
    if path.rfind("l") > path.rfind("c"):
        path = path.rsplit("l", 1)[0]
    return path + "Z"


def serialize(root, *, version=FORMAT):
    root.set("data-sciplot-svg", version)
    for node in root.iter():
        if node.get("stroke-linejoin") == "miter" and "d" in node.attrib:
            node.set("d", closed_marker(node.get("d")))
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def upgrade(raw):
    if current(raw) or re.search(rb'data-sciplot-svg="[234]"', raw[:512]):
        return raw
    return serialize(ET.fromstring(raw))
