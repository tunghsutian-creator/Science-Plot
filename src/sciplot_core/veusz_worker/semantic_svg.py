"""Replay audited native widgets at print DPI, retaining editable text and specimen identities."""

from base64 import b64decode
from io import BytesIO, StringIO
import re
import xml.etree.ElementTree as ET

from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_backends.figure_marks import graph_path
from sciplot_core.studio_core.native_export_adapter import EXPORT_DPI
from sciplot_core.studio_core.svg_interop_audit import audit
from sciplot_core.studio_core.svg_markers import serialize
from . import svg_clips


def groups(ir, names):
    """Join native widget paths to the audited identities, independently of paint order."""
    marks, mapping, detail = {}, {}, set()
    owners = {graph_path(v["id"]): v["id"] for v in ir["views"]}
    guides = {g["id"]: g for g in ir["guides"]}
    for view in ir["views"]:
        for layer in view["layers"]:
            target = layer["id"]
            if target.startswith("aux:"):
                # Display-only connectors and value labels share the authored binding.
                target = next(
                    (
                        source["id"]
                        for source in view["layers"]
                        if not source["id"].startswith("aux:")
                        and source.get("binding_id") == layer["binding_id"]
                    ),
                    view["id"],
                )
            raw = layer.get("sample_id") or names.get(layer["dataset_id"], layer["label"])
            slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(raw)).strip("-") or "data"
            name = "Sample-" + slug if layer.get("sample_id") else target.split(":")[-1]
            if layer["role"] == "guide" and target.startswith("layer:reference:"):
                name, target = "annotations", target.replace("layer:reference:", "decoration:", 1)
            for m in layer["marks"]:
                label = {
                    "bar": "bars",
                    "errorbar": "errorbars",
                    "band": "fit-envelope",
                    "scalar_grid": "field",
                }.get(m["type"], name)
                marks[m["id"]] = (label, target, view["id"])
                if (
                    m["type"] in {"stick", "segment", "polygon", "text"}
                    or layer["mappings"].keys() & {"group_id", "order"}
                    or "parts" in m
                ):
                    detail.add(m["id"])
    for node in drawing_plan(ir):
        path = node["path"]
        key = node.get("mark_id") or node.get("semantic_id", "")
        owner = node.get("view_id") or next(
            (v for p, v in owners.items() if path == p or path.startswith(p + "/")), None
        )
        target = owner or "panel"
        name = "guides" if owner else "paper"
        part = None
        if node.get("role") == "break_slash":
            name, target = "axes", node["axis_target"]
            part = (path, "slash-" + str(node["slash"]), {"data-kind": "break-slash"})
        elif "axis_target" in node and node["type"] == "label":
            name, target = "axes", node["axis_target"]
            owner = "view:" + target.split(":")[1]
        elif node.get("mirror_label"):
            name = "axes"
            target = node["mirror_label"]
            part = (key, "category", {"data-kind": "mirror-category"})
        elif node.get("strip"):
            name = "annotations"
            part = (
                key,
                "strip-" + node["strip"],
                {"data-kind": "facet-strip", "data-side": node["strip"]},
            )
        elif node.get("role") == "strip_background":
            name = "annotations"
        elif key.startswith("context:") and key in marks:
            name = "context"
            part = (key, "trace", {"data-kind": "context-trace", "data-role": "guide"})
        elif node.get("role") in ("grid", "zoom_callout"):
            name = node["role"]
            target = owner = node["line_target"]
        elif node.get("role") == "ribbon":
            name = "ribbons"
        elif node.get("segment_target"):
            name, target = "segment-labels", node["segment_target"]
        elif kind := node.get("caption_kind"):
            target = node["caption_target"]
            name = target.split(":")[-1] + "__labels"
            part = (key, f"{kind}-{node['row']}", {"data-kind": kind, "data-row": str(node["row"])})
        elif node.get("reference_layer"):
            name, target = "reference-card", node["reference_layer"]
        elif node.get("decoration_target"):
            target = node["decoration_target"]
            owner = "view:" + target.split(":")[1]
            name = "annotations"
        elif name_key := node.get("scale_guide"):
            name = name_key + "_key"
            target = "guide:" + name_key + "-" + owner[5:]
        elif node.get("role") == "colorbar":
            name = "colorbar"
            target = "guide:colorbar-" + owner[5:]
        elif node["type"] == "image" and owner:
            name = "field"
            target = next(
                obj["id"]
                for v in ir["views"]
                if v["id"] == owner
                for obj in v["layers"]
                if any(m["type"] == "scalar_grid" for m in obj["marks"])
            )
        elif key in marks:
            name, target, owner = marks[key]
        elif node["type"] in {"svgfile", "imagefile"} or "/media_" in path:
            name = "media"
            layer = next(
                (obj for v in ir["views"] if v["id"] == owner for obj in v["layers"]), None
            )
            if layer:
                target = layer["id"]
            detail.add(key)
        elif (
            key.startswith("axis:")
            or node.get("role") in ("axis_grid", "axis_label", "tick_label")
            or node["type"] == "axis"
        ):
            name = "axes"
            if node["type"] == "axis" and "axis_target" in node:
                # Each facet has a separate title, all edit the same source axis.
                target = node["axis_target"]
                name = "axes-" + path.rsplit("/", 1)[-1]
            elif key.startswith("axis:"):
                target = key.split(":tick:")[0]
        elif (
            key in guides
            or node.get("role") in {"colorbar", "legend"}
            or node["type"] == "key"
            or "/legend" in path
        ):
            name = "colorbar" if node.get("role") == "colorbar" else "legend"
            target = next(
                (
                    k
                    for k, g in guides.items()
                    if key.startswith(k) or g.get("view_id") == owner and g["type"] == name
                ),
                target,
            )
            if target in guides:
                owner = guides[target].get("view_id", owner)
        elif node["type"] in {"graph", "scene3d"}:
            name = "frame"
        if node["type"] == "scipath":
            if "axis_target" in node:
                name, target = "axes", node["axis_target"]
            part = (
                path,
                node["part"] + "-" + str(node["row"]),
                {"data-kind": node["part"], "data-row": str(node["row"])},
            )
        if "error_axis" in node:
            axis, row, stroke = node["error_axis"], node["error_row"], node["error_stroke"]
            part = (
                key,
                f"{axis}-error-{row}-{stroke}",
                {"data-error-axis": axis, "data-row": str(row), "data-stroke": stroke},
            )
        if key in detail:
            attrs = {
                "data-" + k: str(node[k + "_id"]) for k in ("group", "ring") if k + "_id" in node
            }
            part = (node.get("semantic_id", key), path.rsplit("/", 1)[-1], attrs)
        if owner and len(owners) > 1 and name != "ribbons":
            name = owner.removeprefix("view:") + "__" + name
        title_lines = 0
        if node.get("role") == "axis_label":
            settings = node["settings"]
            if node["type"] != "axis":
                title_lines = 1
            elif settings.get("label") and not settings.get("Label/hide"):
                # Veusz paints a native axis title before its tick labels.
                title_lines = 1 + settings["label"].count(r"\\")
        mapping[path] = (name, target.partition(":segment:")[0], owner, part, title_lines)
    return mapping


