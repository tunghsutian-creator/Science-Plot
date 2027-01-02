"""Read a prepared table exactly once. No specimen inference or instrument transforms."""

from __future__ import annotations

from contextlib import contextmanager
import csv
import os
import stat
from dataclasses import dataclass
from hashlib import sha256
import io
from math import isfinite
from pathlib import Path
import re

from sciplot_core.rendering_contract.quantities import header


@contextmanager
def directory(path, parent=None):
    """Pin every path component, including the parents of an explicitly selected root."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.dup(parent) if parent is not None else os.open("/", flags)
    try:
        for part in path.parts if parent is not None else path.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def file_stamp(info):
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def read_regular(fd, path, *, optional=False, expected=None, limit=None):
    from . import project

    if limit is None:
        limit = project.MAX_BYTES + 1024**2
    path = Path(path)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("Require a relative study file.")
    try:
        with directory(path.parent, fd) as parent:
            file = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=parent)
    except FileNotFoundError:
        if optional:
            return None
        raise
    with os.fdopen(file, "rb") as stream:
        info = os.fstat(file)
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("Expected a regular study file within the size limit.")
        stamp = file_stamp(info)
        if expected is not None and stamp != expected:
            raise project.Conflict("Source replaced before reading.")
        raw = stream.read(info.st_size + 1)
        with directory(path.parent, fd) as parent:
            latest = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if (
            info.st_size != len(raw)
            or stamp != file_stamp(os.fstat(file))
            or stamp != file_stamp(latest)
        ):
            raise project.Conflict("Source changed during inspection.")
        return raw


def read_scoped(root, path, *, expected=None, check_workbook=True, budget=None):
    """Pin directory and file identities for the entire snapshot, including workbook inventory."""
    from . import project

    limit = project.MAX_BYTES if budget is None else min(project.MAX_BYTES, budget["remaining"])
    with directory(root) as fd:
        raw = read_regular(fd, path.relative_to(root), expected=expected, limit=limit)
        if not os.path.samestat(os.fstat(fd), root.lstat()):
            raise project.Conflict("Study root changed during inspection.")
    if budget is not None:
        budget["remaining"] -= len(raw)
    if check_workbook and path.suffix.casefold() == ".xlsx":
        from zipfile import BadZipFile, ZipFile

        try:
            with ZipFile(io.BytesIO(raw)) as book:
                size = sum(row.file_size for row in book.infolist())
                if size > limit:
                    raise ValueError("Expanded workbook exceeds the study size limit.")
        except BadZipFile as exc:
            raise ValueError("Invalid XLSX workbook.") from exc
        if budget is not None:
            budget["remaining"] -= max(0, size - len(raw))
    return raw


@dataclass(frozen=True)
class ScopedSource:
    """Open the validated local path, persist only its portable name."""

    root: Path
    path: Path
    stamp: tuple | None = None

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
    path = (
        source.path
        if isinstance(source, ScopedSource)
        else Path(source).expanduser().resolve(strict=True)
    )
    key = (path, sheet)
    if key not in cache:
        frozen = ("workbook", path)
        if frozen in cache:
            raw, digest = cache[frozen]
        else:
            if not path.is_file():
                raise ValueError("Provide a regular processed table.")
            raw = (
                read_scoped(source.root, path, expected=source.stamp)
                if isinstance(source, ScopedSource)
                else path.read_bytes()
            )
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


def xlsx_rows(page, raw, *, missing=None):
    """Resolve cached values from the same bytes. Inspection can report missing cells."""
    from openpyxl import load_workbook
    from .project import MAX_BYTES

    # One reference per cell already needs eight bytes on the supported runtime.
    if (page.max_row or 0) * (page.max_column or 0) > MAX_BYTES // 8:
        raise ValueError("Workbook dimensions exceed the study size limit.")
    cache = None
    cached_row = 0
    try:
        for i, cells in enumerate(page, 1):
            row = [cell.value for cell in cells]
            for cell in cells:
                if cell.data_type != "f":
                    continue
                if cache is None:
                    cache = load_workbook(
                        io.BytesIO(raw), read_only=True, data_only=True, keep_links=False
                    )
                    values = iter(cache[page.title])
                while cached_row < i:
                    cached = next(values)
                    cached_row += 1
                value = cached[cell.column - 1]
                if value.value is None or value.data_type == "e":
                    if missing is None:
                        raise ValueError(
                            f"{page.title}!{cell.coordinate}: recalculate and save the workbook."
                        )
                    missing(cell)
                else:
                    row[cell.column - 1] = value.value
            yield row
    finally:
        if cache is not None:
            cache.close()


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
            rows = list(xlsx_rows(book[sheet], raw))
        finally:
            book.close()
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
