"""XY preview and vector output on the same Core Graphics surface as the grouped-data panels."""

from array import array
from contextlib import ExitStack
from dataclasses import dataclass
from math import ceil, floor, hypot, isfinite, log10
import re

from sciplot_core.rendering_contract import contract_value
from sciplot_core.style_values import DEFAULT_LINE_STYLE_SEQUENCE, physical_size_points

from .appearance import check, defaults, factor as _factor, pt, scatter
from .panelart import _FULL, _Surface, marker_size, panel_label, rgb
from .panelpdf import PDFSurface, tiff_300
from .panelseries import _MAX_GROUPS
from .preview import _FLOAT, _INT, _PTR, _SIZE

_SUPERSCRIPT = str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹")


@dataclass(frozen=True)
class _Axis:
    lo: float
    hi: float
    log: bool
    ticks: list
    upper: float | None = None

    def _value(self, position):
        if self.upper is not None and position == self.hi:
            return self.upper
        return 10.0**position if self.log else position

    @property
    def domain(self):
        return self._value(self.lo), self._value(self.hi)

    @property
    def tick_values(self):
        return [self._value(v) for v, _ in self.ticks]

    def map(self, value):
        return ((log10(value) if self.log else value) - self.lo) / (self.hi - self.lo)


def _axis(low, high, log, density, upper=None):
    """Choose ticks in data units. Only the projection changes on a log axis."""
    if log and low <= 0:
        raise ValueError("对数轴要求所有坐标严格大于零")
    if log and low < 1e-250:
        raise ValueError("坐标精度超出对数画布范围")
    if upper is not None and upper < high:
        raise ValueError("纵轴上限不能裁切实测坐标")
    decades = log and (high == low or log10(high) - log10(low) >= 0.75)
    if decades:
        a, b = log10(low), log10(high)
        pad = max(0.055, (b - a) * 0.045) if a != b else 0.6
        lo, hi = a - pad, b + pad
    else:
        span = high - low or abs(low) * 0.25 or 1
        if not 1e-250 < span < 1e250 or max(abs(low), abs(high)) > span * 1e10:
            raise ValueError("数值精度超出画布可表示的范围")
        pad = span * (0.04 if high > low else 0.5)
        raw_lo, raw_hi = low - pad, high + pad
        lo, hi = (log10(raw_lo), log10(raw_hi)) if log else (raw_lo, raw_hi)
    # Keep the lower limit fixed. Restoring the reported high limit also
    # restores the automatic tick grid, including its original padding.
    if upper is not None and upper == (10.0**hi if log else hi):
        upper = None
    if upper is not None:
        hi = log10(upper) if log else upper
        raw_hi = upper
    if decades or (upper is not None and log and hi - lo >= 0.75):
        ticks = _log_ticks(lo, hi, density)
    else:
        ticks = _linear_ticks(raw_lo, raw_hi, log, density)
    if upper is not None and ticks[-1][0] != hi:
        ticks = [(v, text) for v, text in ticks if v < hi - 0.09 * (hi - lo)]
        ticks.append((hi, f"{upper:.7g}"))
    if len({s for _, s in ticks}) != len(ticks) or len(ticks) < 2:
        raise ValueError("刻度精度不足，请先核对数据量级")
    return _Axis(lo, hi, log, ticks, upper)


def _log_ticks(lo, hi, density):
    step = max(1, ceil((floor(hi) - ceil(lo)) / density))
    ticks = []
    for k in range(floor(lo), ceil(hi) + 1):
        if hi - lo >= 2.2 and lo <= k <= hi and k % step == 0:
            ticks.append((k, "10" + str(k).translate(_SUPERSCRIPT)))
        if hi - lo < 2.2:
            for n in (1, 2, 5):
                if lo <= k + log10(n) <= hi:
                    ticks.append(
                        (
                            k + log10(n),
                            f"{n * 10.0**k:.7g}" if -3 <= k <= 4 else f"{n}e{k}",
                        )
                    )
    return ticks


def _linear_ticks(lo, hi, log, density):
    scale = 10 ** floor(log10((hi - lo) / density))
    step = next(
        scale * k
        for k in (1, 2, 2.5, 5, 10, 20)
        if scale * k >= (hi - lo) / (density + 1)
    )
    ticks = []
    for i in range(ceil(lo / step), floor(hi / step) + 1):
        v = i * step
        ticks.append((log10(v) if log else v, f"{v:.7g}"))
    return ticks


def _project(series, xaxis, yaxis, box):
    """One contiguous CGPoint array in acquisition order, including repeats."""
    left, bottom, right, top = box
    coords = array("d")
    for x, y in zip(series["x"], series["values"], strict=True):
        coords.append(left + (right - left) * xaxis.map(x))
        coords.append(bottom + (top - bottom) * yaxis.map(y))
    return coords