def view_metadata(ir):
    from sciplot_core.plot_layout.decorations import physical_projection

    panels = {p["view_id"]: p for p in ir["layout"]["panels"]}
    scales = {s["id"]: s for s in ir["scales"]}
    result = {}
    for view in ir["views"]:
        key = view["id"]
        if key not in panels:
            continue
        attrs = {
            "data-view-id": key.removeprefix("view:").partition(":segment:")[0],
            "data-target": key.partition(":segment:")[0],
            "data-plot-mm": ",".join(map(str, panels[key]["plot_mm"])),
        }
        if "orientation" in view:
            attrs["data-orientation"] = view["orientation"]
        if "media" in view:
            attrs["data-view-type"] = "media_view"
        elif "record_plot" in view:
            attrs["data-view-type"] = view["record_plot"]["kind"]
        elif "coordinate" in view:
            attrs["data-view-type"] = view["coordinate"]["kind"]
        elif physical_projection(ir) and any("spokes" in layer for layer in view["layers"]):
            attrs["data-view-type"] = "radar"
        else:
            if physical_projection(ir) and any(layer.get("facet") for layer in view["layers"]):
                attrs["data-facet"] = "horizontal"
            if "waterfall" in view:
                attrs["data-view-type"] = "waterfall"
            elif "segment" in panels[key]:
                attrs["data-view-type"] = "axis_break"
                attrs["data-segment"] = str(panels[key]["segment"])
            for axis in view["axes"]:
                scale = scales[axis["scale_id"]]
                dim = scale["dimension"]
                attrs[f"data-{dim}-domain"] = ",".join(
                    map(str, [*scale["domain"], scale["transform"]])
                )
                attrs[f"data-{dim}-direction"] = scale["direction"]
        result[key] = attrs
    return result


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


