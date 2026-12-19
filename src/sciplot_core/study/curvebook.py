"""Read contiguous, explicitly headed XY blocks from pinned manuscript tables."""

from collections import OrderedDict
from math import isfinite
import re
from threading import Lock
from typing import NamedTuple
from unicodedata import normalize
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from sciplot_core.rendering_contract.quantities import canonical_unit, catalog, header

from . import panelseries as ps, paper, sheettrace, tablecheck

_CACHE = OrderedDict()
_LOCK = Lock()
_MAX_POINTS = 100_000
_SAMPLE = {"sample", "样品", "样品名", "试样"}
_MATERIAL = {"material", "材料"}
_GROUP = {"group", "组别", "分组"}
_DIMENSIONLESS = {
    "loss factor",
    "loss factor, tan δ",
    "tan δ",
    "损耗因子",
    "损耗因子, tan δ",
    "normalized stress",
    "normalized stress, σ/σ0",
    "归一化应力",
    "归一化应力, σ/σ0",
}


class _Axis(NamedTuple):
    quantity: str
    title: str
    unit: str
    scale: str = "linear"


def _sec_axes():
    rules = catalog()
    rule = rules["rules"]["gpc_sec_chromatogram"]
    return {k: _Axis(rule[k], *rules["axes"][rule[k]]) for k in ("x", "y")}


def dimensionless(heading):
    return (
        normalize("NFKC", heading).casefold() in _DIMENSIONLESS
        or heading == _sec_axes()["y"].title
    )


def distribution_axes(xhead, yhead, *, scatter):
    """Interpret the ratio only with its contract-defined molar mass axis."""
    axes = _sec_axes()
    distribution = axes["y"].title
    if distribution not in (xhead, yhead):
        return None
    title, unit = header(xhead.replace("（", "(").replace("）", ")"))
    if (
        scatter
        or yhead != distribution
        or title != axes["x"].title
        or not unit
        or canonical_unit(unit) != axes["x"].unit
    ):
        raise ValueError("请核对摩尔质量分布的横纵轴、单位和图形类型。")
    return axes


def _axis(value):
    heading = ps._label(value)
    canonical = normalize("NFKC", heading)
    if not dimensionless(heading) and not re.fullmatch(
        r"[^()]+\([^()]*[^()\s][^()]*\)", canonical
    ):
        raise ValueError("曲线横纵轴须分别标明物理量和单位")
    return heading


def _later_caption(cells, title):
    """A later annotated caption may close a block, never start one here."""
    first = sheettrace._CAPTION.match(title)
    text = cells.get("A", "").strip()
    other = sheettrace._CAPTION.match(text)
    if (
        not first
        or not other
        or first[1].upper() != other[1].upper()
        or first[2].lower() >= other[2].lower()
        or not text.isprintable()
        or len(text) > 240
        or not text[other.end() :].strip(" .:：")
        or sheettrace._SHARED.match(text[other.end() :])
        or sheettrace._LIKE_CAPTION.search(text, other.end())
    ):
        return False
    # A single prose note, never coordinates, number-like text or a second title.
    note = next(value for key, value in cells.items() if key != "A").strip()
    return (
        0 < len(note) <= 240
        and note[0].isalpha()
        and all(c.isalpha() or c in " ,.;:，。；：、-" for c in note)
        and (len(note.split()) > 1 or any("一" <= c <= "鿿" for c in note))
    )


