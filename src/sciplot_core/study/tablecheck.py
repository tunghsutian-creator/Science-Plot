"""Check a prepared plotting table against explicit specimen decisions, read-only."""

from contextlib import closing
import csv
from io import BytesIO
from math import isfinite
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

_MAX_ARCHIVE = 8 * 1024 * 1024
_MAX_EXPANDED = 32 * 1024 * 1024
_MAX_CELLS = 2_000_000


def _workbook(path):
    # Bound inflation even for a false ZIP size. Hand openpyxl only the checked
    # bytes, stored uncompressed so repeated reads cannot inflate them again.
    if path.stat().st_size > _MAX_ARCHIVE:
        raise ValueError("绘图工作簿过大")
    checked = BytesIO()
    with ZipFile(path) as source, ZipFile(checked, "w") as dest:
        parts = source.infolist()
        if (
            len(parts) > 256
            or len(set(source.namelist())) != len(parts)
            or sum(part.file_size for part in parts) > _MAX_EXPANDED
        ):
            raise ValueError("绘图工作簿过大或包含重复文件")
        for part in parts:
            if (
                part.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                or part.flag_bits & 1
            ):
                raise ValueError("不支持该工作簿的压缩或加密方式")
            with source.open(part) as stream:
                raw = stream.read(part.file_size + 1)
            if len(raw) != part.file_size or b"<!DOCTYPE" in raw.replace(b"\0", b""):
                raise ValueError("绘图工作簿内容无效")
            dest.writestr(part.filename, raw)
    checked.seek(0)
    return checked


def _worksheet(path):
    from openpyxl import load_workbook

    with (
        _workbook(path) as stream,
        closing(
            load_workbook(stream, read_only=True, data_only=False, keep_links=False)
        ) as book,
    ):
        sheet = book["绘图数据"] if "绘图数据" in book else book.worksheets[0]
        # Stale dimensions must not hide a later, possibly excluded specimen.
        sheet.reset_dimensions()
        remaining = _MAX_CELLS
        for row in sheet.iter_rows():
            remaining -= max(1, len(row))
            if remaining < 0:
                raise ValueError("绘图工作表范围过大")
            yield row


def _rows(path):
    suffix = path.suffix.lower()
    try:
        if suffix in {".csv", ".tsv"}:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                delim = "," if suffix == ".csv" else "\t"
                yield from csv.reader(stream, delimiter=delim, strict=True)
        elif suffix == ".xlsx":
            yield from _worksheet(path)
        else:
            raise ValueError("绘图表须为 CSV、TSV 或 XLSX")
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError("请检查绘图表的 UTF-8 编码和表格格式") from exc
    except ValueError:
        raise
    except Exception as exc:
        # Invalid workbook structures can surface as parser, ZIP or lookup errors.
        raise ValueError("无法读取绘图表，请检查文件格式") from exc


def _value(cell):
    return cell if isinstance(cell, str) else cell.value


def _identifier(cell, line):
    value = _value(cell)
    if isinstance(cell, str) or cell.data_type in {"s", "inlineStr"}:
        if value and value.strip() and not value.lstrip().startswith("="):
            return value
    elif (
        cell.data_type == "n"
        and (type(value) is int or type(value) is float and isfinite(value))
        and cell.number_format in ("General", "0", "@")
    ):
        return str(value)
    raise ValueError(
        f"请在绘图表第 {line} 行填写试样编号，公式或带前导零的编号请转为文本"
    )


def validate(
    path: Path, specimen_column: str, included: list[str], excluded: list[dict]
):
    """Match exact IDs, allowing multiple measurements per specimen."""
    if not specimen_column:
        return
    expected = set(included)
    omitted = {item["specimen"] for item in excluded}
    seen = set()
    with closing(_rows(path)) as rows:
        header = [
            str(v).strip() if v is not None else "" for v in map(_value, next(rows, ()))
        ]
        if header.count(specimen_column) != 1:
            raise ValueError(f"绘图表首行必须有且仅有一个 {specimen_column!r} 列")
        column = header.index(specimen_column)
        for line, row in enumerate(rows, 2):
            if all(_value(cell) in (None, "") for cell in row):
                continue
            if len(row) <= column:
                raise ValueError(f"绘图表第 {line} 行缺少试样编号")
            specimen = _identifier(row[column], line)
            if specimen in omitted:
                raise ValueError(f"绘图表第 {line} 行仍含已排除试样 {specimen!r}")
            if specimen not in expected:
                raise ValueError(f"绘图表第 {line} 行的试样不在入图清单中")
            seen.add(specimen)
    if missing := expected - seen:
        raise ValueError(f"绘图表缺少已纳入的试样 {min(missing)!r}")
