"""Static checks for SciPlot artwork, independent of the native rendering runtime."""

from math import isfinite
from pathlib import Path
import re
from xml.etree import ElementTree as ET


_ID = r"[A-Za-z0-9_-]+"
_TARGET = re.compile(
    rf"panel|(?:view|guide):{_ID}|(?:layer|decoration):{_ID}:{_ID}|axis:{_ID}:(?:[xyz]|top)"
)
_URL = re.compile(r"""url\(\s*(['"]?)#([^\s'")]+)\1\s*\)""", re.IGNORECASE)
_PROJECTED = {
    "ternary",
    "polar",
    "radar",
    "media_view",
    "cartesian_3d",
    "alluvial_flow",
    "parallel_coordinates",
}


def _tag(node):
    return node.tag.rsplit("}", 1)[-1]


def _numbers(values, count, description):
    try:
        result = tuple(map(float, values))
    except ValueError:
        result = ()
    if len(result) != count or not all(map(isfinite, result)):
        raise ValueError(f"Invalid SVG {description}.")
    return result


def _geometry(root):
    if _tag(root) != "svg" or any(_tag(node) == "svg" for node in root.iter() if node is not root):
        raise ValueError("Expected a single root with no nested SVG viewport.")
    x, y, width, height = _numbers(root.get("viewBox", "").split(), 4, "geometry")
    if x or y:
        raise ValueError("SVG geometry must start at the origin.")
    for key, length in (("width", width), ("height", height)):
        raw = root.get(key, "")
        if not re.fullmatch(r"(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?mm", raw):
            raise ValueError(f"Invalid SVG geometry for {key}.")
        mm = float(raw[:-2])
        if not mm > 0 or abs(mm * 72 / 25.4 - length) >= 1e-4:
            raise ValueError(f"Inconsistent SVG geometry for {key}.")


def _references(root):
    ids, refs, definitions, masks = set(), set(), set(), set()
    defs = None
    for node in root.iter():
        tag = _tag(node)
        if "id" in node.attrib:
            key = node.get("id")
            if not key or key in ids:
                raise ValueError(f"Empty or duplicate SVG id {key!r}.")
            ids.add(key)
        if tag == "defs":
            if node not in root or defs is not None:
                raise ValueError("SVG references must share one root defs block.")
            defs = node
            definitions.update(n.get("id") for n in defs.iter() if n is not defs and n.get("id"))
        if tag == "clipPath":
            masks.add(node.get("id"))
        for name, value in node.items():
            if name.rsplit("}", 1)[-1] == "href":
                if value.startswith("#"):
                    refs.add(value[1:])
                elif tag != "image" or not value.startswith("data:image/png;base64,"):
                    raise ValueError("External SVG reference.")
            if "url(" in value.lower():
                for match in _URL.finditer(value):
                    refs.add(match[2])
                if "url(" in _URL.sub("", value).lower():
                    raise ValueError("Invalid SVG reference.")
    if refs - definitions:
        raise ValueError(f"Unresolved SVG reference {sorted(refs - definitions)}.")
    if masks - refs:
        raise ValueError("Missing id or unreferenced clipPath.")


def _view(group):
    key = group.get("data-view-id")
    if not key or group.get("data-target") != "view:" + key:
        raise ValueError("A view needs its own data-target and data-view-id.")
    _, _, w, h = _numbers(group.get("data-plot-mm", "").split(","), 4, "data-plot-mm")
    if min(w, h) <= 0:
        raise ValueError("Empty data-plot-mm area.")
    kind = group.get("data-view-type", "cartesian")
    if kind in _PROJECTED:
        return key, kind
    if kind not in {"cartesian", "waterfall", "axis_break"}:
        raise ValueError("Unknown view type.")
    for dim in ("x", "y"):
        *bounds, transform = group.get(f"data-{dim}-domain", "").split(",")
        lo, hi = _numbers(bounds, 2, f"{dim} domain")
        if lo >= hi or transform not in ("linear", "log") or transform == "log" and lo <= 0:
            raise ValueError(f"Invalid {dim} domain for {key}.")
    return key, kind