_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_TEXT_STYLE = {"font-family", "font-size", "font-weight", "font-style", "fill", "fill-opacity"}


def _label(runs):
    """Keep the printer origins, including explicit resets after a script."""
    first = runs[0]
    first.set(_SPACE, "preserve")
    if len(runs) == 1:
        return first
    parent = ET.Element("text", first.attrib.copy())
    for key in ("font-weight", "font-style"):
        if any(run.get(key) != first.get(key) for run in runs):
            parent.attrib.pop(key, None)
    parent.set("font-size", max((run.get("font-size") for run in runs), key=float))
    for i, run in enumerate(runs):
        attrs = {k: v for k, v in run.items() if k in _TEXT_STYLE and v != parent.get(k)}
        if i:
            attrs.update(x=run.get("x"), y=run.get("y"))
        ET.SubElement(parent, "tspan", attrs).text = run.text
    return parent


def _labels(items, axis, title_lines):
    """A single native record may contain a title and many independent ticks."""
    runs = []
    end = None
    for item in items:
        if item.tag == "text":
            advance = item.attrib.pop("data-advance", item.attrib.pop("textLength", None))
            x, y = float(item.get("x")), float(item.get("y"))
            if runs:
                prev = runs[-1]
                size = max(float(prev.get("font-size")), float(item.get("font-size")))
                # Veusz rounds origins and advances separately to hundredths of a point.
                contiguous = (
                    end is not None
                    and abs(x - end) < 0.031
                    and abs(y - float(prev.get("y"))) < size
                )
                same_frame = all(
                    item.get(key) == prev.get(key) for key in ("transform", "clip-path")
                )
                if same_frame and not contiguous and title_lines > 1:
                    title_lines -= 1
                elif not same_frame or not contiguous:
                    yield _label(runs)
                    runs = []
                    title_lines = 0
            if axis:
                item.set("data-role", "axis_label" if title_lines else "tick_label")
            runs.append(item)
            end = x + float(advance) if advance is not None else None
        else:
            if runs:
                yield _label(runs)
                runs = []
                title_lines = 0
            yield item
    if runs:
        yield _label(runs)


