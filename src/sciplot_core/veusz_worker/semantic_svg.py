"""Replay audited native widgets at print DPI, retaining editable text and specimen identities."""

from io import StringIO
import re
import xml.etree.ElementTree as ET

from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_backends.figure_marks import graph_path
from sciplot_core.studio_core.native_export_adapter import EXPORT_DPI
from sciplot_core.studio_core.svg_markers import serialize


def groups(ir, names):
    mapping = {}
    marks = {}
    detail = set()
    ids = {}
    for view in ir["views"]:
        for layer in view["layers"]:
            if layer["role"] == "guide":
                continue
            raw = names.get(layer["dataset_id"], layer["label"])
            if raw not in ids:
                slug = re.sub(r"[^\w.-]+", "-", raw).strip("-") or "data"
                name = "series-" + slug
                if name in ids.values():
                    name += f"-{len(ids) + 1}"
                ids[raw] = name
            for m in layer["marks"]:
                marks[m["id"]] = ids[raw]
                if (
                    m["type"] in {"segment", "polygon", "text"}
                    or layer["mappings"].keys() & {"group_id", "order"}
                    or "parts" in m
                ):
                    detail.add(m["id"])
    owners = {graph_path(p["view_id"]): p["view_id"] for p in ir["layout"]["panels"]}
    for node in drawing_plan(ir):
        path = node["path"]
        semantic = node.get("mark_id", node.get("semantic_id"))
        if node.get("role") in ("axis_grid", "axis_label", "tick_label") or node["type"] == "axis":
            group = "axes"
        elif node["type"] in {"svgfile", "imagefile"} or "/media_" in path:
            group = "series-media"
            detail.add(node["semantic_id"])
        elif node["type"] == "image":
            group = "series-field"
        elif (
            node.get("role") in {"colorbar", "legend"}
            or node["type"] == "key"
            or "/legend_" in path
        ):
            group = "legend"
        elif node["type"] in ("document", "page", "graph") or path == "/page1/background":
            group = "paper"
        else:
            group = marks.get(semantic, "guides")
        if len(owners) > 1:
            owner = node.get("view_id") or next(
                (
                    key
                    for prefix, key in owners.items()
                    if path == prefix or path.startswith(prefix + "/")
                ),
                None,
            )
            if owner:
                group = owner.replace(":", "-") + "--" + group
        if semantic in detail:
            attrs = {
                "data-" + k: str(node[k + "_id"]) for k in ("group", "ring") if k + "_id" in node
            }
            group = (group, node["semantic_id"], path.rsplit("/", 1)[-1], attrs)
        mapping[path] = group
    return mapping


def _flatten(element, attrs):
    merged = attrs | element.attrib
    if "transform" in attrs and "transform" in element.attrib:
        merged["transform"] = attrs["transform"] + " " + element.attrib["transform"]
    if element.tag == "g":
        for child in element:
            yield from _flatten(child, merged)
    elif element.tag != "path" or element.get("d", "").strip():
        if "font-size" in merged:
            merged["font-size"] = format(float(merged["font-size"]), ".14g")
        element.attrib = merged
        element.tail = None
        yield element


