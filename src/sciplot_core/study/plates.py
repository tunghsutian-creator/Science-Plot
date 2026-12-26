"""Assemble audited panels at their native point sizes. Only translate the artwork."""

from io import BytesIO
from math import isfinite
from xml.etree import ElementTree as ET

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    TextStringObject,
    RectangleObject,
)

from .composer import bounds, height_mm, items as group_items, box, DEFAULT_COLUMNS
from . import plate_labels, sections
from .plate_labels import PT

NS = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"


figure_id = sections.figure_id


def planned(grid, *, rebuttal=False):
    from .composer import check_unique

    check_unique(grid)
    result = {}
    for g, code in sections.numbered(grid, rebuttal=rebuttal):
        items = group_items(g)
        if items:
            if code in result:
                raise ValueError("请选择不同的 Figure 编号。")
            result[code] = items
    return result


def width(items):
    return items[0][1]["page_mm"][0] if "page_mm" in items[0][1] else sum(DEFAULT_COLUMNS)


def height(items):
    if "page_mm" in items[0][1]:
        return items[0][1]["page_mm"][1]
    return height_mm(max(bounds(c)[0] for _, c in items if c["kind"] != "empty"))


def rectangle(cell):
    rect = cell["box_mm"] if "box_mm" in cell else box(cell, {})
    return tuple(v * PT for v in rect)


def svg(items, panels, spec):
    mm = height(items)
    page = ET.Element(
        "svg",
        xmlns=NS,
        width=f"{width(items):.14g}mm",
        height=f"{mm:.14g}mm",
        viewBox=f"0 0 {width(items) * PT:.6f} {mm * PT:.6f}",
    )
    definitions = ET.Element("defs")
    ET.SubElement(page, "rect", id="paper", width="100%", height="100%", fill="#ffffff")
    frames = ET.Element("g", id="placeholders")
    labels = ET.Element(
        "g",
        id="labels",
        **{"font-family": spec["family"], "font-size": f"{spec['size']:g}", "font-weight": "bold"},
    )
    for label, c in items:
        x, y, w, h = rectangle(c)
        if c["kind"] == "panel":
            artwork = ET.fromstring(panels[c["panel"]])
            if any(
                not isfinite(float(v)) or abs(float(v) - d) > 0.001
                for v, d in zip(artwork.get("viewBox").split(), (0, 0, w, h), strict=True)
            ):
                raise ValueError("Panel size differs from its plate slot.")
            if artwork.findall(".//{*}svg"):
                raise ValueError("Expected single-viewport panel artwork.")
            for el in artwork.iter():
                el.tag = el.tag.removeprefix("{" + NS + "}")
                # Inline HTML recognizes xlink:href, but not an arbitrary XML
                # namespace alias. Keep the spelling independent of ET's registry.
                if f"{{{XLINK}}}href" in el.attrib:
                    page.attrib = {"xmlns:xlink": XLINK, **page.attrib}
                    el.attrib = {k.replace(f"{{{XLINK}}}", "xlink:"): v for k, v in el.items()}
                if "id" in el.attrib:
                    el.set("id", label + "-" + el.get("id"))
                for k, value in el.items():
                    if "url(#" in value:
                        el.set(k, value.replace("url(#", "url(#" + label + "-"))
                    elif k in ("href", "xlink:href") and value.startswith("#"):
                        el.set(k, "#" + label + "-" + value[1:])
                if el.tag == "rect":
                    # Percentages would otherwise refer to the entire plate viewport.
                    for dim, size in (("width", w), ("height", h)):
                        if el.get(dim) == "100%":
                            el.set(dim, f"{size:.6f}")
            attrs = {
                k: v
                for k, v in artwork.items()
                if k not in ("width", "height", "viewBox", "id", "x", "y")
            }
            attrs["id"] = "panel-" + label
            attrs["data-panel"] = c["panel"]
            if x or y:
                shift = f"translate({x:.6f},{y:.6f})"
                attrs["transform"] = (shift + " " + attrs.get("transform", "")).rstrip()
            layer = ET.SubElement(page, "g", attrs)
            for child in artwork:
                if child.tag == "defs":
                    definitions.extend(child)
                else:
                    layer.append(child)
        elif c["kind"] == "placeholder":
            rect = ET.SubElement(
                frames,
                "rect",
                id="placeholder-" + label,
                x=str(x + 0.5),
                y=str(y + 0.5),
                width=str(w - 1),
                height=str(h - 1),
                fill="none",
                stroke="#c7c7cc",
                **{"stroke-width": "0.5", "stroke-dasharray": "3 3"},
            )
            ET.SubElement(rect, "title").text = c.get("note", "")
        lx, ly = plate_labels.position(spec, x, y)
        ET.SubElement(labels, "text", x=str(lx), y=str(ly)).text = plate_labels.format_label(
            label, spec
        )
    if len(definitions):
        page.insert(0, definitions)
    if len(frames):
        page.append(frames)
    page.append(labels)
    return ET.tostring(page, encoding="utf-8", xml_declaration=True)


