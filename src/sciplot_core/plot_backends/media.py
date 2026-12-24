"""Native embedded media and auditable vector annotations in the same graph."""

from hashlib import sha256
from base64 import b64decode

from sciplot_core.foundation.media import native_payload
from .figure_marks import graph_path, line_settings, text_settings
from .native_primitives import native_name


def nodes(ir, view):
    media = view["media"]
    owner = view["id"]
    key = media["sha256"]
    w, h = media["intrinsic"]["size"]
    box = next(p["plot_mm"] for p in ir["layout"]["panels"] if p["view_id"] == owner)
    style = view["axes"][0]["style"]
    result = []

    def add(kind, name, settings, role):
        identity = owner + ":" + name
        result.append(
            dict(
                path=graph_path(owner) + "/" + native_name("media", identity),
                type=kind,
                semantic_id=identity,
                role=role,
                view_id=owner,
                allowed_bounds_mm=box,
                settings=dict(positioning="relative", **settings),
            )
        )

    def point(p):
        x, y = p
        if not (0 <= x <= w and 0 <= y <= h):
            raise ValueError("Media annotation outside its target.")
        return x / w, 1 - y / h

    def label(name, text, anchor, color):
        x, y = point(anchor)
        add(
            "label",
            name,
            dict(
                xPos=[x],
                yPos=[y],
                **text_settings(text, dict(style, color=color, align_h="center", align_v="center")),
            ),
            "annotation",
        )

    def line(name, start, end, color, arrow=False):
        x, y = point(start)
        u, v = point(end)
        if (x, y) == (u, v):
            raise ValueError("A vector annotation requires distinct endpoints.")
        add(
            "line",
            name,
            dict(
                mode="point-to-point",
                clip=True,
                xPos=[x],
                yPos=[y],
                xPos2=[u],
                yPos2=[v],
                arrowright="arrow" if arrow else "none",
                arrowSize="3.5pt",
                **line_settings(
                    dict(line_color=color, line_width_pt=style["line_width_pt"], line_style="solid")
                ),
            ),
            "media_overlay",
        )

    ids = set()
    for note in media.get("annotations", ()):
        name = "annotation:" + note["id"]
        if name in ids or note["target"] != media["asset_id"]:
            raise ValueError("Use unique annotations addressing this asset explicitly.")
        ids.add(name)
        if note["type"] == "text":
            label(name, note["text"], note["at"], note["color"])
        else:
            line(name, note["start"], note["end"], note["color"], note.get("arrow", False))
    if bar := media.get("scale_bar"):
        calibration = media.get("calibration")
        if (
            not calibration
            or not calibration["evidence"].strip()
            or calibration["unit"] != bar["unit"]
        ):
            raise ValueError("A scale bar requires matching, documented sample calibration.")
        x, y = bar["at"]
        length = bar["length"] / calibration["units_per_pixel"]
        line("scale", [x, y], [x + length, y], bar["color"])
        label(
            "scale-label",
            f"{bar['length']:g} {bar['unit']}",
            (x + length / 2, y - 2.6 * h / box[3]),
            bar["color"],
        )
    kind, field, encoded = native_payload(ir["resources"][key], media)
    add(
        kind,
        "image",
        {
            "filename": "{embedded}",
            field: encoded,
            "width": [1.0],
            "height": [1.0],
            "xPos": [0.5],
            "yPos": [0.5],
            "aspect": False,
            "clip": True,
            "Border/hide": True,
            "Fill/hide": True,
        },
        "media",
    )
    return result


def audit(ir, view, loaded):
    from .figure_audit import _same
    from PyQt6.QtCore import QByteArray
    from PyQt6.QtSvg import QSvgRenderer
    from PyQt6.QtGui import QImage

    for node in nodes(ir, view):
        widget = loaded.resolveWidgetPath(None, node["path"])
        if widget.typename != node["type"] or any(
            not _same(loaded.resolveSettingPath(widget, k).get(), v)
            for k, v in node["settings"].items()
        ):
            raise ValueError("Media widget settings differ after native reload.")
        if node["role"] == "media":
            svg = node["type"] == "svgfile"
            raw = b64decode(
                widget.settings.get("embeddedSVGData" if svg else "embeddedImageData").get(),
                validate=True,
            )
            if svg:
                if not QSvgRenderer(QByteArray(raw)).isValid():
                    raise ValueError("Invalid native static SVG.")
            else:
                image = QImage.fromData(raw)
                if (
                    image.isNull()
                    or [image.width(), image.height()] != view["media"]["intrinsic"]["size"]
                ):
                    raise ValueError("Native raster extent differs from the oriented asset.")
            return dict(
                view_id=view["id"],
                sha256=view["media"]["sha256"],
                native_sha256=sha256(raw).hexdigest(),
            )
