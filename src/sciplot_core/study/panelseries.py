"""Read an explicitly pinned Figure Source Data sheet, never instrument files."""

from collections import OrderedDict
from copy import deepcopy
from io import BytesIO
import math
import os
from pathlib import Path
import re
from statistics import mean, stdev
from threading import Lock
from types import SimpleNamespace
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from . import digests, inventory, paper, tablecheck

_SOURCE = re.compile(r"(?:.+[ _-])?Figure_Source_Data\.xlsx", re.I)
_MARKER = re.compile(r"Fig\.\s*(S?[1-9]\d{0,3}[a-z])(?=\s|$|[:.])", re.I)
_CELL = re.compile(r"([A-Z]{1,3})([1-9]\d{0,6})")
_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_DOC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_CACHE = OrderedDict()
_LOCK = Lock()
_MAX_GROUPS = 8
_MAX_REPEATS = 100


class _Snapshot(BytesIO):
    """Pass already verified bytes through the same bounded ZIP reader as tablecheck."""

    def stat(self):
        return SimpleNamespace(st_size=self.getbuffer().nbytes)


def _source(folder, config, files, key, expected):
    from .local import _document, _open

    path, meta = _document(folder, {"files": files, "config": config}, "source", key)
    if not expected or meta.get("sha256") != expected:
        raise ValueError("ExamplePlots源表与提纲版本不符，请先复核")
    with _open(path) as (stream, info):
        if info.st_size > tablecheck._MAX_ARCHIVE:
            raise ValueError("ExamplePlots源表过大")
        if any(
            getattr(info, "st_" + field) != meta.get(field)
            for field in ("size", "mtime_ns", "ctime_ns")
        ):
            raise ValueError("ExamplePlots源表已变动，请刷新课题")
        data = stream.read(info.st_size + 1)
        inventory._verify(os.fstat(stream.fileno()), info)
        inventory._verify(path.lstat(), info)
        if len(data) != info.st_size or digests.sha256_hex(data) != expected:
            raise ValueError("ExamplePlots源表摘要变化，请先复核")
        return data


def _sheet(book, name):
    if any(
        book.getinfo(part).file_size > 1024 * 1024
        for part in ("xl/workbook.xml", "xl/_rels/workbook.xml.rels")
    ):
        raise ValueError("工作簿目录过大")
    root = ET.fromstring(book.read("xl/workbook.xml"))
    sheets = [
        s
        for s in root.findall(f"{_MAIN}sheets/{_MAIN}sheet")
        if s.get("name", "").casefold() == name.casefold()
    ]
    if not sheets:
        return None
    if len(sheets) != 1 or sheets[0].get("state", "visible") != "visible":
        raise ValueError("ExamplePlots源表页名重复或不可见")
    rid = sheets[0].attrib[f"{{{_DOC}}}id"]
    rels = ET.fromstring(book.read("xl/_rels/workbook.xml.rels"))
    candidates = [r for r in rels if r.get("Id") == rid]
    if len(candidates) != 1:
        raise ValueError("ExamplePlots源表页引用不唯一")
    rel = candidates[0]
    target = rel.attrib["Target"]
    if (
        rel.get("Type") != _DOC + "/worksheet"
        or rel.get("TargetMode", "Internal") != "Internal"
        or not re.fullmatch(r"(?:/xl/)?worksheets/sheet[1-9]\d*\.xml", target)
    ):
        raise ValueError("ExamplePlots源表页引用无效")
    path = target[1:] if target.startswith("/") else "xl/" + target
    return sheets[0].attrib["name"], path


def _text(node):
    return "".join(t.text or "" for t in node.iter(_MAIN + "t"))


def _value(cell, strings):
    if cell.find(_MAIN + "f") is not None:
        raise ValueError("绘图源表区段不能含公式，请先核对数值")
    kind = cell.get("t", "n")
    raw = cell.findtext(_MAIN + "v")
    if kind == "inlineStr":
        return _text(cell)
    if raw is None:
        return None
    if kind == "str":
        return raw
    if kind == "s" and raw.isascii() and raw.isdecimal():
        return strings[int(raw)]
    if (
        kind == "n"
        and len(raw) < 80
        and re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?", raw)
    ):
        return float(raw)
    raise ValueError("绘图源表中含有不支持的单元格类型")


def _section(book, path, target):
    strings = []
    if "xl/sharedStrings.xml" in book.namelist():
        with book.open("xl/sharedStrings.xml") as stream:
            for _, item in ET.iterparse(stream):
                if item.tag == _MAIN + "si":
                    if len(strings) >= 100_000:
                        raise ValueError("工作簿字符串表过大")
                    strings.append(_text(item))
                    item.clear()
    rows = None
    active = False
    previous = 0
    # Read preceding sections only far enough to find their markers. Ignore
    # worksheet dimension hints, which can be stale or excessively large.
    with book.open(path) as stream:
        for _, row in ET.iterparse(stream):
            if row.tag != _MAIN + "row":
                continue
            index = int(row.attrib["r"])
            if not previous < index <= 1_048_576:
                raise ValueError("源表行号重复或次序无效")
            previous = index
            cells = row.findall(_MAIN + "c")
            if not cells:
                row.clear()
                continue
            first = cells[0]
            marker = None
            if first.get("r") == f"A{index}" and first.get("t") in {
                "s",
                "str",
                "inlineStr",
            }:
                title = _value(first, strings)
                if isinstance(title, str):
                    marker = _MARKER.match(title.strip())
            if marker:
                active = marker[1].casefold() == target.casefold()
                if active:
                    if rows is not None:
                        raise ValueError("论文源表有重复的分图标题")
                    rows = []
            if active:
                if row.get("hidden") in {"1", "true"}:
                    raise ValueError("分图区段含隐藏行，请先核对")
                values = {}
                for cell in cells:
                    match = _CELL.fullmatch(cell.attrib["r"])
                    if not match or int(match[2]) != index or match[1] in values:
                        raise ValueError("绘图源表单元格地址无效或重复")
                    values[match[1]] = _value(cell, strings)
                present = {k for k, v in values.items() if v not in (None, "")}
                if marker:
                    if present != {"A"}:
                        raise ValueError("请单独一行标注分图标题")
                elif present:
                    if present != set("ABCD") or len(rows) >= 1 + _MAX_GROUPS * (
                        _MAX_REPEATS + 2
                    ):
                        raise ValueError("分图需完整的四列长表，最多 8 组、每组 100 点")
                    rows.append((index, [values[k] for k in "ABCD"]))
            row.clear()
    return rows


