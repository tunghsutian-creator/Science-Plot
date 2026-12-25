"""Excel serialization and independent readback of the public observation tables."""

from dataclasses import dataclass
from io import BytesIO
from itertools import zip_longest
from math import ceil
from pathlib import Path
import re
from unicodedata import east_asian_width, normalize
from urllib.parse import unquote
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter

SCHEMA = "public-observations-wide-v2"


_PRIVATE = re.compile(
    r"file\s*:|(?:[a-z]:|~)/|//[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"
    r"|/(?:users|volumes|home|private|tmp|var|mnt|root|opt|etc|library|applications|system)/"
    r"|(?:^|[\s(])\.\.?/[A-Za-z0-9_.-]+"
    r"|(?:^|/)(?:internal/|trace\.xlsx|paper\.sciplot|study\.json|figure\.data\.json)",
    re.I,
)
UNFINISHED = re.compile(
    r"(?<![a-z0-9])(?:todo|tbd|fixme|placeholder)(?![a-z0-9])|待补|待定|待确认|待核|未完成|占位|仅基准",
    re.I,
)


def _label(value):
    if isinstance(value, str):
        text = normalize("NFKC", unquote(value)).replace("\\", "/")
        if _PRIVATE.search(text) or UNFINISHED.search(text):
            raise ValueError("图表文字含本地路径、内审标记或待补内容，请先核对。")


@dataclass
class Block:
    """A view contains named groups of (column heading, observed values) pairs."""

    title: str
    groups: list[tuple[str, list[tuple[str, list]]]]


_RESERVED = {
    "binding",
    "specimen",
    "quantity",
    "x unit",
    "y unit",
    "z unit",
    "sample_id",
    "specimen_id",
    "binding_id",
    "sha256",
    "sha-256",
    "source row",
    "source_row",
    "source_sha256",
    "row number",
    "row_number",
}


class Sheet:
    def __init__(self, blocks, title=None):
        # The sheet owns every header row. No view can pad or freeze data independently.
        multi = len(blocks) > 1
        depth = 2 + multi if blocks else 1
        self.headers = [[] for _ in range(depth + (title is not None))]
        self.columns = []
        self.merges = []
        self.widths = []
        if not blocks:
            self.columns.append(())
            self.widths.append(36)
            self._heading(-1, "No numerical observations")
        for i, block in enumerate(blocks):
            if i:
                for row in self.headers[-depth:]:
                    row.append(None)
                self.columns.append(())
                self.widths.append(3)
            start = len(self.columns)
            for name, fields in block.groups:
                for label, values in fields:
                    if (
                        not any(v is not None and v != "" for v in values)
                        or len(values) + len(self.headers) > 1048576
                    ):
                        raise ValueError("Missing observations or too many rows for Excel.")
                    longest = max((len(v) for v in values if isinstance(v, str)), default=0)
                    self.widths.append(max(18, min(65, longest + 3)))
                    self.columns.append(values)
                    self._heading(-1, label)
                self._heading(-2, name, len(fields))
            if multi:
                self._heading(-3, block.title, len(self.columns) - start)
        if title is not None:
            self._heading(0, title, len(self.columns))

    def _heading(self, row, label, span=1):
        _label(label)
        if not label.strip() or label.strip().casefold() in _RESERVED:
            raise ValueError("Provide a public legend and physical measurement headings.")
        first = len(self.headers[row]) + 1
        last = first + span - 1
        if span < 1 or last > 16384:
            raise ValueError("Missing measurements or too many columns for Excel.")
        self.headers[row].extend([label] + [None] * (span - 1))
        if span > 1:
            line = (row % len(self.headers)) + 1
            self.merges.append(f"{get_column_letter(first)}{line}:{get_column_letter(last)}{line}")
        width = ceil(sum(2 if east_asian_width(c) in "FW" else 1 for c in label) / span) + 4
        for j in range(first - 1, last):
            self.widths[j] = max(self.widths[j], min(65, width))

    @property
    def freeze(self):
        return f"A{1 + len(self.headers)}"

    def rows(self):
        yield from self.headers
        yield from map(list, zip_longest(*self.columns))

    def signature(self):
        return [self.headers, self.merges, self.columns]