def _document(raw, layers, mm, *, ordered=False):
    source = ET.fromstring(raw)
    root = ET.Element(
        "svg",
        {
            "xmlns": "http://www.w3.org/2000/svg",
            "width": f"{mm[0]:.14g}mm",
            "height": f"{mm[1]:.14g}mm",
            "viewBox": "0 0 " + " ".join(f"{n * 72 / 25.4:.6f}" for n in mm),
            "stroke-linecap": "square",
            "stroke-linejoin": "bevel",
            "fill-rule": "evenodd",
            "stroke": "#000",
        },
    )
    for el in source.iter():
        el.tag = el.tag.split("}")[-1]
    # Expand the painter's marker prototypes before flattening inherited
    # transforms. A reference to the first translated copy would move every point.
    prototypes = {e.attrib.pop("id"): e.attrib for e in source.iter("path") if "id" in e.attrib}
    for el in source.iter("use"):
        ref = el.attrib.pop("{http://www.w3.org/1999/xlink}href")
        el.tag = "path"
        if "x" in el.attrib:
            x, y = el.attrib.pop("x"), el.attrib.pop("y")
            el.set("transform", f"translate({x},{y})")
        el.attrib.update(prototypes[ref[1:]])
    defs = source.find("defs")
    drawing = source.find("g")
    targets = {}
    full = {f"url(#{el.get('id')})" for el in defs if el[0].get("d", "").startswith("m0,0l")}
    used = set()
    clips = {}
    previous = None
    counts = {}
    for record in drawing:
        group = layers[int(record.attrib.pop("data-record"))]
        subgroup = None
        if isinstance(group, tuple):
            group, semantic, part, attrs = group
            subgroup = (semantic, part, attrs)
        target = None
        for primitive in _flatten(record, {}):
            item = primitive
            if group == "paper" and item.get("stroke") == "none":
                if group in targets:
                    continue
                item = ET.Element(
                    "rect",
                    {
                        "width": "100%",
                        "height": "100%",
                        "fill": item.get("fill", "#fff"),
                        "stroke": "none",
                    },
                )
            if group not in targets or (ordered and group != previous and group != "paper"):
                counts[group] = counts.get(group, 0) + 1
                ident = group if counts[group] == 1 else f"{group}--{counts[group]}"
                targets[group] = ET.SubElement(root, "g", id=ident)
                if ident != group:
                    targets[group].set("data-target", group)
            previous = group
            parent = targets[group]
            if subgroup:
                if target is None:
                    semantic, part, attrs = subgroup
                    target = ET.SubElement(
                        parent, "g", {"id": "primitive-" + part, "data-mark": semantic, **attrs}
                    )
                parent = target
            if clip := item.attrib.pop("clip-path", None):
                if clip in full:
                    parent.append(item)
                    continue
                used.add(clip)
                if (parent, clip) not in clips:
                    clips[parent, clip] = ET.SubElement(parent, "g", {"clip-path": clip})
                parent = clips[parent, clip]
            parent.append(item)
    for g in targets.values():
        if len(g) == 1 and g[0].tag == "g" and "id" not in g[0].attrib:
            child = g[0]
            g.attrib.update(child.attrib)
            g.remove(child)
            g.extend(list(child))
    definitions = ET.Element("defs")
    for el in defs:
        if f"url(#{el.get('id')})" in used:
            definitions.append(el)
    if len(definitions):
        root.insert(0, definitions)
    return serialize(root)


def export(document, ir, names, path):
    from PyQt6.QtGui import QPainter
    from veusz.document import PaintHelper, svg_export

    dpi = (EXPORT_DPI, EXPORT_DPI)
    size = document.pageSize(0, dpi=dpi, integer=False)
    helper = PaintHelper(document, size, dpi=dpi)
    document.paintTo(helper, 0)
    output = StringIO()
    mm = [ir["layout"][k + "_mm"] for k in ("width", "height")]
    device = svg_export.SVGPaintDevice(
        output, mm[0] / 25.4, mm[1] / 25.4, writetextastext=True, dpi=72, scale=72 / EXPORT_DPI
    )
    mapping = groups(ir, names)
    layers = []
    painter = QPainter(device)
    engine = device.engine
    base = engine.celement

    def paint(state):
        # Each Veusz record begins at the same printer origin.
        engine.celement = svg_export.SVGElement(base, "g", f'data-record="{len(layers)}"')
        engine.oldstate = [None, None, None]
        layers.append(mapping.get(state.widget.path, "guides"))
        painter.save()
        state.record.play(painter)
        painter.restore()
        for child in state.children:
            paint(child)

    try:
        paint(helper.rootstate)
    finally:
        painter.end()
    path.write_bytes(
        _document(
            output.getvalue(),
            layers,
            mm,
            ordered=len(ir["views"]) > 1
            or any(v.get("decorations") or v.get("contour") for v in ir["views"]),
        )
    )
