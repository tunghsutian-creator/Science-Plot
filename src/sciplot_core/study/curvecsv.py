"""Read pinned, explicitly tagged XY tables. Never infer axes from a file name."""

import csv
from pathlib import Path
import re
from unicodedata import normalize

from . import inventory, paneldata, panelseries, paper, tablepeek

# Three header rows specify quantities, units and series, in that order.
# Support only unambiguous material-plot schemas. Units are case sensitive.
_AXES = {
    "Strain": ("Stress",),
    "Angular frequency": (
        "Storage modulus",
        "Loss modulus",
        "Loss factor",
        "Complex viscosity magnitude",
    ),
    "Temperature": ("Heat flow", "Residual"),
    "Distance from mold wall": (
        "Temperature",
        "Temperature gradient",
        "Storage modulus",
        "Modulus drop rate",
    ),
}
_UNITS = {
    "Strain": ("%",),
    "Stress": ("MPa",),
    "Angular frequency": ("rad s⁻¹", "rad/s"),
    "Storage modulus": ("Pa",),
    "Loss modulus": ("Pa",),
    "Loss factor": ("1",),
    "Complex viscosity magnitude": ("Pa s", "Pa·s"),
    "Temperature": ("°C",),
    "Heat flow": ("W g⁻¹", "W/g"),
    "Residual": ("W g⁻¹", "W/g"),
    "Distance from mold wall": ("mm",),
    "Temperature gradient": ("K/mm",),
    "Modulus drop rate": ("decades/mm",),
}
_PARTS = {
    "Storage modulus": "储能模量 G′（Pa）",
    "Loss modulus": "损耗模量 G″（Pa）",
    "Loss factor": "损耗因子 tan δ",
    "Complex viscosity magnitude": "复数黏度的模 |η*|（Pa·s）",
    "Temperature": "温度（°C）",
    "Temperature gradient": "温度梯度（K/mm）",
    "Modulus drop rate": "S（decades/mm）",
}
_MAX_GROUPS = 8
_MAX_POINTS = 100_000


class DuplicateSeries(ValueError):
    """Individually verified series cannot be combined without a version decision."""


def _series_names(title):
    return re.split(r"\s+[与和]\s+|、\s*", title)


def _expected(figure, part, horizontal, vertical):
    """Only independent declarations in the current outline establish coverage.

    For example a frequency-sweep file can be a valid curve but contain only
    one of the two materials named in the figure. Unknown prose is preview-only.
    """
    title = figure["title"]
    if horizontal == "Angular frequency" and part == _PARTS[vertical]:
        marker = " 的流变频率扫描"
        if title.endswith(marker):
            return _series_names(title.removesuffix(marker))
    elif horizontal == "Distance from mold wall" and part == _PARTS[vertical]:
        marker = " 下沿距模壁方向的分布"
        if title.endswith(marker):
            return _series_names(title.removesuffix(marker))
    elif horizontal == "Strain" and part == "拉伸应力–应变曲线":
        match = re.fullmatch(r"减重 (.+) 时 (.+) 的拉伸性能", title)
        if match:
            return [
                f"{material} · {level} weight reduction"
                for level in _series_names(match[1])
                for material in _series_names(match[2])
            ]
    elif horizontal == "Temperature":
        marker = " 的实测热流、总拟合、组分分峰及基线"
        if vertical == "Heat flow" and part.endswith(marker):
            match = re.fullmatch(r"(.+) 的热流分峰拟合(?:及晶体质量分数)?", title)
            if match:
                return ["Measured", "Total fit", *_series_names(match[1]), "Baseline"]
        if vertical == "Residual":
            match = re.fullmatch(r"([一二三四五六七八1-8])组拟合残差随温度的变化", part)
            if match:
                count = (
                    int(match[1])
                    if match[1].isdigit()
                    else 1 + "一二三四五六七八".index(match[1])
                )
                samples = [
                    p["text"].removesuffix(marker)
                    for p in figure["panels"]
                    if p["text"].endswith(marker)
                ]
                if len(samples) == count:
                    return samples
    return []


def _coordinate(text, line):
    if not text.isprintable() or len(text) > 256:
        raise ValueError("曲线表坐标格式无效")
    number = paneldata._measurement(text, line)
    if abs(number) > 1e250 or 0 < abs(number) < 1e-250:
        raise ValueError("曲线表坐标超出绘图范围")
    return number


