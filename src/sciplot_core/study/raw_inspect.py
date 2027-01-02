"""Map source records to physical lines without binding, transforming or evaluating data."""

import codecs
import csv
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
import re
from time import monotonic

from sciplot_core.current import project, tables
from sciplot_core.current.display_gaps import classify
from sciplot_core.rendering_contract.quantities import header
from .diagnostics import safe_text

TEXT = {".txt", ".tsv", ".csv"}
NUMBER = re.compile(r"[+\-−]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+\-]?\d+)?")
STATUS = {"status", "state", "flag", "wma", "状态", "标记", "状态标记"}
UNITS = re.compile(
    r"\[.*\]|\(.*\)|[-%°–]|°[CF]|a\.u\."
    r"|(?:[munpkMGμµ]?(?:Pa|Hz|s|N|V|A|m|g|W|J|K|L)|rad|sec|min|rpm|h|d|bar|1)"
    r"(?:[·./^⁻²³].+|[²³])?"
)
IDENTIFIERS = {"sample", "specimen", "id", "样品", "试样"}


def snapshot(study, source, budget=None):
    """Walk beneath the selected study using descriptors, never through symlinks."""
    path = Path(source)
    if (
        path.is_absolute()
        or not path.parts
        or any(p.startswith(".") for p in path.parts)
        or path.suffix.lower() not in TEXT | {".xls", ".xlsx"}
    ):
        raise ValueError("Choose a relative CSV, TSV, TXT, XLS or XLSX file inside the study.")

    if not study.explicit and path.parts[0] not in ("raw", "prepared"):
        raise ValueError("Set paper to the absolute study directory for a direct source.")
    return tables.read_scoped(study.root, study.root / path, budget=budget)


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


def excerpt(item, text):
    if len(text) > 96:
        item["truncated"] = True
        return text[:96]
    return text


def example(page, **fact):
    if len(page.setdefault("examples", [])) < 5:
        page["examples"].append(fact)
    else:
        page["examples_truncated"] = True


def structure(rows, *, spreadsheet=False, summary=False, deadline=None, page=None):
    page = {} if page is None else page
    preview = []
    count = labeled = total = 0
    blocks = []
    pending = []
    active = None
    end = 0
    for start, end, cells in rows:
        if deadline and monotonic() > deadline:
            raise ValueError("Inspection time limit reached. Inspect this source separately.")
        if not blocks and len(preview) < 2:
            preview.append((start, " ".join(cells[:8]), len(cells) > 8))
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
        if spreadsheet and active and width + 1 == active["column_count"]:
            values.append("")
            width += 1
        if not active or width != active["column_count"]:
            heading, unit, columns = headings(pending, width)
            active = dict(
                **span("header", heading),
                **span("unit", unit),
                **span("data_start", start),
                row_count=0,
                column_count=len(columns) or width,
                has_status=status_tail(columns),
            )
            if len(columns) > 8:
                active["truncated"] = True
            units = pending[-1][1][:8] if unit else [header(v.strip())[1] for v in columns[:8]]
            if any(units):
                active["units"] = [excerpt(active, v or "") for v in units]
            active["columns"] = [excerpt(active, v) for v in columns[:8]]
            numeric, initial = set(), {}
            count += 1
            if not summary or count <= 3:
                blocks.append(active)
        pending.clear()
        active["row_count"] += 1
        active.update(span("data_end", end))
        active["has_status"] |= status_tail(values)
        if active["column_count"] > 1:
            total += 1
            labeled += bool(columns)
        # Keep literal cells and locations. Mixed text and numbers alone do not imply bad data.
        for j, value in enumerate(values):
            line, literal = start, cells[j] if j < len(cells) else ""
            if NUMBER.fullmatch(value):
                numeric.add(j)
                if j not in initial:
                    continue
                line, literal = initial.pop(j)
            elif (
                value
                and j not in numeric
                and not (j < len(units) and units[j])
                and classify(value, "instrument") != "warning"
            ):
                initial.setdefault(j, (start, literal))
                continue
            elif not value and j < len(columns) and columns[j].strip().casefold() in STATUS:
                continue
            example(page, line_1based=line, column_1based=j + 1, value=excerpt(page, literal))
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
    for line, text, clipped in preview:
        if line < first:
            preamble.setdefault("preview", []).append(
                dict(line_1based=line, text=excerpt(preamble, text))
            )
            if clipped:
                preamble["truncated"] = True
    if first - 1 > len(preview):
        preamble["truncated"] = True
    if summary:
        for block in blocks:
            for key in list(block):
                if key.endswith("_0based") or block[key] is None or key == "data_end_line_1based":
                    del block[key]
        preamble = {k: v for k, v in preamble.items() if k in ("preview", "truncated")}
    if preamble:
        page["preamble"] = preamble
    if count > len(blocks):
        page.update(block_count=count, blocks_truncated=True)
    return dict(page, line_count=end, blocks=blocks), (labeled, total)


