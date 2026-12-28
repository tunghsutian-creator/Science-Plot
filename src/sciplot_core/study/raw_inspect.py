"""Map source records to physical lines without binding, transforming or evaluating data."""

import codecs
import csv
from hashlib import sha256
from io import BytesIO, StringIO
import os
from pathlib import Path
import re
import stat

TEXT = {".txt", ".tsv", ".csv"}
NUMBER = re.compile(r"[+\-−]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+\-]?\d+)?")
STATUS = {"status", "state", "flag", "wma", "状态", "标记", "状态标记"}
UNITS = re.compile(
    r"\[.*\]|\(.*\)|[-%°–]|°[CF]|a\.u\."
    r"|(?:[munpkMGμµ]?(?:Pa|Hz|s|N|V|A|m|g|W|J|K|L)|rad|sec|min|rpm|h|d|bar|1)"
    r"(?:[·./^⁻²³].+|[²³])?"
)
IDENTIFIERS = {"sample", "specimen", "id", "样品", "试样"}


def snapshot(study, source):
    """Walk beneath the selected study using descriptors, never through symlinks."""
    path = Path(source)
    if (
        path.is_absolute()
        or not path.parts
        or any(p.startswith(".") for p in path.parts)
        or path.suffix.lower() not in TEXT | {".xls", ".xlsx"}
    ):
        raise ValueError("Choose a relative CSV, TSV, TXT, XLS or XLSX file inside the study.")
    with study.locked(readonly=True):
        parent = os.open(study.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for name in path.parts[:-1]:
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                os.close(parent)
                parent = child
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        finally:
            os.close(parent)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode):
            raise ValueError("Expected a regular measurement file.")
        raw = stream.read()
        after = os.fstat(fd)
        if before.st_size != len(raw) or before.st_mtime_ns != after.st_mtime_ns:
            raise ValueError("Source changed during inspection.")
    return raw


def decode(raw):
    for bom, encoding in (
        (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF16_BE, "utf-16-be"),
        (codecs.BOM_UTF8, "utf-8-sig"),
    ):
        if raw.startswith(bom):
            # A malformed BOM-bearing file must never silently fall back to Latin-1.
            text = raw[len(bom) :].decode(encoding, errors="strict")
            break
    else:
        for encoding in ("utf-8", "gb18030", "latin-1"):
            try:
                text = raw.decode(encoding, errors="strict")
                break
            except UnicodeDecodeError:
                continue
    if re.search(r"[\x00-\x08\x0b\x0e-\x1f\x7f]", text) or raw.startswith(
        (b"%PDF-", b"PK\x03\x04", b"\xd0\xcf\x11\xe0")
    ):
        raise ValueError("Binary input is not an instrument text export.")
    return text, encoding


def records(text, delimiter):
    reader = csv.reader(StringIO(text, newline=""), delimiter=delimiter)
    start = 1
    for cells in reader:
        yield start, reader.line_num, cells
        start = reader.line_num + 1


def span(name, line):
    return {
        name + "_line_1based": line,
        name + "_line_0based": line - 1 if line is not None else None,
    }


def status_tail(cells):
    return bool(cells and cells[-1].strip().casefold() in STATUS)


def matches(cells, width):
    # Some spreadsheets omit an empty final status cell from the row entirely.
    return len(cells) == width or len(cells) == width + 1 and status_tail(cells)


def unit_row(cells):
    units = [s.strip() for s in cells if s.strip()]
    return all(UNITS.fullmatch(s) for s in units) and any(s != "1" for s in units)


def headings(pending, width):
    if not pending:
        return None, None, []
    line, cells = pending[-1]
    if len(pending) == 2:
        earlier, labels = pending[0]
        if matches(labels, width) and len(cells) <= len(labels) and unit_row(cells):
            return earlier, line, labels
    return (line, None, cells) if matches(cells, width) else (None, None, [])


