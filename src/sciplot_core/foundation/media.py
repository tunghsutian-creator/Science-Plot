"""Byte-level contract for self-contained, static scientific media."""

from base64 import b64decode, b64encode
from hashlib import sha256
from io import BytesIO
from math import isfinite
import re
from xml.etree import ElementTree as ET

from PIL import Image, ImageOps

MAX_FILE = 64 * 1024**2
MAX_PIXELS = 48_000_000
SVG_NS = "{http://www.w3.org/2000/svg}"
GEOMETRY = {
    "svg": {"width", "height", "viewBox", "version"},
    "g": set(),
    "rect": {"x", "y", "width", "height", "rx", "ry"},
    "path": {"d", "fill-rule"},
    "circle": {"cx", "cy", "r"},
    "ellipse": {"cx", "cy", "rx", "ry"},
    "polygon": {"points"},
    "polyline": {"points"},
    "line": {"x1", "y1", "x2", "y2"},
}


def static_svg(raw):
    """Allow inert geometry only. No CSS, fonts, use, image, handlers, href, or DTD."""
    if len(raw) > 8 * 1024**2:
        raise ValueError("Static SVG exceeds 8 MiB.")
    try:
        text = raw.decode("utf-8-sig").strip()
        text = re.sub(r"^<\?xml\s+[^?]*\?>", "", text, count=1)
        if any(s in text for s in ("<!", "<?", "\x00", "\\")):
            raise ValueError("Unsafe static SVG declaration.")
        root = ET.fromstring(text)
    except (ET.ParseError, UnicodeError) as exc:
        raise ValueError("Invalid UTF-8 SVG.") from exc
    if root.tag != SVG_NS + "svg" or "viewBox" not in root.attrib:
        raise ValueError("Static SVG needs an SVG namespace and explicit viewBox.")
    dims = [float(n) for n in re.split(r"[,\s]+", root.get("viewBox").strip())]
    if (
        len(dims) != 4
        or not all(isfinite(n) for n in dims)
        or min(dims[2:]) <= 0
        or max(dims[2:]) > 1e7
    ):
        raise ValueError("Invalid SVG viewBox.")
    stack = [(root, 0)]
    count = 0
    while stack:
        item, depth = stack.pop()
        if depth > 32 or count > 50000:
            raise ValueError("Static SVG exceeds the nesting or shape limit.")
        tag = item.tag.removeprefix(SVG_NS)
        if (
            not item.tag.startswith(SVG_NS)
            or tag not in GEOMETRY
            or (depth and tag == "svg")
            or (item.text or "").strip()
            or (item.tail or "").strip()
        ):
            raise ValueError("Only self-contained static SVG geometry is supported.")
        for attr, value in item.attrib.items():
            if attr not in GEOMETRY[tag] | {
                "fill",
                "stroke",
                "stroke-width",
                "fill-opacity",
                "stroke-opacity",
                "opacity",
                "stroke-linejoin",
                "stroke-linecap",
                "transform",
            } or re.search(r"url|[\\:;@#].*[/()]|[\x00-\x1f]", value, re.I):
                raise ValueError(f"Unsafe or unsupported SVG attribute: {attr}.")
            if attr in ("fill", "stroke") and not re.fullmatch(
                r"none|#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?|[a-zA-Z]+", value
            ):
                raise ValueError("Unsupported SVG paint dependency.")
        if tag not in ("svg", "g"):
            count += 1
        stack.extend((child, depth + 1) for child in item)
    if not count:
        raise ValueError("Empty SVG.")
    for i, k in enumerate(("width", "height")):
        if k in root.attrib and float(root.get(k).removesuffix("px")) != dims[i + 2]:
            raise ValueError("SVG viewport must match the viewBox in source units.")
    return dict(format="SVG", size=dims[2:], view_box=dims, orientation=1)


def header(path):
    """Apply the still-image contract without decoding raster pixels."""
    with path.open("rb") as stream:
        return _inspect(stream, path.stat().st_size, decode=False)


def inspect(raw):
    return _inspect(BytesIO(raw), len(raw), decode=True)


def _inspect(stream, size, *, decode):
    if not 0 < size <= MAX_FILE:
        raise ValueError("Use a nonempty media file of at most 64 MiB.")
    first = stream.read(512).lstrip(b"\xef\xbb\xbf \t\r\n")
    stream.seek(0)
    if not first or first.startswith(b"<"):
        return static_svg(stream.read(8 * 1024**2 + 1))
    try:
        with Image.open(stream, formats=["PNG", "JPEG", "TIFF"]) as image:
            width, height = image.size
            if width * height > MAX_PIXELS or min(width, height) < 1:
                raise ValueError("Decoded raster exceeds 48 million pixels.")
            frames = getattr(image, "n_frames", 1)
            if image.format == "MPO":
                # The auxiliary JPEG (e.g. a gain map) is not a second panel.
                image.seek(0)
            elif frames != 1:
                error = ValueError(
                    f"Use a single-page still raster. {image.format} has {frames} frames."
                )
                error.actual = dict(format=image.format, frames=frames, size=[width, height])
                error.reason_code = "multiple_frames"
                raise error
            if image.mode not in {"1", "L", "LA", "P", "RGB", "RGBA"}:
                raise ValueError(
                    "Prepare an 8-bit grayscale or RGB display rendering before import."
                )
            if not decode:
                # PNG.getexif() may force a full decode. Orientation is verified at freeze.
                return dict(format=image.format, frames=frames, size=[width, height])
            orientation = image.getexif().get(274, 1)
            if orientation not in range(1, 9):
                raise ValueError("Invalid EXIF orientation.")
            fmt = "JPEG" if image.format == "MPO" else image.format
            image.load()
            if orientation in (5, 6, 7, 8):
                width, height = height, width
            return dict(format=fmt, size=[width, height], orientation=orientation)
    except (Image.DecompressionBombError, OSError, EOFError, SyntaxError) as err:
        raise ValueError("Expected PNG, JPEG, single-page TIFF or restricted static SVG.") from err


def checked(encoded, metadata):
    raw = b64decode(encoded, validate=True)
    if sha256(raw).hexdigest() != metadata["sha256"] or inspect(raw) != metadata["intrinsic"]:
        raise ValueError("Embedded media content or orientation differs from the signed metadata.")
    return raw


def native_payload(encoded, metadata):
    raw = checked(encoded, metadata)
    if metadata["intrinsic"]["format"] == "SVG":
        return "svgfile", "embeddedSVGData", encoded
    # Qt's TIFF support differs across installations. Preserve the raw file and
    # supply a lossless, orientation-normalised native display derivative.
    with Image.open(BytesIO(raw)) as image, BytesIO() as out:
        image.seek(0)
        normalized = ImageOps.exif_transpose(image).convert("RGBA")
        if list(normalized.size) != metadata["intrinsic"]["size"]:
            raise ValueError("Raster orientation differs from the intrinsic extent.")
        normalized.save(out, format="PNG")
        return "imagefile", "embeddedImageData", b64encode(out.getvalue()).decode("ascii")