def text_map(raw, suffix, **options):
    text, encoding = decode(raw)

    # Score actual multicolumn runs rather than the separator count in the instrument note.
    def candidate(delimiter):
        layout, score = structure(records(text, delimiter), **options)
        return (*score, text.count(delimiter)), dict(
            encoding=encoding, delimiter=delimiter, **layout
        )

    choices = (",", "\t", ";") if suffix == ".csv" else ("\t", ",", ";")
    return max(
        (candidate(d) for d in choices if d in text), key=lambda pair: pair[0], default=(None, None)
    )[1] or dict(
        encoding=encoding, delimiter=None, **structure(records(text, choices[0]), **options)[0]
    )


def sheet_map(page, rows, **options):
    def numbered():
        for i, row in enumerate(rows, 1):
            cells = ["" if value is None else str(value) for value in row]
            while cells and not cells[-1]:
                cells.pop()
            yield i, i, cells

    return structure(numbered(), spreadsheet=True, page=page, **options)[0]


def workbook(raw, suffix, sheet=None, *, summary=False, deadline=None):
    if summary and deadline is None:
        deadline = monotonic() + 10

    if suffix == ".xls":
        import xlrd

        book = xlrd.open_workbook(file_contents=raw, on_demand=True, logfile=StringIO())
        names = book.sheet_names()
    else:
        from openpyxl import load_workbook

        book = load_workbook(BytesIO(raw), read_only=True, keep_links=False)
        names = [ws.title for ws in book.worksheets]
    pages = []
    try:
        for name in names:
            if sheet is not None and sheet != name:
                continue
            if summary and len(pages) == 6:
                break
            page = dict(sheet=name)
            try:
                if suffix == ".xls":
                    ws = book.sheet_by_name(name)
                    rows = (ws.row_values(i) for i in range(ws.nrows))
                else:
                    ws = book[name]
                    ws.reset_dimensions()

                    def missing(cell, page=page):
                        example(page, cell=cell.coordinate, issue="formula_cache_unavailable")

                    rows = tables.xlsx_rows(ws, raw, missing=missing)
                data = sheet_map(page, rows, summary=summary, deadline=deadline)
                if not data["line_count"]:
                    data["error"] = "Empty worksheet."
                pages.append(data)
            except Exception as exc:
                if sheet is not None:
                    raise
                pages.append(dict(sheet=name, error=safe_text(str(exc))))
    finally:
        if suffix == ".xls":
            book.release_resources()
        else:
            book.close()
    if not pages:
        raise ValueError("Select an existing worksheet.")
    if not summary and len(pages) == 1:
        return pages[0]
    result = dict(sheets=pages)
    if summary and len(pages) < len(names):
        result.update(sheets_truncated=True, sheet_count=len(names), next_sheet=names[len(pages)])
    return result


def inspect(study, source, sheet=None):
    study.check_inspection()
    suffix = Path(source).suffix.lower()
    raw = snapshot(study, source)
    out = dict(source=source, sha256=sha256(raw).hexdigest())
    if suffix in TEXT:
        if sheet is not None:
            raise ValueError("Sheet selection requires a workbook.")
        return dict(out, **text_map(raw, suffix))
    return dict(out, **workbook(raw, suffix, sheet))


def summaries(study, sources, *, prepared):
    """Independent observations from explicitly named files, without binding a column."""
    study.check_inspection()
    budget = dict(remaining=project.MAX_BYTES)
    deadline = monotonic() + 10
    items = []
    for source in sources:
        item = dict(source=source)
        items.append(item)
        try:
            if monotonic() > deadline:
                raise ValueError("Inspection time limit reached. Inspect this source separately.")
            path = Path(source)
            if source != path.as_posix():
                raise ValueError("Use a normalized relative file path.")
            suffix = path.suffix.lower()
            if prepared:
                src = study.source(source)
                raw = tables.read_scoped(study.root, src.path, expected=src.stamp, budget=budget)
            else:
                raw = snapshot(study, source, budget)
            item["sha256"] = sha256(raw).hexdigest()
            if suffix in {".xls", ".xlsx"}:
                item.update(workbook(raw, suffix, summary=True, deadline=deadline))
            elif prepared:
                _, rows = tables.read_rows(path, None, raw)
                numbered = ((i, i, row) for i, row in enumerate(rows, 1))
                item.update(structure(numbered, summary=True, deadline=deadline)[0])
            else:
                item.update(text_map(raw, suffix, summary=True, deadline=deadline))
            if not item.get("sheets") and not item.get("line_count"):
                item["error"] = "Empty file."
        except Exception as exc:
            item["error"] = safe_text(str(exc))
    return dict(sources=items, binding_ready=False)