def _markers(coords, idx, unit, occupied):
    # Vary the phase between series so overlapping lines still show their keys.
    # Select original observations by screen distance, never interpolated values.
    if len(coords) <= 32:
        yield from range(0, len(coords), 2)
        return
    last = 0
    remaining = 32
    distance = (0.04 + 0.023 * (idx % 4)) * unit
    for k in range(2, len(coords), 2):
        x, y = coords[k], coords[k + 1]
        if hypot(x - coords[last], y - coords[last + 1]) < distance:
            continue
        if any(
            abs(x - a) < 0.028 * unit and abs(y - b) < 0.028 * unit for a, b in occupied
        ):
            continue
        occupied.append((x, y))
        yield k
        remaining -= 1
        if not remaining:
            return
        last = k
        distance = 0.109 * unit


def _diameter(groups, unit):
    """One size per plot. Check nearby symbols across groups without moving a point."""
    size = 0.032 * unit
    minimum = 0.012 * unit
    cell = size / 0.80
    grid = {}
    for coords in groups:
        for k in range(0, len(coords), 2):
            x, y = coords[k], coords[k + 1]
            i, j = floor(x / cell), floor(y / cell)
            for column in (i - 1, i, i + 1):
                for row in (j - 1, j, j + 1):
                    for a, b in grid.get((column, row), ()):
                        size = min(size, 0.80 * max(abs(a - x), abs(b - y)))
                        if size <= minimum:
                            return minimum
            grid.setdefault((i, j), []).append((x, y))
    return size


