"""Single-threaded PDF operations. All slots are private to the verified job."""

from hashlib import sha256
from math import ceil
from sciplot_core.foundation.strict_json import decode_json
from sciplot_core.foundation.file_hashing import file_sha256
from PyQt6.QtCore import QRect, QSize, Qt
from PyQt6.QtGui import QFontMetrics, QColor, QFont, QPainter, QPdfWriter, QPageSize
from PyQt6.QtPdf import QPdfDocument


def _highlight(action, rows):
    if not rows:
        return "Compare the two exports", "Check the source record and layout."
    for preferred in ("observations", "mean  /", "Review of ", "z  /"):
        item = next((r for r in rows if r[1].startswith(preferred)), None)
        if item:
            break
    sample, field, old, new = item or rows[0]
    if action == "reviewed":
        return sample + "    /    " + field, "Measurements unchanged"

    def short(v):
        return format(v, ".7g") if isinstance(v, float) else str(v)

    if field.split()[0] in {"mean", "sd"}:
        field = field.replace("  /  row 1  ", "  /  ")
    return sample + "    /    " + field, f"{short(old)}   →   {short(new)}"


def panel_image(path, width, height, *, exact=False):
    """Rasterise exactly the staged single-page PDF. Both workbook and proof use it."""
    doc = QPdfDocument(None)
    try:
        if doc.load(str(path)) != QPdfDocument.Error.None_ or doc.pageCount() != 1:
            raise ValueError(f"Invalid panel PDF for {path.name}.")
        dim = doc.pagePointSize(0)
        ratio = min(width / dim.width(), height / dim.height())
        image = doc.render(
            0,
            QSize(width, height)
            if exact
            else QSize(int(dim.width() * ratio), int(dim.height() * ratio)),
        )
        if image.isNull():
            raise ValueError(f"Cannot render preview for {path.name}.")
        return image
    finally:
        doc.close()


