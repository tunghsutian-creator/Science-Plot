"""Read a prepared table exactly once. No specimen inference or instrument transforms."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from hashlib import sha256
import io
from math import isfinite
from pathlib import Path
import re

from sciplot_core.rendering_contract.quantities import header


@dataclass(frozen=True)
class ScopedSource:
    """Open the validated local path, persist only its portable name."""

    root: Path
    path: Path

    def __fspath__(self):
        return str(self.path)


@dataclass(frozen=True)
class Table:
    path: Path
    sha256: str
    sheet: str | None
    rows: list
    selection: dict | None = None

    @property
    def name(self):
        return self.path.name

    @property
    def headers(self):
        return [str(value).strip() if value is not None else "" for value in self.rows[0]]


def snapshot(source, sheet, cache):
    """Freeze a workbook once per request even if Excel saves it between tabs."""
    path = Path(source).expanduser().resolve(strict=True)
    key = (path, sheet)
    if key not in cache:
        frozen = ("workbook", path)
        if frozen in cache:
            raw, digest = cache[frozen]
        else:
            if not path.is_file():
                raise ValueError("Provide a regular processed table.")
            raw = path.read_bytes()
            digest = sha256(raw).hexdigest()
            if path.suffix.lower() in (".xls", ".xlsx"):
                cache[frozen] = raw, digest
        sheet_name, rows = read_rows(path, sheet, raw)
        if len(rows) < 2 or len(rows[0]) < 2 or any(len(row) != len(rows[0]) for row in rows):
            raise ValueError("Provide a rectangular table with a header and measurements.")
        cache[key] = Table(path, digest, sheet_name, rows)
    return cache[key]


def workbook_rows(path, raw):
    """Read the sheet inventory from the same bytes used for measurement binding."""
    if path.suffix.lower() == ".xls":
        import xlrd

        with xlrd.open_workbook(file_contents=raw, on_demand=True) as book:
            return {name: book.sheet_by_name(name).nrows for name in book.sheet_names()}
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook

        book = load_workbook(io.BytesIO(raw), read_only=True, keep_links=False)
        try:
            return {ws.title: ws.max_row or sum(1 for _ in ws) for ws in book.worksheets}
        finally:
            book.close()
    return {}


def read_rows(path, sheet, raw):
    """Decode cells only. Binding is strict, while preflight can diagnose bad widths."""
    suffix = path.suffix.lower()
    if suffix in {".csv", ".tsv", ".txt"}:
        if sheet is not None:
            raise ValueError("A sheet selector requires a workbook.")
        reader = csv.reader(
            io.StringIO(raw.decode("utf-8-sig"), newline=""),
            delimiter="," if suffix == ".csv" else "\t",
            strict=True,
        )
        rows = list(reader)
    elif suffix == ".xls":
        import xlrd

        with xlrd.open_workbook(file_contents=raw, on_demand=True) as book:
            sheets = book.sheet_names()
            if sheet is None and len(sheets) == 1:
                sheet = sheets[0]
            if sheet not in sheets:
                raise ValueError(f"Select one worksheet explicitly from {sheets}.")
            page = book.sheet_by_name(sheet)
            rows = [
                [
                    c.value if c.ctype in {xlrd.XL_CELL_NUMBER, xlrd.XL_CELL_TEXT} else None
                    for c in page.row(i)
                ]
                for i in range(page.nrows)
            ]
    elif suffix == ".xlsx":
        from openpyxl import load_workbook

        book = load_workbook(io.BytesIO(raw), read_only=True, keep_links=False)
        try:
            if sheet is None and len(book.sheetnames) == 1:
                sheet = book.sheetnames[0]
            if sheet not in book.sheetnames:
                raise ValueError(f"Select one worksheet explicitly from {book.sheetnames}.")
            rows = []
            formulas = {}
            for cells in book[sheet]:
                for cell in cells:
                    if cell.data_type == "f":
                        formulas.setdefault(cell.row, []).append(cell.column)
                rows.append([cell.value for cell in cells])
        finally:
            book.close()
        if formulas:
            # Excel stores the expression and its last calculated value separately.
            # Bind both views to the same immutable input bytes.
            values = load_workbook(
                io.BytesIO(raw), read_only=True, data_only=True, keep_links=False
            )
            try:
                for i, cells in enumerate(values[sheet], 1):
                    for j in formulas.get(i, ()):
                        cell = cells[j - 1]
                        if cell.value is None or cell.data_type == "e":
                            from openpyxl.utils import get_column_letter

                            raise ValueError(
                                f"{sheet}!{get_column_letter(j)}{i}: recalculate and save the workbook."
                            )
                        rows[i - 1][j - 1] = cell.value
            finally:
                values.close()
    else:
        raise ValueError("Provide processed UTF-8 CSV, TSV, XLS or XLSX data.")
    return sheet, rows


def number(value, row, column):
    message = f"Expected a finite measurement at row {row + 1}, column {column + 1}."
    try:
        parsed = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(message) from exc
    if isinstance(value, bool) or not isfinite(parsed):
        raise ValueError(message)
    return parsed


def index_for(names, selector):
    if isinstance(selector, list):
        raise ValueError(
            "Choose one named or zero-based column per channel. For multiple y columns, "
            "use one binding per series or a top-level wide source with stack_bars and no views."
        )
    if type(selector) is int:
        index = selector
    elif isinstance(selector, str) and selector.startswith("column:"):
        index = int(selector.partition(":")[2])
    else:
        exact = [i for i, name in enumerate(names) if selector == name]
        if not exact:
            exact = [
                i for i, name in enumerate(names) if normal(header(name)[0]) == normal(selector)
            ]
        if len(exact) != 1:
            raise ValueError(
                f"Choose one named or zero-based column for {selector!r} from {names}."
            )
        return exact[0]
    if index < 0 or index >= len(names):
        raise ValueError(f"Column index {index} is outside this table.")
    return index


def normal(value):
    return re.sub(r"[\s_-]+", "_", str(value).strip().casefold())


def sample_value(table, row, selected):
    cells = table.rows[row]
    identities = {str(cells[i]).strip() if cells[i] is not None else "" for i in selected}
    if "" in identities or len(identities) != 1:
        raise ValueError("The selected pair does not share one sample ID.")
    return identities.pop()


def dataset(
    table,
    columns,
    units,
    *,
    start,
    sample_row=None,
    unit_row=None,
    categorical=False,
    grouped=False,
    line_gaps=False,
    single_point=False,
    dictionaries=None,
):
    if len(set(columns.values())) != len(columns):
        raise ValueError("Each channel requires its own column.")
    selected = list(columns.values())
    end = len(table.rows)
    while end > start and all(
        table.rows[end - 1][i] is None or not str(table.rows[end - 1][i]).strip() for i in selected
    ):
        end -= 1
    if start >= end:
        raise ValueError("The selected table has no measurements.")
    labels, data = [], {}
    for role, idx in columns.items():
        if role in ("text", "reference"):
            items = [
                str(row[idx]).strip() if row[idx] is not None else ""
                for row in table.rows[start:end]
            ]
            if not all(items):
                raise ValueError(f"Missing {role}.")
            codes = {v: i for i, v in enumerate(dict.fromkeys(items))}
            dictionaries[role] = list(codes)
            values = [codes[v] for v in items]
        elif role in ("cycle_id", "branch_id"):
            if units[role]:
                raise ValueError("Cycle and branch identifiers must be dimensionless.")
            items = [row[idx] for row in table.rows[start:end]]
            if any(v is None or not str(v).strip() for v in items):
                raise ValueError(f"Missing {role}.")
            if all(re.fullmatch(r"(0|[1-9][0-9]{0,14})", str(v)) for v in items):
                values = [int(v) for v in items]
            else:
                codes = {v: i for i, v in enumerate(dict.fromkeys(items))}
                dictionaries[role] = list(codes)
                values = [codes[v] for v in items]
        elif role == "x" and categorical:
            labels = [
                str(row[idx]).strip() if row[idx] is not None else ""
                for row in table.rows[start:end]
            ]
            if not all(labels) or not grouped and len(set(labels)) != len(labels):
                raise ValueError("Use distinct nonempty categories for the processed values.")
            codes = {label: i for i, label in enumerate(dict.fromkeys(labels), 1)}
            values = [codes[label] for label in labels]
            labels = list(codes)
        else:
            values = [
                None
                if (role == "z" or line_gaps and role in ("x", "y")) and row[idx] in (None, "")
                else number(row[idx], i, idx)
                for i, row in enumerate(table.rows[start:end], start)
            ]
        data[role] = {
            "values": values,
            "unit": units[role],
            "label": table.headers[idx],
        }
    if not categorical and not single_point and end - start < 2:
        raise ValueError("A curve requires at least two points.")
    region = {
        "sheet": table.sheet,
        "header_rows": [0],
        "unit_row": unit_row,
        "sample_row": sample_row,
        "data_start_row": start,
        "data_end_row": end,
    }
    if sample_row is not None:
        region["sample_value"] = sample_value(table, sample_row, selected)
    return data, region, labels