def _colorbar(item, definitions, key):
    """Represent the native one-dimensional 720 dpi colour ramp as editable stops."""
    from PIL import Image

    href = item.attrib.pop("{http://www.w3.org/1999/xlink}href")
    with Image.open(BytesIO(b64decode(href.split(",", 1)[1]))) as image:
        rgba = image.convert("RGBA")
        column = rgba.crop((0, 0, 1, rgba.height))
        if column.resize(rgba.size, Image.Resampling.NEAREST).tobytes() != rgba.tobytes():
            raise ValueError("A colour scale must be uniform across its width.")
        gradient = ET.SubElement(
            definitions, "linearGradient", id=key, x1="0", y1="0", x2="0", y2="1"
        )
        for y in range(column.height):
            r, g, b, a = column.getpixel((0, y))
            stop = ET.SubElement(gradient, "stop", offset=f"{(y + 0.5) / column.height:.9g}")
            stop.set("stop-color", f"#{r:02x}{g:02x}{b:02x}")
            if a != 255:
                stop.set("stop-opacity", f"{a / 255:.9g}")
    item.tag = "rect"
    item.attrib.pop("preserveAspectRatio", None)
    item.set("stroke", "none")
    item.set("fill", f"url(#{key})")


def _document(raw, layers, mm, *, metadata, fields=(), inks=None, archival=False):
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
    rectangles = {f"url(#{el.get('id')})": svg_clips.rectangle(el) for el in defs}
    full_page = (
        {
            f"url(#{el.get('id')})"
            for el in defs
            if len(el) and el[0].get("d", "").startswith("m0,0l")
        }
        if archival
        else set()
    )
    used = set()
    definitions = ET.Element("defs")
    reserved = {el.get("id") for el in defs}
    counts = {}

    def unique(key):
        candidate = key
        while candidate in reserved:
            counts[key] = counts.get(key, 1) + 1
            candidate = f"{key}--{counts[key]}"
        reserved.add(candidate)
        return candidate

    previous = last_owner = container = None
    for record in drawing:
        group, address, owner, subgroup, title_lines = layers[int(record.attrib.pop("data-record"))]
        target = None
        axis = not archival and address.startswith("axis:")
        original = (group, address, subgroup)
        elements = _flatten(record, {})
        for primitive in elements if archival else _labels(elements, axis, title_lines):
            if archival and "data-advance" in primitive.attrib:
                primitive.attrib = {
                    ("textLength" if k == "data-advance" else k): v for k, v in primitive.items()
                }
            group, address, subgroup = original
            item = primitive
            if (
                inks
                and metadata.get(owner, {}).get("data-view-type") == "cartesian_3d"
                and group.endswith("frame")
            ):
                code = next((item.get(k) for k in ("fill", "stroke") if item.get(k) in inks), None)
                if code:
                    address, mark, part, ink = inks[code]
                    part, _, level = part.partition(":")
                    guide = part in ("xy", "xz", "yz", "floor-contour") or part.startswith("drop-")
                    group = ("guides-" if guide else "series-") + address.split(":")[-1]
                    for k in ("fill", "stroke"):
                        if item.get(k) == code:
                            item.set(k, ink)
                    subgroup = (
                        mark,
                        part,
                        {
                            "data-role": "guide" if guide else "data",
                            "data-kind": part,
                            **({"data-level": level} if level else {}),
                        },
                    )
                    target = None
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
            if owner != last_owner or container is None:
                last_owner = owner
                container = (
                    ET.SubElement(root, "g", dict(metadata[owner], id=unique("view-" + owner[5:])))
                    if owner in metadata
                    else root
                )
            identity = (group, address, owner)
            if identity != previous:
                targets[group] = ET.SubElement(
                    container, "g", {"id": unique(group), "data-target": address}
                )
                previous = identity
            parent = targets[group]
            if not archival and group.split("__")[-1] in ("grid", "zoom_callout"):
                parent.set("data-kind", group.split("__")[-1])
            if axis:
                parent.set(
                    "data-title-count", "1" if title_lines else parent.get("data-title-count", "0")
                )
            if not archival and address in fields:
                parent.set("data-layer-type", "scalar_grid")
            if not archival and item.tag == "image":
                if address.startswith("guide:colorbar-"):
                    _colorbar(item, definitions, unique("color-ramp"))
                elif metadata.get(owner, {}).get("data-view-type") == "media_view":
                    item.set("data-raster", "media")
            if subgroup:
                # Qt records closeSubpath as a final line back to the first point.
                # Preserve closure explicitly for editors even after SVG rounding.
                if (
                    subgroup[2].get("data-kind") in ("rose_sector", "ribbon")
                    and item.tag == "path"
                    and not item.get("d", "").lower().endswith("z")
                ):
                    item.set("d", item.get("d") + "z")
                if target is None:
                    semantic, part, attrs = subgroup
                    target = ET.SubElement(
                        parent,
                        "g",
                        {
                            "id": unique("primitive-" + part),
                            "data-mark": semantic,
                            "data-target": address,
                            **({"data-title-count": str(title_lines)} if axis else {}),
                            **attrs,
                        },
                    )
                parent = target
            clip = item.attrib.pop("clip-path", None)
            if clip and (
                clip not in full_page
                if archival
                else not svg_clips.contained(item, rectangles.get(clip))
            ):
                used.add(clip)
                # Never move a clipped shape across an intervening painted sibling.
                attrs = {"clip-path": clip}
                if len(parent) and parent[-1].tag == "g" and parent[-1].attrib == attrs:
                    parent = parent[-1]
                else:
                    parent = ET.SubElement(parent, "g", attrs)
            parent.append(item)
    for g in targets.values():
        if len(g) == 1 and g[0].tag == "g" and "id" not in g[0].attrib:
            child = g[0]
            g.attrib.update(child.attrib)
            g.remove(child)
            g.extend(list(child))
    for el in defs:
        if f"url(#{el.get('id')})" in used:
            definitions.append(el)
    if len(definitions):
        root.insert(0, definitions)
    return serialize(root, version="2") if archival else serialize(root)