def save(book, path):
    """Remove both ZIP and XML wall-clock timestamps, including openpyxl's save time."""
    output = BytesIO()
    book.properties.creator = "SciPlot"
    book.save(output)
    with ZipFile(output) as original, ZipFile(path, "w", compression=ZIP_DEFLATED) as target:
        for name in original.namelist():
            data = original.read(name)
            if name == "docProps/core.xml":
                data = re.sub(
                    rb"(<dcterms:(?:created|modified)\b[^>]*>)[^<]*",
                    rb"\g<1>2000-01-01T00:00:00Z",
                    data,
                )
            info = ZipInfo(name)
            info.compress_type = ZIP_DEFLATED
            target.writestr(info, data)


def write(path, sheets):
    book = Workbook(write_only=True)
    normal = Font(name="Arial", size=10)
    bold = Font(name="Arial", size=10, bold=True)
    rule = Border(bottom=Side(style="thin", color="8092A1"))
    align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for title, layout in sheets.items():
        ws = book.create_sheet(title)
        if ws.title != title:
            raise ValueError("Ambiguous worksheet title.")
        ws.sheet_view.showGridLines = True
        ws.freeze_panes = layout.freeze
        for j, width in enumerate(layout.widths, 1):
            ws.column_dimensions[get_column_letter(j)].width = width
        for span in layout.merges:
            ws.merged_cells.add(span)
        for i in range(1, len(layout.headers) + 1):
            ws.row_dimensions[i].height = 30
        for i, row in enumerate(layout.rows(), 1):
            cells = []
            for v in row:
                if v is None:
                    cells.append(None)
                    continue
                cell = WriteOnlyCell(ws, value=v)
                if isinstance(v, str):
                    _label(v)
                    if len(v) > 32767:
                        raise ValueError("Label exceeds Excel cell limit.")
                    cell.data_type = "s"
                if i <= len(layout.headers):
                    cell.font = bold
                    cell.border = rule
                    cell.alignment = align
                else:
                    cell.font = normal
                cells.append(cell)
            ws.append(cells)
    save(book, path)


def verify(path, sheets):
    """Check every cell, including gaps and the padding below shorter series."""
    from .submission import equal

    data = Path(path).read_bytes() if isinstance(path, (str, Path)) else path.getvalue()
    with ZipFile(BytesIO(data)) as archive:
        for name in archive.namelist():
            if name.startswith(("xl/externalLinks/", "xl/drawings/", "xl/media/")) or (
                name.endswith(".rels") and b"External" in archive.read(name)
            ):
                raise ValueError("Unexpected drawing or external link in source data.")
    book = load_workbook(BytesIO(data), data_only=False)
    checked = 0
    try:
        if book.sheetnames != list(sheets) or book.defined_names:
            raise ValueError("Submission worksheets or defined names changed.")
        for ws in book:
            title = ws.title
            layout = sheets[title]
            if ws.sheet_state != "visible" or any(
                d.hidden
                for dims in (ws.row_dimensions, ws.column_dimensions)
                for d in dims.values()
            ):
                raise ValueError(f"Hidden data in {title}.")
            if (
                ws.freeze_panes != layout.freeze
                or ws.sheet_view.showGridLines is False
                or set(map(str, ws.merged_cells.ranges)) != set(layout.merges)
                or ws.max_column != len(layout.columns)
                or any(
                    ws.column_dimensions[get_column_letter(j)].width != width
                    for j, width in enumerate(layout.widths, 1)
                )
            ):
                raise ValueError(f"Submission layout changed in {title}.")
            for i, (row, actual) in enumerate(zip_longest(layout.rows(), ws.iter_rows()), 1):
                if row is None or actual is None:
                    raise ValueError(f"{title} data block length changed.")
                for v, cell in zip(row, actual, strict=True):
                    where = f"{title}!{cell.coordinate}"
                    if cell.data_type == "f" or cell.hyperlink or cell.comment:
                        raise ValueError(f"Unexpected formula, annotation or link at {where}.")
                    if not equal(v, cell.value):
                        raise ValueError(f"Submission mismatch at {where}.")
                    if v is None:
                        continue
                    heading = i <= len(layout.headers)
                    if (
                        cell.font.name != "Arial"
                        or cell.font.sz != 10
                        or cell.font.bold != heading
                        or heading
                        and (
                            not cell.border.bottom
                            or cell.border.bottom.style != "thin"
                            or cell.alignment.horizontal != "center"
                            or cell.alignment.vertical != "center"
                        )
                    ):
                        raise ValueError(f"Submission style changed at {where}.")
                    checked += type(v) in (int, float)
    finally:
        book.close()
    return checked
