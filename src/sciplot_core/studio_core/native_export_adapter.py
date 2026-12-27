"""Native PDF and TIFF use one document and page."""

from contextlib import contextmanager
from math import ceil
from pathlib import Path
import re
from typing import Any


from sciplot_core.plot_backends.native_primitives import NATIVE_MEASUREMENT_DPI

EXPORT_DPI = NATIVE_MEASUREMENT_DPI
TIFF_DPI = 300


@contextmanager
def colorbar_resolution(ir):
    """Sample Veusz's continuous scale at print resolution during QA and export."""
    if not ir.get("scalar_grids") and not any("continuous" in v for v in ir.get("views", [])):
        yield
        return

    from veusz import utils
    from sciplot_core.plot_backends.scalar_grid import (
        COLORBAR_HEIGHT_MM,
        COLORBAR_WIDTH_MM,
    )

    # A native colorbar otherwise embeds 1 x 128 pixels at any printer DPI.
    # Grid cells remain exact vector rectangles. Only the legend is sampled.
    length = ceil(COLORBAR_HEIGHT_MM * EXPORT_DPI / 25.4)
    breadth = ceil(COLORBAR_WIDTH_MM * EXPORT_DPI / 25.4)
    original = utils.makeColorbarImage

    def at_print_size(*args, direction="horizontal", **kwargs):
        image = original(*args, direction=direction, barsize=length, **kwargs)
        # The gradient already has the full sample count. Repeat only the
        # constant, perpendicular dimension so the embedded DPI is isotropic.
        if direction == "vertical":
            return image.scaled(breadth, length)
        return image.scaled(length, breadth)

    # The isolated native worker serializes documents. Restore before reuse.
    try:
        utils.makeColorbarImage = at_print_size
        yield
    finally:
        utils.makeColorbarImage = original


def _stable_page(raw):
    """Serialize the single Qt page in resource traversal order, retaining native streams."""
    from io import BytesIO
    from hashlib import sha256
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject

    source = PdfReader(BytesIO(raw), strict=True)
    (page,) = source.pages
    writer = PdfWriter()
    writer.pdf_header = source.pdf_header
    result = writer.add_page(page)
    # Qt includes nondeterministic object numbers in subset tags. Name each
    # embedded subset from its actual glyph program, including its descendants.
    fonts = result["/Resources"].get("/Font", {})
    for key in sorted(fonts):
        font = fonts[key]
        for descendant in font.get("/DescendantFonts", []):
            child = descendant.get_object()
            descriptor = child["/FontDescriptor"]
            old = descriptor["/FontName"]
            if re.match(r"^/[A-Z]{6}\+", old):
                program = next(
                    (
                        descriptor[k].get_data()
                        for k in ("/FontFile", "/FontFile2", "/FontFile3")
                        if k in descriptor
                    ),
                    str(key).encode(),
                )
                prefix = "".join(chr(65 + b % 26) for b in sha256(program).digest()[:6])
                name = NameObject("/" + prefix + "+" + old.split("+", 1)[1])
                descriptor[NameObject("/FontName")] = name
                for obj in (font, child):
                    obj[NameObject("/BaseFont")] = name
    # Qt's XMP UUID and wall clock describe a run, not the managed drawing.
    writer.add_metadata(
        {"/Producer": source.metadata.producer, "/Creator": source.metadata.creator}
    )
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _physical_page(path, document):
    """Qt rounds MediaBox to whole points. Keep the painter's top-left origin."""
    width, height = document.pageSize(0, dpi=(72, 72), integer=False)
    raw = path.read_bytes()
    boxes = list(re.finditer(rb"(?m)^/MediaBox \[0 0 (\d+)\.0+ (\d+)\.0+\]", raw))
    if len(boxes) != 1:
        raise RuntimeError("Unexpected Qt PDF page geometry.")
    box = boxes[0]
    right, top = int(box[1]), int(box[2])
    if abs(right - width) > 1 or abs(top - height) > 1:
        raise RuntimeError("The PDF page size differs from the audited panel.")
    # Fixed-length replacement leaves all object offsets and streams untouched.
    exact = f"/MediaBox [0 {top - height:.5f} {width:.5f} {top}]".encode("ascii")
    if len(exact) > len(box[0]):
        raise RuntimeError("Unable to retain PDF offsets.")
    path.write_bytes(_stable_page(raw[: box.start()] + exact.ljust(len(box[0])) + raw[box.end() :]))


def paint_native_format(interface: Any, fmt: str, destination: Path) -> None:
    """Paint the ordinary export format from an already loaded native document."""
    if fmt == "pdf":
        from veusz.document.export import AsyncExport

        class PhysicalPDF(AsyncExport):
            def getDPI(self, ext):
                # Qt on macOS advertises only 72 dpi even though the PDF
                # printer accepts the chosen DPI. PaintHelper must use the writer's DPI.
                return self.pdfdpi, self.pdfdpi

        export = PhysicalPDF(interface.document, pdfdpi=EXPORT_DPI)
        export.add(str(destination), [0])
        export.finish()
        _physical_page(destination, interface.document)
    elif fmt == "tiff_300":
        interface.Export(str(destination), page=[0], dpi=TIFF_DPI)
    else:
        raise ValueError("Only PDF and 300 dpi TIFF are supported.")
    if not destination.is_file() or destination.stat().st_size <= 0:
        raise RuntimeError(f"Veusz did not create a non-empty {fmt} export.")