def export(document, ir, names, path):
    from PyQt6.QtGui import QPainter
    from veusz.document import PaintHelper, svg_export

    dpi = (EXPORT_DPI, EXPORT_DPI)
    size = document.pageSize(0, dpi=dpi, integer=False)
    helper = PaintHelper(document, size, dpi=dpi)
    inks = {}
    if any(v.get("coordinate", {}).get("kind") == "cartesian_3d" for v in ir["views"]):
        document._sciplot_svg_inks = inks
    try:
        document.paintTo(helper, 0)
    finally:
        document.__dict__.pop("_sciplot_svg_inks", None)
    output = StringIO()
    mm = [ir["layout"][k + "_mm"] for k in ("width", "height")]
    device = svg_export.SVGPaintDevice(
        output, mm[0] / 25.4, mm[1] / 25.4, writetextastext=True, dpi=72, scale=72 / EXPORT_DPI
    )
    archival = names.get("archive_svg_format") == "2"
    mapping = groups(ir, names["samples"] if archival else names)
    layers = []
    painter = QPainter(device)
    engine = device.engine
    base = engine.celement

    def paint(state):
        # Each Veusz record begins at the same printer origin.
        engine.celement = svg_export.SVGElement(base, "g", f'data-record="{len(layers)}"')
        engine.oldstate = [None, None, None]
        layers.append(mapping.get(state.widget.path, ("paper", "panel", None, None, 0)))
        painter.save()
        state.record.play(painter)
        painter.restore()
        for child in state.children:
            paint(child)

    try:
        paint(helper.rootstate)
    finally:
        painter.end()
    fields = {
        layer["id"]
        for view in ir["views"]
        for layer in view["layers"]
        if any(mark["type"] == "scalar_grid" for mark in layer["marks"])
    }
    vector = _document(
        output.getvalue(),
        layers,
        mm,
        metadata=view_metadata(ir),
        fields=fields,
        inks={v: k for k, v in inks.items()},
    )
    audit(vector)
    if archival:
        # Preserve historical text lengths and native clips only when comparing original
        # archive bytes. The audited Illustrator representation remains the default.
        vector = _document(output.getvalue(), layers, mm, metadata=view_metadata(ir), archival=True)
    path.write_bytes(vector)
