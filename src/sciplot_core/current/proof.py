"""Read-only visual proof sheets rendered from the exported PDFs."""

from PyQt6.QtCore import QRect, QSize, Qt
from PyQt6.QtGui import QFontMetrics, QColor, QFont, QPainter, QPdfWriter, QPageSize
from PyQt6.QtPdf import QPdfDocument
from PyQt6.QtWidgets import QApplication


def differences(base, stage, code, writer=None, *, routes=None):
    from functools import partial
    from .observations import changed_cells, statistic_changes, grid_row
    from .delivery_index import _text
    from sciplot_core.foundation.strict_json import decode_json

    a, b = (
        decode_json((p / "data" / (code + ".json")).read_bytes()) for p in (base, stage)
    )
    count = 0
    rows = []

    def note(
        sample, field, old, new, index=None, unit=None, *, source=None, display=None
    ):
        nonlocal count
        count += 1
        if writer is not None:
            source = source or {}
            link = source.get("link", {})
            sid = source.get("sample_id")
            if "row_samples" in link:
                sid = sample if sample in link["row_samples"] else None
            writer.writerow(
                [
                    _text(x) if isinstance(x, str) else x
                    for x in [
                        code,
                        sample,
                        field,
                        index,
                        unit,
                        old,
                        new,
                        sid,
                        link.get("condition"),
                        link.get("table"),
                    ]
                ]
            )
        if len(rows) < 6:
            if display:
                old, new = display
            title = field if index is None else f"{field}  /  row {index}  {unit or ''}"
            rows.append(
                [
                    sample,
                    title,
                    "—" if old is None else old,
                    "—" if new is None else new,
                ]
            )

    def rule(scale):
        bounds = scale["domain_rule"]
        if "padding" in bounds:
            return "padding " + str(bounds["padding"])
        return [
            bounds[k].get("value", bounds[k]["mode"]) for k in ("minimum", "maximum")
        ]

    def endpoints(scale):
        return " to ".join(format(v, ".5g") for v in scale["domain"])

    for old, new in zip(a["axes"], b["axes"], strict=True):
        left, right = old["scale"], new["scale"]
        if left["domain_rule"] != right["domain_rule"]:
            note(old["id"], "bounds policy", rule(left), rule(right))
        if left["domain"] != right["domain"]:
            note(
                old["id"],
                "auto range"
                if left["domain_rule"] == right["domain_rule"]
                else "range",
                endpoints(left),
                endpoints(right),
            )
        for prop in ["label", "ticks", "tick_labels"]:
            if (
                prop == "ticks"
                and left["domain"] != right["domain"]
                and old["ticks_mode"] == new["ticks_mode"] == "automatic"
            ):
                continue
            if old.get(prop) != new.get(prop):
                note(old["id"], prop, old.get(prop), new.get(prop))

    for i, src in enumerate(b["sources"]):
        change = partial(note, source=src)
        before, after = a["series"][i], b["series"][i]
        if before["n"] != after["n"]:
            change(after["label"], "observations", before["n"], after["n"])
        key = src["dataset_id"]
        sample = b["series"][i]["label"]
        left = a["datasets"][key]["columns"]
        right = b["datasets"][key]["columns"]
        prior = a["sources"][i]
        matrix = src.get("link", {}).get("row_samples")
        if matrix:
            for slot, label in enumerate(matrix, 1):
                for field, row, old, new, unit in changed_cells(
                    grid_row(left, slot), grid_row(right, slot)
                ):
                    change(label, field, old, new, row, unit)
        else:
            for field, row, old, new, unit in changed_cells(left, right):
                label = (
                    src["categories"][row - 1]
                    if "categories" in src and not {"link", "boxes"} & src.keys()
                    else sample
                )
                change(label, field, old, new, row, unit)
        for category in src.get("categories", [None]):
            label = sample if "link" in src else category or sample
            for field, row, old, new, unit in statistic_changes(
                prior, src, category, right["y"]["unit"]
            ):
                change(label, field, old, new, row, unit)
            old_hash = prior.get("statistics", {}).get(category, {}).get("checked_hash")
            new_hash = src.get("statistics", {}).get(category, {}).get("checked_hash")
            if old_hash != new_hash:
                review = (
                    src.get("statistics", {}).get(category, {}).get("review_with", {})
                )
                upstream = src.get("link", {}).get("review_panel", "trace")
                target, page = (routes or {}).get(
                    review.get("plot_id"), (upstream, None)
                )
                change(
                    label,
                    f"Review of {target}",
                    old_hash,
                    new_hash,
                    display=(
                        "Prior trace" if old_hash else "Not reviewed",
                        f"Rechecked  /  p. {page}" if page else "Rechecked",
                    ),
                )
        if before["label"] != sample:
            change(sample, "legend", before["label"], sample)
        for oldmark, newmark in zip(before["marks"], after["marks"], strict=True):
            for prop in sorted(oldmark["style"].keys() | newmark["style"].keys()):
                old = oldmark["style"].get(prop, "auto")
                new = newmark["style"].get(prop, "auto")
                if old != new:
                    change(sample, prop, old, new)
    return count, rows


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


def panel_image(root, code, width, height, *, exact=False):
    """Rasterise exactly the staged single-page PDF. Both workbook and proof use it."""
    doc = QPdfDocument(None)
    try:
        if (
            doc.load(str(root / "figures" / (code + ".pdf")))
            != QPdfDocument.Error.None_
            or doc.pageCount() != 1
        ):
            raise ValueError(f"Invalid panel PDF for {code}.")
        dim = doc.pagePointSize(0)
        ratio = min(width / dim.width(), height / dim.height())
        image = doc.render(
            0,
            QSize(width, height)
            if exact
            else QSize(int(dim.width() * ratio), int(dim.height() * ratio)),
        )
        if image.isNull():
            raise ValueError(f"Cannot render preview for {code}.")
        return image
    finally:
        doc.close()


def proof(stage, records, base, writer=None, *, references=()):
    _app = QApplication.instance() or QApplication([])
    pdf = QPdfWriter(str(stage / "proof.pdf"))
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
        image = panel_image(root, key, width * 2, height * 2)
        w, h = image.width() // 2, image.height() // 2
        p.drawImage(QRect(x + (width - w) // 2, y + (height - h) // 2, w, h), image)

    excluded = sum(
        sum(report.get("excluded_rows", {}).values()) for report in references
    )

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
            code
            for code, item in records.items()
            if item["action"] not in ("added", "reused")
        ]
        cover = bool(changed) and len(records) > 6
        first = int(cover) + (len(records) + 5) // 6 + 1
        pages = {code: first + i for i, code in enumerate(changed)}
        routes = {
            records[code]["token"]["plot_id"]: (code, pages[code]) for code in changed
        }
        comparisons = {
            code: differences(base, stage, code, writer, routes=routes)
            for code in changed
        }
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
            for i, row in enumerate(
                [["Series", "Field", "Previous", "Current"], *rows]
            ):
                y = 930 + i * 59
                if i % 2 == 0:
                    p.fillRect(20, y, 1048, 56, QColor("#E9F2F7"))
                for x, w, value in zip(
                    [36, 270, 565, 825], [220, 282, 245, 235], row, strict=True
                ):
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
                "internal/trace.xlsx   /   "
                + code
                + "      ·      data/"
                + code
                + ".csv",
                11,
                blue,
            )
    finally:
        p.end()