def _rows(book, path, first, last, width, title):
    # sheettrace has validated this exact snapshot, including all occupied
    # addresses and the absence of hidden rows/columns, formulas and duplicates.
    # Re-read typed values here: numeric-looking text is never a measured point.
    strings = sheettrace._strings(book)
    with book.open(path) as stream:
        for _, row in ET.iterparse(stream):
            if row.tag != ps._MAIN + "row":
                continue
            index = int(row.attrib["r"])
            if first < index <= last:
                values = [None] * width
                for cell in row.findall(ps._MAIN + "c"):
                    value = ps._value(cell, strings)
                    if value not in (None, ""):
                        col = ps._CELL.fullmatch(cell.attrib["r"])[1]
                        values[ord(col) - 65] = value
                yield index, values
            elif index > last:
                # A gap in all series terminates the inspector's range.
                # Never render just the prefix of a broken curve.
                cells, numeric = sheettrace._cells(row, index, strings)
                if len(cells) == 1 and sheettrace._LIKE_CAPTION.match(
                    cells.get("A", "").strip()
                ):
                    return
                if (
                    index > last + 1
                    and len(cells) == 2
                    and not numeric
                    and _later_caption(cells, title)
                ):
                    return
                if cells:
                    raise ValueError("曲线数据中断后仍有未标明归属的数据行")
            row.clear()


def _append(group, line, x, y, point=None):
    if not all(isinstance(v, float) and isfinite(v) for v in (x, y)):
        raise ValueError(f"源表第 {line} 行需要成对的有限数值")
    group["x"].append(x)
    group["values"].append(y)
    if point is not None:
        group["labels"].append(ps._label(point))


def _new(name, start, left, right, scatter):
    group = dict(
        name=ps._label(name), x=[], values=[], start=start, left=left, right=right
    )
    if scatter:
        group["labels"] = []
    return group


def _paired(names, rows, width):
    _, headings = next(rows)
    scatter = str(headings[0]).casefold() in _SAMPLE
    stride = 3 if scatter else 2
    if width % stride or width // stride > ps._MAX_GROUPS:
        raise ValueError("请检查曲线列组数和每组列数")
    axes = tuple(map(_axis, headings[stride - 2 : stride]))
    groups = []
    for col in range(0, width, stride):
        block = headings[col : col + stride]
        if block != headings[:stride] or any(
            v is not None for v in names[col + 1 : col + stride]
        ):
            raise ValueError("各曲线须明确分组，横纵轴、物理量和单位须一致")
        groups.append(_new(names[col], 0, col, col + stride - 1, scatter))
    if len({g["name"].casefold() for g in groups}) != len(groups):
        raise ValueError("曲线组名重复，请先核对")
    count = 0
    for line, values in rows:
        for i, group in enumerate(groups):
            block = values[i * stride : (i + 1) * stride]
            if all(value is None for value in block):
                continue
            if group["start"] == 0:
                group["start"] = line
            if line != group["start"] + len(group["x"]):
                raise ValueError("曲线中间有缺行，不能跨行连线")
            if scatter and block[0] is None:
                raise ValueError("散点缺少样品标记")
            _append(group, line, *block[-2:], block[0] if scatter else None)
            count += 1
            if count > _MAX_POINTS:
                raise ValueError("分图数据点过多")
    if not scatter and any(len(g["x"]) < 2 for g in groups):
        raise ValueError("每条曲线至少需要两对坐标")
    return axes, groups, scatter


def _materials(headings, rows):
    if len(headings) != 4:
        raise ValueError("材料散点须依次列出材料、组别和两列坐标")
    axes = tuple(map(_axis, headings[2:]))
    groups = {}
    previous = None
    for count, (line, (material, raw_name, x, y)) in enumerate(rows, 1):
        if count > _MAX_POINTS:
            raise ValueError("分图数据点过多")
        name = ps._label(raw_name)
        if name != previous:
            if name.casefold() in groups or len(groups) >= ps._MAX_GROUPS:
                raise ValueError("请将同组散点连续列出，并核对组数")
            groups[name.casefold()] = _new(name, line, 0, 3, True)
            previous = name
        _append(groups[name.casefold()], line, x, y, ps._label(material))
    return axes, list(groups.values()), True