def data_row(values, pending, active):
    # Classify spelling only. Never coerce readings, reorder them or strip flags.
    numeric = sum(bool(NUMBER.fullmatch(v)) for v in values)
    if pending and numeric and "1" in values and unit_row(values):
        return False
    if numeric != 1:
        return numeric >= 2
    if NUMBER.fullmatch(values[0]) or active and len(values) == active["column_count"]:
        return True
    return bool(pending and pending[-1][1][0].strip().casefold() in IDENTIFIERS)


def structure(rows, *, spreadsheet=False):
    blocks = []
    pending = []
    active = None
    end = 0
    for start, end, cells in rows:
        values = [s.strip() for s in cells]
        width = len(values)
        if not any(values):
            pending.clear()
            active = None
            continue
        if not data_row(values, pending, active):
            active = None
            pending = [*pending[-1:], (start, cells)]
            continue
        if spreadsheet and active and active["has_status"] and width + 1 == active["column_count"]:
            width += 1
        if not active or width != active["column_count"]:
            heading, unit, columns = headings(pending, width)
            active = dict(
                **span("header", heading),
                **span("unit", unit),
                **span("data_start", start),
                row_count=0,
                column_count=len(columns) or width,
                columns=columns[:8],
                has_status=status_tail(columns),
            )
            blocks.append(active)
        pending.clear()
        active["row_count"] += 1
        active.update(span("data_end", end))
        active["has_status"] |= status_tail(values)
    first = (
        (blocks[0]["header_line_1based"] or blocks[0]["data_start_line_1based"])
        if blocks
        else end + 1
    )
    preamble = dict(
        **span("start", 1 if first > 1 else None),
        **span("end", first - 1 if first > 1 else None),
        row_count=first - 1,
    )
    return dict(line_count=end, preamble=preamble, blocks=blocks)


def text_map(raw, suffix):
    text, encoding = decode(raw)

    # Score actual multicolumn runs rather than the separator count in the instrument note.
    def candidate(delimiter):
        layout = structure(records(text, delimiter))
        blocks = [b for b in layout["blocks"] if b["column_count"] > 1]
        score = (
            sum(b["row_count"] for b in blocks if b["columns"]),
            sum(b["row_count"] for b in blocks),
            text.count(delimiter),
        )
        return score, dict(encoding=encoding, delimiter=delimiter, **layout)

    choices = (",", "\t", ";") if suffix == ".csv" else ("\t", ",", ";")
    return max(
        (candidate(d) for d in choices if d in text), key=lambda pair: pair[0], default=(None, None)
    )[1] or dict(encoding=encoding, delimiter=None, **structure(records(text, choices[0])))


def sheet_map(name, rows):
    def numbered():
        for i, row in enumerate(rows, 1):
            cells = ["" if value is None else str(value) for value in row]
            while cells and not cells[-1]:
                cells.pop()
            yield i, i, cells

    return dict(sheet=name, **structure(numbered(), spreadsheet=True))


def workbook(raw, suffix, sheet):
    if suffix == ".xls":
        import xlrd

        with xlrd.open_workbook(file_contents=raw, on_demand=True, logfile=StringIO()) as book:
            for name in book.sheet_names():
                if sheet is None or name == sheet:
                    page = book.sheet_by_name(name)
                    yield sheet_map(name, (page.row_values(i) for i in range(page.nrows)))
    else:
        from openpyxl import load_workbook

        book = load_workbook(BytesIO(raw), read_only=True, keep_links=False, data_only=False)
        try:
            for ws in book.worksheets:
                if sheet is None or ws.title == sheet:
                    # Drop dimensions inferred solely from formatting. Never run formulas.
                    ws.reset_dimensions()
                    yield sheet_map(ws.title, ws.iter_rows(values_only=True))
        finally:
            book.close()


def inspect(study, source, sheet=None):
    suffix = Path(source).suffix.lower()
    raw = snapshot(study, source)
    out = dict(source=source, sha256=sha256(raw).hexdigest())
    if suffix in TEXT:
        if sheet is not None:
            raise ValueError("Sheet selection requires a workbook.")
        return dict(out, **text_map(raw, suffix))
    pages = list(workbook(raw, suffix, sheet))
    if not pages:
        raise ValueError("Select an existing worksheet.")
    return dict(out, **pages[0]) if len(pages) == 1 else dict(out, sheets=pages)