def pdf(items, panels, spec, renderer=None, *, headings=None):
    def dictionary(**fields):
        return DictionaryObject({NameObject("/" + k): v for k, v in fields.items()})

    writer = PdfWriter()
    writer.pdf_header = "%PDF-1.7"
    top = height(items) * PT
    page = writer.add_blank_page(width=width(items) * PT, height=top)
    objects, props = dictionary(), dictionary()
    page[NameObject("/Resources")] = dictionary(XObject=objects, Properties=props)
    commands, frames, labels = [], [], []

    def layer(key, lines):
        tag = NameObject("/" + key)
        props[tag] = writer._add_object(
            dictionary(Type=NameObject("/OCG"), Name=TextStringObject(key))
        )
        commands.extend([f"/OC {tag} BDC", "q", *lines, "Q", "EMC"])

    readers = {}

    def form_object(key, raw):
        readers[key] = PdfReader(BytesIO(raw))
        source = readers[key].pages[0]
        form = DecodedStreamObject()
        form.set_data(source.get_contents().get_data())
        form.update(
            dictionary(
                Type=NameObject("/XObject"),
                Subtype=NameObject("/Form"),
                BBox=RectangleObject(source.mediabox),
                Resources=source["/Resources"].clone(writer),
            )
        )
        objects[NameObject("/" + key)] = writer._add_object(form.flate_encode())
        return source.mediabox

    for label, c in items:
        x, y, w, h = rectangle(c)
        if c["kind"] == "panel":
            name = c["panel"]
            box = form_object(label, panels[name])
            if abs(float(box.width) - w) > 0.001 or abs(float(box.height) - h) > 0.001:
                raise ValueError(f"{name} PDF 与拼版尺寸不同。")
            layer(
                "panel-" + label,
                [
                    f"1 0 0 1 {x - float(box.left):.6f} {top - y - float(box.top):.6f} cm /{label} Do"
                ],
            )
        elif c["kind"] == "placeholder":
            frames.append(f"{x + 0.5:.5f} {top - y - h + 0.5:.5f} {w - 1:.5f} {h - 1:.5f} re S")
        if headings:
            labels.append((headings[label], x + spec["left"], spec["size"] * 1.6))
        else:
            labels.append(
                (plate_labels.format_label(label, spec), *plate_labels.position(spec, x, y))
            )
    if frames:
        layer("placeholders", ["0.78 G 0.5 w [3 3] 0 d", *frames])
    overlay = form_object(
        "Labels", plate_labels.layer(spec, labels, width(items) * PT, top, renderer)
    )
    layer("labels", [f"1 0 0 1 0 {top - float(overlay.top):.6f} cm /Labels Do"])
    groups = ArrayObject(props.values())
    writer.root_object[NameObject("/OCProperties")] = dictionary(
        OCGs=groups, D=dictionary(Order=groups, ON=groups)
    )
    stream = DecodedStreamObject()
    stream.set_data(("\n".join(commands) + "\n").encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()