def _label(value):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 120
        or not value.isprintable()
        or value.lstrip().startswith("=")
    ):
        raise ValueError("绘图源表的标签须为有效单行文字")
    return value.strip()


def _series(rows, sheet):
    if not rows:
        raise ValueError("分图尚未填写绘图数据")
    condition, statistic, sample, heading = map(_label, rows[0][1])
    if (
        condition not in {"relative change", "Condition"}
        or statistic != "Statistic"
        or sample != "Sample"
        or not re.fullmatch(r"[^()]+\([^()]*[^()\s][^()]*\)", heading)
    ):
        raise ValueError("请选择按条件、统计量、样品、物理量（单位）整理的四列绘图表")
    groups = {}
    for row, data in rows[1:]:
        series, kind, code = map(_label, data[:3])
        value = data[3]
        if not isinstance(value, float) or not math.isfinite(value):
            raise ValueError("测量值、均值和标准差须为有限数值")
        g = groups.setdefault((code, series), dict(values=[], specimens=[]))
        if len(groups) > _MAX_GROUPS:
            raise ValueError("暂支持最多 8 组样品")
        if kind == "individual values":
            if len(g["values"]) >= _MAX_REPEATS:
                raise ValueError("每组至多 100 个测量值")
            g["values"].append(value)
            g["specimens"].append(f"{sheet}!D{row}")
        elif kind in {"mean", "sample SD"} and kind not in g:
            g[kind] = value
        else:
            raise ValueError("统计量重复或含无法识别的统计类型")
    if not groups:
        raise ValueError("缺少样品组")
    names = set()
    for (code, series), group in groups.items():
        values = group["values"]
        if len(values) < 2 or "mean" not in group or "sample SD" not in group:
            raise ValueError("每组须有均值、样本标准差和至少两个测量值")
        if group["sample SD"] < 0 or not all(
            math.isclose(group.pop(key), fn(values), rel_tol=1e-10, abs_tol=1e-12)
            for key, fn in (("mean", mean), ("sample SD", stdev))
        ):
            raise ValueError("源表均值或样本标准差与测量值不符")
        short = re.sub(r"^(\d+(?:\.\d+)?%) relative change$", r"\1", series)
        name = f"{code} · {short}"
        if name.casefold() in names:
            raise ValueError("样品组名称重复，请核对")
        names.add(name.casefold())
        group["name"] = name
    if all(
        re.fullmatch(r"\d+(?:\.\d+)?% relative change", level) for _, level in groups
    ):
        condition = "relative change"
    return dict(heading=heading, condition=condition, groups=list(groups.values()))


def _parse(data, number, target):
    with tablecheck._workbook(_Snapshot(data)) as checked, ZipFile(checked) as book:
        found = _sheet(book, f"Figure {number}")
        if found is None:
            return None
        name, path = found
        rows = _section(book, path, target)
        return None if rows is None else _series(rows, name)


def read(folder: Path, config: dict, files: dict, number: str, label: str):
    """Return every group from one pinned manuscript panel. IDs are source cells."""
    number = paper._number(number)
    if label == "":
        return None
    label = paper._label(label)
    target = number + label
    entries = [
        e
        for e in config.get("paper", [])
        if e["kind"] == "figure"
        and e["number"] == number
        and any(p["label"] == label for p in e["panels"])
    ]
    if not entries:
        return None
    pins = entries[0]["pins"]
    candidates = [key for key in pins if _SOURCE.fullmatch(Path(key).name)]
    if not candidates:
        return None
    if len(entries) != 1 or len(candidates) != 1:
        raise ValueError("存在多份ExamplePlots源表，请先明确版本")
    key = candidates[0]
    digest = pins[key]
    try:
        data = _source(folder, config, files, key, digest)
        # Always hash the current pinned source; retain only checked numbers
        # and labels, never a workbook or a path from a different project.
        token = (digest, target)
        with _LOCK:
            if token not in _CACHE:
                _CACHE[token] = _parse(data, number, target)
                if len(_CACHE) > 8:
                    _CACHE.popitem(last=False)
            _CACHE.move_to_end(token)
            result = deepcopy(_CACHE[token])
    except ValueError:
        raise
    except Exception as error:
        raise ValueError("不能读取已登记的ExamplePlots源表，请复核文件与提纲") from error
    if result is not None:
        result["target"] = target
        for group in result["groups"]:
            group.update(path=key, sha256=digest)
    return result