def proof(output, stage, base, records, comparisons, references):
    pdf = QPdfWriter(str(output))
    pdf.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    pdf.setResolution(144)
    pdf.setTitle("SciPlot | Manuscript proof")
    p = QPainter(pdf)
    if not p.isActive():
        raise ValueError("Could not create visual proof.")
    ink = "#18334C"
    blue = "#20658B"

    def text(x, y, w, value, size=10, color=ink, bold=False):
        font = QFont("Arial")
        font.setPixelSize(size * 2)
        font.setBold(bold)
        p.setFont(font)
        p.setPen(QColor(color))
        p.drawText(
            QRect(x, y, w, 64),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
            QFontMetrics(font).elidedText(str(value), Qt.TextElideMode.ElideRight, w),
        )

    def preview(root, key, x, y, width, height):
        image = panel_image(root[key], width * 2, height * 2)
        w, h = image.width() // 2, image.height() // 2
        p.drawImage(QRect(x + (width - w) // 2, y + (height - h) // 2, w, h), image)

    excluded = sum(sum(report.get("excluded_rows", {}).values()) for report in references)

    def header(title, num):
        if num > 1 and not pdf.newPage():
            raise ValueError("Could not add proof page.")
        p.fillRect(20, 30, 8, 72, QColor(blue))
        text(48, 24, 900, title, 18, ink, True)
        subtitle = f"SCIPLOT     /     REVIEW COPY     /     {len(records)} PANELS"
        if excluded:
            unit = "row" if excluded == 1 else "rows"
            subtitle += f"     /     {excluded:,} reference {unit} not compared"
        text(
            48,
            75,
            912,
            subtitle,
            9,
            blue,
            True,
        )
        text(1000, 35, 90, f"{num:02d}", 14, blue, True)
        text(
            26,
            1510,
            1020,
            "Review only. Use the individual PDFs in figures/ for publication.",
            9,
            blue,
        )

    page = 0
    try:
        changed = [
            code for code, item in records.items() if item["action"] not in ("added", "reused")
        ]
        cover = bool(changed) and len(records) > 6
        first = int(cover) + (len(records) + 5) // 6 + 1
        pages = {code: first + i for i, code in enumerate(changed)}
        added = sum(item["action"] == "added" for item in records.values())
        change_colour = "#006C60"
        if cover:
            page = 1
            header("Revision at a glance", page)
            reviewed = sum(r["action"] == "reviewed" for r in records.values())
            title = f"{len(comparisons) - reviewed} revised    /    {reviewed} review only    /    {len(records) - len(comparisons) - added} reused"
            if added:
                title += f"    /    {added} added"
            text(22, 140, 960, title, 14, ink, True)
            text(
                22,
                192,
                1040,
                f"Comparisons on pages {first}–{first + len(changed) - 1}.    Also changed    /    "
                + ", ".join(changed[4:])
                if len(changed) > 4
                else "Changes since the supplied release. The following pages show all panels and individual comparisons.",
                10,
                blue,
            )
            for i, (code, (_, rows)) in enumerate(list(comparisons.items())[:4]):
                x, y = 20 + (i % 2) * 535, 264 + (i // 2) * 507
                action = records[code]["action"]
                p.fillRect(x, y, 510, 46, QColor("#DFF1EC"))
                text(x + 10, y + 9, 197, code, 11, ink, True)
                text(
                    x + 215,
                    y + 10,
                    290,
                    ("REVIEW ONLY" if action == "reviewed" else action.upper())
                    + f"    /    p. {pages[code]}",
                    9,
                    change_colour,
                    True,
                )
                preview(stage, code, x, y + 60, 510, 318)
                focus, change = _highlight(action, rows)
                text(x + 10, y + 394, 492, focus, 10, ink, True)
                text(x + 10, y + 435, 492, change, 11, change_colour, True)
            p.fillRect(20, 1290, 1046, 155, QColor("#EFF4F8"))
            text(36, 1306, 1020, "SOURCE CHECKS", 10, blue, True)
            covered = sum(len(r["compared"]) for r in references)
            cells = sum(r["checked_values"] for r in references)
            status = (
                f"Reference workbook    /    {covered} of {len(records)} panels    /    {cells:,} non-empty cells"
                if references
                else "No external workbook was supplied for comparison."
            )
            text(36, 1350, 1010, status, 10)
            flagged = [k for k, v in records.items() if v["evidence"].get("warnings")]
            text(
                36,
                1393,
                1010,
                "Inspect layout warnings for " + ", ".join(flagged)
                if flagged
                else "Trace each sample and condition in the Trace sheet of internal/trace.xlsx.",
                10,
            )
        for i, (code, r) in enumerate(records.items()):
            if i % 6 == 0:
                page += 1
                header("Manuscript overview", page)
            x = 20 + (i % 2) * 535
            y = 150 + ((i % 6) // 2) * 451
            revised = code in comparisons
            p.fillRect(x, y, 510, 44, QColor("#DFF1EC" if revised else "#E9F2F7"))
            text(x + 12, y + 9, 206, code, 11, ink, True)
            text(
                x + 226,
                y + 10,
                275,
                r["action"].upper() + (f"    /    p. {pages[code]}" if revised else ""),
                9,
                change_colour if revised else blue,
                True,
            )
            preview(stage, code, x, y + 58, 510, 360)
        for code, page in pages.items():
            r = records[code]
            header("Revision comparison", page)
            text(25, 160, 1030, code + "    /    " + r["action"].upper(), 15, ink, True)
            for root, x, caption in [(base, 22, "PREVIOUS"), (stage, 555, "CURRENT")]:
                text(x, 259, 505, caption, 11, blue, True)
                preview(root, code, x, 330, 500, 490)
            count, rows = comparisons[code]
            title = (
                f"MEASUREMENTS AND DISPLAY    /    {len(rows)} OF {count} FIELD DIFFERENCES"
                if count
                else "NO LISTED FIELD DIFFERENCES    /    CHECK SOURCE METADATA AND LAYOUT"
            )
            text(22, 870, 1020, title, 10, blue, True)
            for i, row in enumerate([["Series", "Field", "Previous", "Current"], *rows]):
                y = 930 + i * 59
                if i % 2 == 0:
                    p.fillRect(20, y, 1048, 56, QColor("#E9F2F7"))
                for x, w, value in zip([36, 270, 565, 825], [220, 282, 245, 235], row, strict=True):
                    text(
                        x,
                        y + 14,
                        w,
                        format(value, ".12g") if isinstance(value, float) else value,
                        10,
                        ink,
                        i == 0,
                    )
            text(
                22,
                1395,
                1020,
                "internal/trace.xlsx   /   " + code + "      ·      data/" + code + ".csv",
                11,
                blue,
            )
    finally:
        p.end()


def pdf_image(data, size, options=None):
    """Decode one page from the exact bytes checked by the caller."""
    from PyQt6.QtCore import QBuffer, QIODevice
    from PyQt6.QtPdf import QPdfDocument, QPdfDocumentRenderOptions

    doc = QPdfDocument(None)
    buffer = QBuffer()
    buffer.setData(data)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    try:
        doc.load(buffer)
        if doc.status() != QPdfDocument.Status.Ready or doc.pageCount() != 1:
            raise ValueError("整页 PDF 无法打开。")
        image = doc.render(0, size, options or QPdfDocumentRenderOptions())
        if image.isNull():
            raise ValueError("Cannot display the PDF.")
        return image
    finally:
        doc.close()


def raster(data, target, height, width=180, *, png=False):
    from PyQt6.QtCore import QSize
    from PyQt6.QtGui import QImage
    from PIL import Image

    size = QSize(round(width * 300 / 25.4), round(height * 300 / 25.4))
    if png and size.width() * size.height() > 64_000_000:
        raise ValueError("Split this large rebuttal plate before rendering at 300 dpi.")
    image = pdf_image(data, size).convertToFormat(QImage.Format.Format_RGBA8888)
    raw = image.constBits().asstring(image.sizeInBytes())
    overlay = Image.frombytes("RGBA", (size.width(), size.height()), raw)
    canvas = Image.new("RGB", overlay.size, "white")
    canvas.paste(overlay, mask=overlay.getchannel("A"))
    if png:
        canvas.save(target, format="PNG", dpi=(300, 300))
    else:
        canvas.save(target, format="TIFF", dpi=(300, 300), compression="tiff_lzw")


def pdf_view(data, viewport):
    """Sample just the visible rectangle in device pixels, even at 400%."""
    from PyQt6.QtCore import QRect, QSize
    from PyQt6.QtPdf import QPdfDocumentRenderOptions

    page_w, page_h, x, y, width, height = viewport
    if not (
        all(type(n) is int for n in viewport)
        and 0 < width <= page_w <= 65536
        and 0 < height <= page_h <= 65536
        and 0 <= x <= page_w - width
        and 0 <= y <= page_h - height
        and width * height <= 16_777_216
    ):
        raise ValueError("Invalid PDF viewport.")
    options = QPdfDocumentRenderOptions()
    options.setScaledSize(QSize(page_w, page_h))
    options.setScaledClipRect(QRect(x, y, width, height))
    image = pdf_image(data, QSize(width, height), options)
    return encode_png(image)


def encode_png(image):
    from PyQt6.QtCore import QBuffer, QIODevice

    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise ValueError("Cannot encode panel preview.")
    return bytes(buffer.data())


def layer(spec, labels, width, height):
    """Let Qt embed the contracted bold face and its Unicode mapping."""
    from PyQt6.QtCore import QBuffer, QIODevice, QMarginsF, QPointF, QSizeF
    from PyQt6.QtGui import QFont, QFontInfo, QPageSize, QPainter, QPdfWriter

    data = QBuffer()
    data.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(data)
    writer.setResolution(720)
    writer.setPageSize(QPageSize(QSizeF(ceil(width), ceil(height)), QPageSize.Unit.Point))
    writer.setPageMargins(QMarginsF())
    font = QFont(spec["family"])
    font.setBold(True)
    font.setPointSizeF(spec["size"])
    info = QFontInfo(font)
    if info.family().casefold() != spec["family"].casefold():
        raise ValueError(f"本机缺少拼版字体 {spec['family']}。")
    painter = QPainter(writer)
    if not painter.isActive():
        raise ValueError("无法生成角标层。")
    painter.setFont(font)
    for text, x, y in labels:
        painter.save()
        painter.translate(x * 10, y * 10)
        painter.drawText(QPointF(0, 0), text)
        painter.restore()
    if not painter.end():
        raise ValueError("无法写入角标层。")
    return bytes(data.data())


def perform(folder, job):
    manifest = (folder / "request.json").read_bytes()
    if sha256(manifest).hexdigest() != job["sha256"]:
        raise ValueError("PDF request changed.")
    spec = decode_json(manifest)
    if spec["op"] != job["op"]:
        raise ValueError("PDF operation changed.")
    paths = [folder / f"{i}.pdf" for i in range(len(spec["inputs"]))]
    if any(
        p.is_symlink() or file_sha256(p) != key
        for p, key in zip(paths, spec["inputs"], strict=True)
    ):
        raise ValueError("PDF input changed.")
    out = folder / "output"
    options = spec["options"]
    info = {}
    match job["op"]:
        case "pdf_png":
            if "viewport" in options:
                png = pdf_view(paths[0].read_bytes(), options["viewport"])
            else:
                png = encode_png(
                    panel_image(
                        paths[0], options["width_px"], options["height_px"], exact=options["exact"]
                    )
                )
            out.write_bytes(png)
        case "pdf_png_300":
            raster(paths[0].read_bytes(), out, png=True, **options)
        case "pdf_tiff":
            raster(paths[0].read_bytes(), out, **options)
        case "plate_labels":
            out.write_bytes(layer(**options))
        case "proof_view":
            from .proof_views import make_view

            info = make_view(list(zip(options.pop("labels"), paths, strict=True)), out, **options)
        case "proof_pdf":
            names = list(options["records"])
            changed = list(options["comparisons"])
            stage = dict(zip(names, paths[: len(names)], strict=True))
            base = dict(zip(changed, paths[len(names) :], strict=True))
            proof(out, stage, base, **options)
        case _:
            raise ValueError("Unknown PDF operation.")
    return dict(request=job["sha256"], sha256=file_sha256(out), info=info)