def _parse(raw, section):
    match = re.fullmatch(r"A(\d+):([A-Z])(\d+)", section["range"])
    if not match:
        raise ValueError("曲线列数超出支持范围")
    first, last = int(match[1]), int(match[3])
    if last - first > _MAX_POINTS + 2:
        raise ValueError("曲线范围过大")
    width = ord(match[2]) - 64
    with tablecheck._workbook(ps._Snapshot(raw)) as checked, ZipFile(checked) as book:
        sheet, path = ps._sheet(book, section["sheet"])
        rows = _rows(book, path, first, last, width, section["title"])
        _, headings = next(rows)
        materials = (
            str(headings[0]).casefold() in _MATERIAL
            and str(headings[1]).casefold() in _GROUP
        )
        if materials:
            (xhead, yhead), groups, scatter = _materials(headings, rows)
        else:
            (xhead, yhead), groups, scatter = _paired(headings, rows, width)
    if not groups or any(not g["x"] for g in groups):
        raise ValueError("有空白曲线组")
    for group in groups:
        left, right = chr(65 + group.pop("left")), chr(65 + group.pop("right"))
        start = group.pop("start")
        group["locator"] = f"{sheet}!{left}{start}:{right}{start + len(group['x']) - 1}"
    # Keep every value, including zeros, negative tails and repeated X values.
    xmin = min(min(g["x"]) for g in groups)
    xmax = max(max(g["x"]) for g in groups)
    ymin = min(min(g["values"]) for g in groups)
    ymax = max(max(g["values"]) for g in groups)
    ashby = (
        materials
        and xhead.casefold().startswith(("density", "密度"))
        and yhead.casefold().startswith(("specific ", "比"))
    )
    if ashby and (xmin <= 0 or ymin <= 0):
        raise ValueError("材料比性能对数图要求所有坐标为正，请核对单位和数据")
    xlog = ashby or (xmin > 0 and xmax / xmin >= 100)
    ylog = ashby or (xlog and ymin > 0 and ymax / ymin >= 100)
    if axes := distribution_axes(xhead, yhead, scatter=scatter):
        xlog = axes["x"].scale == "log"
        ylog = axes["y"].scale == "log"
        if xlog and xmin <= 0:
            raise ValueError("摩尔质量对数轴要求所有横坐标为正。")
    return dict(
        kind="scatter" if scatter else "curve",
        xheading=xhead,
        heading=yhead,
        xlog=xlog,
        ylog=ylog,
        groups=groups,
    )


def read(folder, config, files, number, label):
    """Return an isolated copy. Unsupported shapes are not redraw recipes."""
    number = paper._number(number)
    if label == "":
        return None
    label = paper._label(label)
    section = sheettrace.inspect(folder, config, files, number).get(label)
    if not section:
        return None
    preview = section["preview"]
    if not preview:
        raise ValueError("请核对分图表头和文字")
    first = preview[0]
    if len(first) < 2:
        return None
    if not (first[0].casefold() in _MATERIAL and first[1].casefold() in _GROUP):
        if len(preview) < 3 or first[1]:
            return None
        if preview[1][0].casefold() in _SAMPLE and (
            len(first) < 3 or preview[1][2].casefold() in _SAMPLE
        ):
            return None
    entry = next(
        e for e in config["paper"] if e["kind"] == "figure" and e["number"] == number
    )
    part = next(p for p in entry["panels"] if p["label"] == label)
    if "待核" in part.get("text", ""):
        raise ValueError("分图标注为待核，请先确认版本")
    key = section["key"]
    digest = entry["pins"][key]
    target = number + label
    token = (digest, target)
    # inspect() verifies the pin, file identity and hash on every hit. Cache
    # only validated vectors; rebind the source path for each project.
    with _LOCK:
        if token not in _CACHE:
            raw = ps._source(folder, config, files, key, digest)
            try:
                _CACHE[token] = _parse(raw, section)
            except ValueError:
                raise
            except Exception as exc:
                raise ValueError("请核对论文源表曲线的标题、范围和数据") from exc
            if len(_CACHE) > 6:
                _CACHE.popitem(last=False)
        _CACHE.move_to_end(token)
        result = _CACHE[token].copy()
    result["groups"] = [
        dict(
            {k: v.copy() if isinstance(v, list) else v for k, v in g.items()},
            path=key,
            sha256=digest,
        )
        for g in result["groups"]
    ]
    result["target"] = target
    return result