def _table(raw, delimiter, key, digest):
    rows = csv.reader(tablepeek._lines(raw), delimiter=delimiter, strict=True)
    axes = next(rows, [])
    if len(axes) < 2 or axes[1] not in _AXES.get(axes[0], ()):
        return None
    width = len(axes)
    units = next(rows, [])
    labels = next(rows, [])
    if (
        width % 2
        or width > 2 * _MAX_GROUPS
        or len(units) != width
        or len(labels) != width
        or axes != axes[:2] * (width // 2)
        or units != units[:2] * (width // 2)
        or any(units[j] not in _UNITS[axes[j]] for j in (0, 1))
    ):
        raise ValueError("曲线表的坐标列和单位须一致且成对")
    groups = []
    for j in range(0, width, 2):
        label = labels[j]
        if (
            not tablepeek._safe(label)
            or not label.strip()
            or label != label.strip()
            or len(label) > 80
            or label != labels[j + 1]
        ):
            raise ValueError("同一曲线两列须标注相同的组名")
        groups.append(
            dict(
                name=label.replace(" || ", " · "),
                path=key,
                sha256=digest,
                x=[],
                values=[],
            )
        )
    for index, row in enumerate(rows, 4):
        if index > tablepeek._MAX_ROWS or len(row) != width or not any(row):
            raise ValueError("曲线表行数超限或含空行、错列")
        for j, g in enumerate(groups):
            x, y = row[2 * j : 2 * j + 2]
            # Aligned, trailing empty pairs pad shorter series. No gap may be
            # bridged, including a blank pair before the first measurement.
            if x == y == "":
                continue
            if len(g["x"]) != index - 4 or not x or not y:
                raise ValueError("曲线表不能含断行或缺少单边坐标")
            g["x"].append(_coordinate(x, index))
            g["values"].append(_coordinate(y, index))
    for j, g in enumerate(groups):
        if len(g["x"]) < 2 or min(g["x"]) == max(g["x"]):
            raise ValueError("每条曲线至少需要两个不同的横坐标")
        if axes[0] == "Angular frequency" and min(g["x"]) <= 0:
            raise ValueError("频扫曲线的角频率须为正")
        g["locator"] = (
            f"第 4–{len(g['x']) + 3} 行 · {chr(65 + 2 * j)}:{chr(66 + 2 * j)}"
        )
    return (*axes[:2], *units[:2]), groups


def _log(groups, axis):
    low = min(min(g[axis]) for g in groups)
    return low > 0 and max(max(g[axis]) for g in groups) >= 100 * low


def read(folder, config, files, number, label):
    """Return every series or none. A missing or ambiguous input blocks redraw."""
    number = paper._number(number)
    if label == "":
        return None
    label = paper._label(label)
    target = number + label
    links = {
        k: v
        for k, v in config.get("links", {}).items()
        if v.get("category") == "绘图数据"
        and v.get("figure", "").casefold() == target.casefold()
    }
    if not links:
        return None
    entries = [
        e
        for e in config.get("paper", [])
        if e["kind"] == "figure" and e["number"] == number
    ]
    if len(entries) != 1:
        return None
    figure = entries[0]
    parts = [p for p in figure["panels"] if p["label"] == label]
    if len(parts) != 1:
        return None
    part = parts[0]["text"]
    if inventory.stale(figure["pins"], files) or any(
        "待核" in s for s in (part, figure["title"], figure.get("note", ""))
    ):
        raise ValueError("曲线提纲尚待核对")
    if len(links) > _MAX_GROUPS:
        raise ValueError("曲线表数量超限，请核对分组")
    groups = []
    layout = None
    unsupported = False
    for key, link in links.items():
        delimiter = {".csv": ",", ".tsv": "\t"}.get(Path(key).suffix.lower())
        if not delimiter:
            unsupported = True
            continue
        pins = link.get("pins", {})
        size = files.get(key, {}).get("size")
        if (
            not pins.get(key)
            or inventory.stale(pins, files)
            or "待核" in link.get("note", "")
            or type(size) is not int
            or not 0 < size <= tablepeek._MAX_BYTES
        ):
            raise ValueError("曲线表未核实、已变更或超过大小限制")
        try:
            raw = panelseries._source(folder, config, files, key, pins[key])
            parsed = _table(raw, delimiter, key, pins[key])
        except (OSError, KeyError, csv.Error, UnicodeError) as exc:
            raise ValueError("无法读取已登记的曲线表，请先核对") from exc
        if parsed is None:
            unsupported = True
            continue
        axes, series = parsed
        if layout and layout != axes:
            raise ValueError("同一分图的物理量或单位不一致")
        layout = axes
        groups.extend(series)
        if len(groups) > _MAX_GROUPS or sum(len(g["x"]) for g in groups) > _MAX_POINTS:
            raise ValueError("曲线组数或点数超限")
    if layout is None:
        return None
    if unsupported:
        raise ValueError("同一分图混有其他绘图表，请先确认范围")
    if len({normalize("NFKC", g["name"]).casefold() for g in groups}) != len(groups):
        raise DuplicateSeries("存在同名曲线或不同版本，请先核对")
    x, y, xunit, yunit = layout
    expected = _expected(figure, part, x, y)
    complete = len(expected) == len(groups) and set(expected) == {
        g["name"] for g in groups
    }
    # Related provenance is not automatically another XY source. A source
    # with extra identity/processing qualifiers needs an explicit review.
    if any(
        any(field in link for field in ("related", "sample", "condition", "specimen"))
        for link in links.values()
    ):
        complete = False
    if complete:
        groups.sort(key=lambda g: expected.index(g["name"]))
    return dict(
        target=target,
        kind="curve",
        xheading=f"{x} ({xunit})",
        heading=f"{y} ({yunit})",
        xlog=x == "Angular frequency" and _log(groups, "x"),
        ylog=y in ("Storage modulus", "Loss modulus", "Complex viscosity magnitude")
        and _log(groups, "values"),
        groups=groups,
        complete=complete,
    )