def _titles(group):
    # A native axis record also paints its tick labels. Only the independent
    # declaration counts titles, never the number of text pieces we observed.
    texts = [t for t in group.iter() if _tag(t) == "text"]
    titles = [t for t in texts if t.get("data-role") == "axis_label"]
    expected = group.get("data-title-count")
    if (
        expected not in ("0", "1")
        or len(titles) != int(expected)
        or any(t.get("data-role") not in ("axis_label", "tick_label") for t in texts)
        or any(not "".join(t.itertext()).strip() for t in titles)
    ):
        raise ValueError(f"Missing or fragmented axis title in {group.get('id')}.")


def _drawing(node, view=None, kind=None, target=None, field=False):
    tag = _tag(node)
    if tag == "g":
        if not len(node):
            raise ValueError("Found an empty SVG group.")
        key = node.get("id", "")
        if "data-view-id" in node.attrib or "data-plot-mm" in node.attrib:
            view, kind = _view(node)
        structural = node.attrib.keys() == {"clip-path"} or (
            view is None
            and (
                key in ("labels", "placeholders")
                or (key.startswith("panel-") and node.get("data-panel"))
            )
        )
        if not structural or "data-target" in node.attrib:
            target = node.get("data-target", "")
            if not _TARGET.fullmatch(target):
                raise ValueError(f"Invalid data-target for {key!r}.")
            prefix, _, address = target.partition(":")
            if prefix in ("layer", "axis", "decoration", "view") and address.split(":")[0] != view:
                raise ValueError(f"Wrong view for data-target {target!r}.")
            if prefix == "panel" and view is not None:
                raise ValueError(f"Invalid panel target inside view {view}.")
            if prefix == "axis":
                if target.endswith(":z") and kind != "cartesian_3d":
                    raise ValueError("Z axes require a 3D view.")
                _titles(node)
            elif "data-title-count" in node.attrib:
                raise ValueError(f"Missing axis target on {key}.")
            field = prefix == "layer" and node.get("data-layer-type") == "scalar_grid"
    elif tag in ("text", "tspan") and "textLength" in node.attrib:
        raise ValueError("Found a textLength lock.")
    elif tag == "path" and not node.get("d", "").strip():
        raise ValueError("Empty SVG path.")
    elif tag == "image":
        source = node.get("data-raster")
        media = kind == "media_view" and source == "media"
        grid = field and kind == "cartesian" and source == "dense-grid"
        if not (target or "").startswith("layer:") or not (media or grid):
            raise ValueError(f"Unauthorized bitmap in {target}.")
    for child in node:
        _drawing(child, view, kind, target, field)


def audit(svg: ET.Element | bytes | str | Path) -> None:
    """Raise ValueError on any Illustrator interchange violation."""
    if isinstance(svg, Path):
        svg = svg.read_bytes()
    root = ET.fromstring(svg) if isinstance(svg, (str, bytes)) else svg
    _geometry(root)
    _references(root)
    _drawing(root)
    # Every placed figure must retain its own view, even on a mixed media plate.
    panels = [g for g in root if g.get("data-panel")]
    if not panels and not any(g.get("id") == "placeholders" for g in root):
        panels = [root]
    for panel in panels:
        if not any(g.get("data-view-id") for g in panel):
            raise ValueError("Missing semantic SVG view.")
        spatial = {
            g.get("data-view-id") for g in panel if g.get("data-view-type") == "cartesian_3d"
        }
        for name in spatial:
            nodes = [
                g for group in panel if group.get("data-view-id") == name for g in group.iter()
            ]
            for d in "xyz":
                groups = [g for g in nodes if g.get("data-target") == f"axis:{name}:{d}"]
                if sum(g.get("data-title-count") == "1" for g in groups) != 1 or not any(
                    item.get("data-role") == "tick_label" for g in groups for item in g.iter()
                ):
                    raise ValueError(f"Missing spatial axis {d} title or ticks.")
            if not any(g.get("data-role") == "data" and g.get("data-kind") for g in nodes):
                raise ValueError("Missing spatial vector geometry.")