class _XY:
    def stroke(self, color, width, dashed=False, opacity=1):
        self.draw("SetRGBStrokeColor", *rgb(color), opacity)
        self.draw("SetLineWidth", width)
        pattern = (_FLOAT * 2)(width * 4, width * 2.7)
        self.call(
            "CGContextSetLineDash",
            None,
            [_PTR, _FLOAT, _PTR, _SIZE],
            self.ctx,
            0,
            pattern,
            2 if dashed else 0,
        )

    def path(self, coords):
        # Bind the numeric buffer once per path, not once per data point.
        self.call(
            "CGContextAddLines",
            None,
            [_PTR, _PTR, _SIZE],
            self.ctx,
            (_FLOAT * len(coords)).from_buffer(coords),
            len(coords) // 2,
        )

    def symbol(self, x, y, size, idx, level=None):
        self.point(x, y, size, level, idx)

    def series(
        self,
        coords,
        idx,
        dashed,
        style,
        unit,
        occupied,
        diameter=None,
        points_by_sample=None,
    ):
        if style != "scatter":
            self.stroke(*_line(idx, dashed, unit))
            self.path(coords)
            self.draw("StrokePath")
        if style != "curve":
            if dashed:
                self.stroke(*_line(idx, False, unit))
            points = (
                range(0, len(coords), 2)
                if style == "scatter"
                else _markers(coords, idx, unit, occupied)
            )
            size = diameter or marker_size(pt(unit))
            for k in points:
                slot, level = (
                    points_by_sample[k // 2] if points_by_sample else (idx, None)
                )
                self.symbol(coords[k], coords[k + 1], size, slot, level)

    def legend(self, entries, y, style, unit):
        width = self.size[0] - 0.145 * unit
        cell = width / len(entries)
        key = defaults("legend")
        scale = pt(unit)
        for j, (name, idx, dashed) in enumerate(entries):
            x = 0.10 * unit + j * cell
            swatch = physical_size_points(f"{key['key_length_mm']}mm") * scale
            if style != "scatter":
                line = _line(idx, dashed, unit)
                self.stroke(*line)
                self.segment(x, y, x + swatch, y, line[1])
                if dashed:
                    self.stroke(*_line(idx, False, unit))
            if style == "scatter" or (style == "curve-points" and idx is not None):
                self.symbol(
                    x + swatch / 2,
                    y,
                    marker_size(scale),
                    idx,
                    dashed if idx is None else None,
                )
            self.text(
                name,
                x + swatch + 0.012 * unit,
                y,
                scale * key["font_size_pt"],
                align=0,
                legend=True,
                limit=cell - swatch - 0.029 * unit,
            )


class _Canvas(_XY, _Surface):
    pass


class _Document(_XY, PDFSurface):
    pass


def _line(idx, dashed, unit):
    style = defaults("line", idx if idx is not None else 0)
    color = style["line_color"] if idx is not None else defaults("legend")["color"]
    pattern = DEFAULT_LINE_STYLE_SEQUENCE[1] if dashed else style["line_style"]
    return (
        color,
        style["line_width_pt"] * pt(unit),
        pattern == "dashed",
        style["line_opacity"],
    )


def _rows(entries, w, unit):
    cell = (0.105 + max(len(name) for name, *_ in entries) * 0.017) * unit
    columns = max(1, min(4, int((w - 0.145 * unit) / cell)))
    return [entries[j : j + columns] for j in range(0, len(entries), columns)]


def _keys(data, w, unit):
    groups = data["groups"]
    names = [g["name"] for g in groups]
    slots = data.get("sample_indices", {})
    by_point = {}
    is_scatter = data["kind"] == "scatter"
    grid = (scatter(groups) if slots else None) if is_scatter else _factor(names)
    if grid:
        samples, levels, pairs = grid
        ids = [slots.get(name, i) for i, name in enumerate(samples)]
        keys = [(s, idx, False) for s, idx in zip(samples, ids, strict=True)]
        extras = []
        if is_scatter:
            keys.sort(key=lambda entry: entry[1])
            # Split the mapping in acquisition order, never the plotted arrays.
            points = [(ids[i], level) for i, level in pairs]
            order = []
            free = iter(
                i for i in range(len(contract_value("palette.colors"))) if i not in ids
            )
            mixed = "This work" in names
            for j, g in enumerate(groups):
                if not mixed or g["name"] == "This work":
                    n = len(g["values"])
                    by_point[j], points = points[:n], points[n:]
                    order.append((None, False))
                else:
                    slot = next(free)
                    extras.append((g["name"], slot, False))
                    order.append((slot, False))
            if mixed:
                keys = [(f"{name} (This work)", idx, False) for name, idx, _ in keys]
        else:
            order = [(ids[i], level) for i, level in pairs]
        rows = _rows(keys, w, unit)
        rows.append([(v + " weight reduction", None, i) for i, v in enumerate(levels)])
        if extras:
            rows.extend(_rows(extras, w, unit))
    else:
        count = len(contract_value("palette.colors"))
        order = [
            (
                slots.get(name, i),
                i >= count or name.casefold() in ("total fit", "baseline"),
            )
            for i, name in enumerate(names)
        ]
        rows = _rows(
            [(name, *key) for name, key in zip(names, order, strict=True)], w, unit
        )
    return rows, order, by_point


def _draw(surface, data, style, label, xaxis, yaxis, *, legend=True):
    w, h = surface.size
    unit = min(w, h)
    rows, order, by_point = _keys(data, w, unit)
    if len(rows) * 0.062 * unit > 0.32 * h:
        raise ValueError("图例过长，请先缩短组名或调整分图尺寸")
    panel_label(surface, label, unit)
    # Visibility never changes the series mapping or the data rectangle.
    if legend:
        for i, row in enumerate(rows):
            surface.legend(row, h - (0.056 + 0.059 * i) * unit, style, unit)

    axis = defaults("axis")
    scale = pt(unit)
    font = scale * axis["font_size_pt"]
    left = 0.145 * unit + max(len(t) for _, t in yaxis.ticks) * font * 0.55
    right = w - 0.061 * unit
    bottom = 0.164 * unit
    top = h - (0.079 + 0.062 * len(rows)) * unit
    if left > 0.42 * w:
        raise ValueError("数值刻度过长，请核对量级和单位")
    sw = scale * axis["line_width_pt"]
    tick = scale * axis["tick_length_pt"]
    tw = scale * axis["major_tick_width_pt"]
    surface.stroke(axis["color"], sw)
    surface.segment(left, top, left, bottom, sw)
    surface.segment(left - sw / 2, bottom, right, bottom, sw)
    surface.stroke(axis["tick_color"], tw)
    for v, text in yaxis.ticks:
        y = bottom + (v - yaxis.lo) / (yaxis.hi - yaxis.lo) * (top - bottom)
        surface.segment(left - tick, y, left, y, tw)
        surface.text(
            text,
            left - tick - scale * axis["tick_label_padding_pt"],
            y,
            font,
            align=1,
            limit=left - 0.11 * unit,
        )
    xs = [
        left + (v - xaxis.lo) / (xaxis.hi - xaxis.lo) * (right - left)
        for v, _ in xaxis.ticks
    ]
    stride = min(
        (b - a for a, b in zip(xs, xs[1:], strict=False)), default=right - left
    )
    for x, (_, text) in zip(xs, xaxis.ticks, strict=True):
        surface.segment(x, bottom, x, bottom - tick, tw)
        surface.text(
            text,
            x,
            bottom - 0.054 * unit,
            font,
            limit=min(0.9 * stride, 1.95 * (w - x)),
        )
    surface.text(
        data["xheading"],
        (left + right) / 2,
        0.045 * unit,
        font,
        limit=0.99 * (right - left),
    )
    surface.text(
        data["heading"],
        0.048 * unit,
        (top + bottom) / 2,
        font,
        vertical=True,
        limit=0.99 * (top - bottom),
    )
    join = {"miter": 0, "round": 1, "bevel": 2}[defaults("line")["line_join"]]
    surface.call("CGContextSetLineJoin", None, [_PTR, _INT], surface.ctx, join)
    surface.call("CGContextSetLineCap", None, [_PTR, _INT], surface.ctx, 1)
    occupied = []
    paths = [
        _project(g, xaxis, yaxis, (left, bottom, right, top)) for g in data["groups"]
    ]
    diameter = (
        min(marker_size(scale), _diameter(paths, unit)) if style == "scatter" else None
    )
    for j, (coords, (idx, dashed)) in enumerate(zip(paths, order, strict=True)):
        surface.series(
            coords, idx, dashed, style, unit, occupied, diameter, by_point.get(j)
        )


def axes(data, style, label, aspect, *, edits=None):
    """Validate XY data and return the actual projected x and y axes."""
    if edits is None:
        edits = {}
    if not isinstance(edits, dict) or edits.keys() - {"y.max", "legend.visible"}:
        raise ValueError("请核对曲线或散点图编辑字段")
    if type(edits.get("legend.visible", True)) is not bool:
        raise ValueError("请用布尔值设置图例显隐")
    upper = edits.get("y.max")
    if "y.max" in edits and (
        type(upper) not in (int, float) or abs(upper) > 1e300 or not isfinite(upper)
    ):
        raise ValueError("请指定有限且可表示的纵轴上限")
    if (
        type(aspect) not in (int, float)
        or not 0.65 <= aspect <= 2.4
        or (data["kind"], style)
        not in (("curve", "curve"), ("curve", "curve-points"), ("scatter", "scatter"))
    ):
        raise ValueError("请选择有效的曲线或散点图样式和尺寸")
    check(data)
    groups = data["groups"]
    if (
        not 1 <= len(groups) <= _MAX_GROUPS
        or sum(len(g["x"]) for g in groups) > 100_000
    ):
        raise ValueError("请核对曲线组数和总点数")
    names = [g["name"] for g in groups]
    if (
        any(
            not isinstance(s, str)
            or not s.strip()
            or not s.isprintable()
            or len(s) > 128
            for s in [*names, data["xheading"], data["heading"]]
        )
        or len(set(names)) != len(groups)
        or not isinstance(label, str)
        or (label and not re.fullmatch(r"[a-zA-Z]", label))
    ):
        raise ValueError("请核对坐标轴、组名和分图编号")
    for g in groups:
        if (
            len(g["x"]) != len(g["values"])
            or len(g["x"]) < (1 if style == "scatter" else 2)
            or any(
                type(v) not in (int, float) or abs(v) > 1e250 or not isfinite(v)
                for k in ("x", "values")
                for v in g[k]
            )
        ):
            raise ValueError("请核实每组坐标的数量与数值")
    result = []
    for key, flag, n in (("x", "xlog", 5), ("values", "ylog", 6)):
        if type(data[flag]) is not bool:
            raise ValueError("请明确是否使用对数轴")
        result.append(
            _axis(
                min(min(g[key]) for g in groups),
                max(max(g[key]) for g in groups),
                data[flag],
                n,
                upper if key == "values" else None,
            )
        )
    return result[0], result[1]


def _paint(stack, surface_type, data, style, label, aspect, edits):
    xy = axes(data, style, label, aspect, edits=edits)
    w, h = round(_FULL * min(1, aspect)), round(_FULL * min(1, 1 / aspect))
    surface = surface_type(stack, w, h)
    _draw(
        surface,
        data,
        style,
        label,
        *xy,
        legend=(edits or {}).get("legend.visible", True),
    )
    return surface


def render(data: dict, style: str, label: str, aspect: float, *, edits=None) -> bytes:
    """Render only verified XY groups. Never interpolate, sort or reconnect scatter."""
    with ExitStack() as stack:
        return _paint(stack, _Canvas, data, style, label, aspect, edits).png()


def render_document(data, style, label, aspect, *, edits=None, tiff=False):
    """Draw the same vector paths and optionally rasterize the page at 300 dpi."""
    if type(tiff) is not bool:
        raise ValueError("请用布尔值选择是否同时生成 TIFF")
    with ExitStack() as stack:
        pdf = _paint(stack, _Document, data, style, label, aspect, edits).document()
    return pdf, tiff_300(pdf) if tiff else None
