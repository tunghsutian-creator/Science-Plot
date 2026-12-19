"""Registered repeated measurements for one explicitly selected panel."""

from contextlib import closing
import csv
from hashlib import sha256
from io import BytesIO, StringIO
from math import isfinite
import os
from pathlib import Path
import re
from types import SimpleNamespace
from unicodedata import normalize

from sciplot_core.rendering_contract import quantities

from . import archive, inventory, paper, plotdata, tablecheck


class _Snapshot(BytesIO):
    """Pass the exact bytes we fingerprinted to the bounded ZIP reader."""

    def stat(self):
        return SimpleNamespace(st_size=self.getbuffer().nbytes)


def _contents(folder, item):
    from .local import _open

    key = item.get("path")
    if (
        not isinstance(key, str)
        or not key.startswith(plotdata.ROOT + "/")
        or key.count("/") != 1
    ):
        raise ValueError("请选择课题内的绘图表")
    path = folder / plotdata.ROOT / archive._name(key.split("/")[1])
    suffix = path.suffix.lower()
    if suffix not in plotdata.TYPES:
        raise ValueError("绘图表须为 CSV、TSV 或 XLSX")
    try:
        with _open(path) as (stream, info):
            if info.st_size > tablecheck._MAX_ARCHIVE:
                raise ValueError("绘图表太大，请单独整理本分图的数据")
            data = stream.read(info.st_size + 1)
            try:
                inventory._verify(os.fstat(stream.fileno()), info)
                inventory._verify(path.lstat(), info)
            except ValueError as exc:
                raise ValueError("读取时绘图表已变，请重新核对") from exc
    except OSError as exc:
        raise ValueError("无法读取绘图表，请核对文件位置") from exc
    if len(data) != info.st_size or sha256(data).hexdigest() != item.get("sha256"):
        raise ValueError("绘图表内容已变，请重新核对")
    return data, suffix


def _rows(data, suffix):
    try:
        if suffix != ".xlsx":
            with StringIO(data.decode("utf-8-sig"), newline="") as stream:
                yield from csv.reader(
                    stream, delimiter="," if suffix == ".csv" else "\t", strict=True
                )
            return
        from openpyxl import load_workbook

        with (
            tablecheck._workbook(_Snapshot(data)) as stream,
            closing(
                load_workbook(stream, read_only=True, data_only=False, keep_links=False)
            ) as book,
        ):
            # Registration prefers a sheet named 绘图数据. Never silently switch
            # to an unverified cover sheet or a later worksheet during redraw.
            first = book.worksheets[0]
            if (
                first.sheet_state != "visible"
                or first.title != book.sheetnames[0]
                or ("绘图数据" in book and first.title != "绘图数据")
            ):
                raise ValueError("请将「绘图数据」放在工作簿首表")
            first.reset_dimensions()
            yield from first.iter_rows()
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError("请检查绘图表的 UTF-8 编码和表格格式") from exc
    except Exception as exc:
        raise ValueError("绘图表无法解析，请核对文件格式和首表位置") from exc


def _measurement(cell, line):
    value = tablecheck._value(cell)
    error = f"绘图表第 {line} 行须为有限实测数值，不能含空值、公式或百分比格式"
    if isinstance(cell, str):
        if not re.fullmatch(
            r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value.strip()
        ):
            raise ValueError(error)
    elif (
        cell.data_type != "n"
        or type(value) not in (int, float)
        or "%" in cell.number_format
    ):
        raise ValueError(error)
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(error) from exc
    if not isfinite(result):
        raise ValueError(error)
    # Reject underflow that would turn a measurement into an exact zero.
    if (
        not result
        and isinstance(value, str)
        and re.search("[1-9]", value.lower().partition("e")[0])
    ):
        raise ValueError(error)
    return result


def _series(folder, item):
    column = item.get("specimen_column")
    included = item.get("included")
    if not column or not included:
        raise ValueError("请先登记试样列和入图清单")
    if not 2 <= len(included) <= 100:
        raise ValueError("每组需有 2 至 100 个试样")
    expected = set(included)
    if len(expected) != len(included) or any(
        ex["specimen"] in expected for ex in item.get("excluded", [])
    ):
        raise ValueError("试样清单有重复或与排除清单冲突")
    with closing(_rows(*_contents(folder, item))) as rows:
        header = [tablecheck._value(c) for c in next(rows, ())]
        if len(header) != 2 or any(
            not isinstance(h, str)
            or not h.isprintable()
            or not h.strip()
            or len(h) > 160
            or h.lstrip().startswith("=")
            for h in header
        ):
            raise ValueError("绘图表首行仅可包含试样编号和一个测量值列")
        header = [h.strip() for h in header]
        if header.count(column) != 1:
            raise ValueError("绘图表试样列与登记不符")
        col = header.index(column)
        heading = header[1 - col]
        title, unit = quantities.header(heading)
        if (
            not title
            or not unit
            or quantities.canonical_unit(unit) not in quantities._axis_units()
        ):
            raise ValueError("请在测量列标题中明确物理量和 SciPlot 可识别的单位")
        samples = {}
        for line, row in enumerate(rows, 2):
            if len(row) != 2:
                raise ValueError(f"绘图表第 {line} 行应有两列，不能有空行")
            specimen = tablecheck._identifier(row[col], line)
            if specimen in samples or specimen not in expected:
                raise ValueError(f"绘图表第 {line} 行试样重复或不在入图清单中")
            samples[specimen] = _measurement(row[1 - col], line)
        if samples.keys() != expected:
            raise ValueError("绘图表缺少登记的试样")
    return heading, samples


def _order(group):
    return [
        int(s) if i % 2 else s
        for i, s in enumerate(re.split(r"([0-9]+)", group["name"].casefold()))
    ]


def read(folder: Path, rows: list[dict], number: str, label: str) -> dict:
    """Use every current matching group or fail as a unit. Never infer coverage."""
    target = paper._number(number) + (paper._label(label) if label != "" else "")
    matches = [
        r for r in rows if r["figure"].casefold() == target.casefold() and r["current"]
    ]
    if not matches:
        raise ValueError(f"图 {target} 尚未关联绘图表")
    if len(matches) > 8:
        raise ValueError("每张分图最多支持 8 组绘图数据")
    if any(r.get("outdated") is not False for r in matches):
        raise ValueError("有绘图表或来源待核对，请先更新")
    names, digests = set(), set()
    groups = []
    heading = None
    for item in matches:
        name = item.get("series") or item.get("title")
        if not isinstance(name, str) or not name.strip() or not name.isprintable():
            raise ValueError("请明确绘图表组名")
        key = normalize("NFC", name.strip()).casefold()
        if key in names or item.get("sha256") in digests:
            raise ValueError("绘图表存在同名组别或重复数据，请核对")
        names.add(key)
        current, samples = _series(folder, item)
        if heading is not None and current != heading:
            raise ValueError("各组的物理量名称和单位必须一致")
        heading = current
        digests.add(item["sha256"])
        groups.append(
            dict(
                name=name,
                values=list(samples.values()),
                specimens=list(samples),
                sha256=item["sha256"],
                path=item["path"],
            )
        )
    return dict(target=target, heading=heading, groups=sorted(groups, key=_order))
