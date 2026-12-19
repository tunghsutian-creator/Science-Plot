"""Draw verified study tables on a shared bitmap or vector surface."""

import ctypes as c
from contextlib import ExitStack
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from math import ceil, floor, isfinite, log10, pi
from statistics import mean, stdev

from PIL import Image, ImageColor

from sciplot_core.rendering_contract import contract_value
from .appearance import check, defaults, paired as _paired, pt

from .preview import _FLOAT, _PTR, _SIZE, _Quartz, _Rect


_FULL = 1400


@lru_cache(maxsize=32)
def rgb(value):
    return tuple(v / 255 for v in ImageColor.getrgb(value))


def marker_size(scale):
    point = defaults("point")
    return (point["marker_size_pt"] * 2 + point["marker_line_width_pt"]) * scale


def panel_label(surface, label, unit):
    if label:
        surface.text(
            label,
            0.028 * unit,
            surface.size[1] - 0.056 * unit,
            contract_value("panel_label.font_size_pt") * pt(unit),
            align=0,
            bold=contract_value("panel_label.weight") == "bold",
        )


class _Drawing(_Quartz):
    """CoreText supports unit exponents and font fallback in the minimal Mac runtime."""

    def __init__(self, stack, width, height):
        self.stack = stack
        self.lib = c.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        self.size = width, height
        self.fonts = {}

    def draw(self, name, *args):
        self.call(
            "CGContext" + name, None, [_PTR] + [_FLOAT] * len(args), self.ctx, *args
        )

    def string(self, s):
        return self.create(
            "CFStringCreateWithCString",
            [_PTR, c.c_char_p, c.c_uint],
            None,
            s.encode(),
            0x08000100,
        )

    def attributes(self, size, bold):
        if (size, bold) not in self.fonts:
            family = defaults("axis")["font_family"]
            font = self.create(
                "CTFontCreateWithName",
                [_PTR, _FLOAT, _PTR],
                self.string(family + "-BoldMT" if bold else family),
                size,
                None,
            )
            keys = (_PTR * 2)(
                _PTR.in_dll(self.lib, "kCTFontAttributeName"),
                _PTR.in_dll(self.lib, "kCTForegroundColorFromContextAttributeName"),
            )
            values = (_PTR * 2)(font, _PTR.in_dll(self.lib, "kCFBooleanTrue"))
            # Both the font and the dictionary live for this draw's entire ExitStack.
            attrs = self.create(
                "CFDictionaryCreate",
                [_PTR, _PTR, _PTR, c.c_long, _PTR, _PTR],
                None,
                keys,
                values,
                2,
                None,
                None,
            )
            self.fonts[size, bold] = attrs
        return self.fonts[size, bold]

    def text(
        self,
        s,
        x,
        y,
        size,
        align=0.5,
        bold=False,
        vertical=False,
        limit=None,
        legend=False,
    ):
        def line_at(size):
            attr = self.create(
                "CFAttributedStringCreate",
                [_PTR, _PTR, _PTR],
                None,
                self.string(s),
                self.attributes(size, bold),
            )
            line = self.create("CTLineCreateWithAttributedString", [_PTR], attr)
            width = self.call(
                "CTLineGetTypographicBounds",
                _FLOAT,
                [_PTR, _PTR, _PTR, _PTR],
                line,
                None,
                None,
                None,
            )
            return line, width

        line, width = line_at(size)
        if limit and width > limit:
            if width > 1.8 * limit:
                raise ValueError("图中标签过长，请缩短列名或组名并保留单位")
            size *= limit / width
            line, width = line_at(size)
        self.draw("SaveGState")
        self.draw(
            "SetRGBFillColor",
            *rgb(defaults("legend" if legend else "axis")["color"]),
            1,
        )
        self.draw("TranslateCTM", x, y)
        if vertical:
            self.draw("RotateCTM", pi / 2)
        self.draw("SetTextPosition", -align * width, -0.34 * size)
        self.call("CTLineDraw", None, [_PTR, _PTR], line, self.ctx)
        self.draw("RestoreGState")

    def segment(self, x, y, xx, yy, width):
        self.draw("SetLineWidth", width)
        self.draw("MoveToPoint", x, y)
        self.draw("AddLineToPoint", xx, yy)
        self.draw("StrokePath")

    def point(self, x, y, d, level, idx=None):
        # One path for the data and its key. Empty/full fill distinguishes
        # conditions independently of a sample's house colour and marker.
        style = defaults("point", 0 if idx is None else idx)
        marker = style["marker"]
        ink = rgb(defaults("legend")["color"] if idx is None else style["marker_color"])
        width = d * style["marker_line_width_pt"] / marker_size(1)
        r = (d - width) / 2
        self.draw(
            "SetRGBFillColor",
            *((1, 1, 1) if level == 0 else ink),
            1 if level == 0 else style["marker_opacity"],
        )
        self.draw("SetRGBStrokeColor", *ink, 1)
        self.draw("SetLineWidth", width)
        if marker in ("circle", "square"):
            op = (
                "CGContextAddRect"
                if marker == "square"
                else "CGContextAddEllipseInRect"
            )
            self.call(
                op, None, [_PTR, _Rect], self.ctx, _Rect(x - r, y - r, 2 * r, 2 * r)
            )
        else:
            self.draw("MoveToPoint", x, y + r)
            if marker == "diamond":
                self.draw("AddLineToPoint", x - r, y)
                self.draw("AddLineToPoint", x, y - r)
                self.draw("AddLineToPoint", x + r, y)
            elif marker == "triangle":
                self.draw("AddLineToPoint", x - r, y - r)
                self.draw("AddLineToPoint", x + r, y - r)
            else:
                raise ValueError("当前画布尚不支持契约中的点形")
            self.draw("ClosePath")
        self.call(
            "CGContextDrawPath", None, [_PTR, c.c_int], self.ctx, 3
        )  # fill + stroke


class _Surface(_Drawing):
    def __init__(self, stack, width, height):
        super().__init__(stack, width, height)
        self.pixels = c.create_string_buffer(4 * width * height)
        c.memset(self.pixels, 255, len(self.pixels))
        space = self.create("CGColorSpaceCreateDeviceRGB", [])
        self.ctx = self.create(
            "CGBitmapContextCreate",
            [_PTR, _SIZE, _SIZE, _SIZE, _SIZE, _PTR, c.c_uint],
            self.pixels,
            width,
            height,
            8,
            4 * width,
            space,
            1,
        )

    def image(self):
        self.draw("Flush")
        return Image.frombytes("RGB", self.size, self.pixels.raw, "raw", "RGBX")

    def png(self):
        out = BytesIO()
        self.image().save(out, "PNG", compress_level=3)
        return out.getvalue()


def _tick_step(span, density):
    unit = 10 ** floor(log10(span / 5))
    return next(unit * k for k in (1, 2, 2.5, 5, 10, 20) if unit * k >= span / density)


def _ticks(bottom, top, upper=None):
    span = top - bottom or abs(top) * 0.25 or 1
    if not 1e-250 < span < 1e250 or max(abs(top), abs(bottom)) > span * 1e10:
        raise ValueError("数值精度超出画布可表示的范围")
    lo, hi = bottom - 0.042 * span, top + 0.06 * span
    step = _tick_step(hi - lo, 7.5)
    first, last = floor(lo / step), ceil(hi / step)
    if 0 < first <= 1:
        first = 0
    if -1 <= last < 0:
        last = 0
    if upper is not None and upper < top:
        raise ValueError("纵轴上限不能裁切实测点或误差棒")
    if upper is None or upper == step * last:
        return [step * i for i in range(first, last + 1)]
    # Preserve the automatic lower bound and honour the exact upper bound.
    # Leave room for both endpoint labels even off the regular tick grid.
    low = first * step
    span = upper - low
    if not 0 < span < 1e250:
        raise ValueError("纵轴上限超出画布可表示的范围")
    step = _tick_step(span, 8)
    interior = range(
        ceil((low + span * 0.08) / step), floor((upper - span * 0.08) / step) + 1
    )
    return [low, *(step * i for i in interior), upper]


def _axis(values, stats, edits):
    bounds = [(min(row), max(row)) for row in values]
    bounds.extend((m - s, m + s) for m, s in stats)
    ticks = _ticks(
        min(lo for lo, _ in bounds), max(hi for _, hi in bounds), edits.get("y.max")
    )
    labels = [format(v, ".7g") for v in ticks]
    if len(set(labels)) != len(ticks):
        raise ValueError("刻度精度不足，请先核对数据量级")
    return ticks, labels


def _offsets(ys, step, reserved=0):
    """Colour overlapping vertical intervals into lanes. Y is never jittered."""
    last = [-float("inf")] * 2 if reserved else []
    positions = []
    for y in sorted(ys):
        slot = next((i for i, v in enumerate(last) if y - v >= step), len(last))
        if reserved:
            if slot == len(last):
                last.extend([-float("inf")] * 2)
            if last[slot ^ 1] < last[slot]:
                slot ^= 1
        if slot == len(last):
            last.append(y)
        else:
            last[slot] = y
        positions.append((slot, y))
    mid = (len(last) - 1) / 2
    lanes = sorted(range(len(last)), key=lambda i: abs(i - mid))
    if reserved:
        # Keep the interval centred within its group. Slots alternate left
        # and right, leaving a visible gap for the mean marker and SD caps.
        def offset(i):
            dx = reserved + step * (0.5 + i // 2)
            return dx if i % 2 else -dx

        return [(offset(i), y) for i, y in positions], 2 * ceil(len(last) / 2)
    return [((lanes[i] - mid) * step, y) for i, y in positions], len(last)


@dataclass(frozen=True)
class _Layout:
    ticks: list
    labels: list
    left: float
    right: float
    stride: float
    lane: float
    reserved: float
    available: float
    width: float
    cap: float


def _layout(size, names, values, stats, edits):
    w, h = size
    unit = min(w, h)
    scale = pt(unit)
    ticks, labels = _axis(values, stats, edits)
    font = defaults("axis")["font_size_pt"] * scale
    left = 0.207 * unit + max(0, max(map(len, labels)) - 3) * font * 0.52
    right = w - 0.036 * unit
    if left > 0.46 * w:
        raise ValueError("数值刻度过长，请核对量级和单位")
    # Each group has one lane, including each half of a paired sample.
    lane = (right - left) / len(names)
    stride = 2 * lane if _paired(names) else lane
    spread = min(lane * 0.88, unit * 0.37)
    reserved = width = cap = 0
    if stats:
        # Contract widths are common to all samples. Only the ink varies.
        err = defaults("errorbar")
        reserved = min(spread * 0.145, unit * 0.045)
        width = min(scale * err["line_width_pt"], reserved * 0.45)
        cap = min(scale * err["cap_width_pt"] / 2, reserved * 0.64)
        if "s1.error_width" in edits:
            width = scale * edits["s1.error_width"]
        if "s1.cap" in edits:
            cap = scale * edits["s1.cap"] / 2
        # Enlarge the strip for the mean and SD before packing the points.
        # Explicit widths must fit at their requested physical size.
        reserved = max(reserved, 1.35 * cap, width / 2)
        if reserved * 2 >= spread:
            raise ValueError("误差棒过宽，请减小线宽或端帽宽度以保留实测点")
        if min(width, cap) < 1e-6:
            raise ValueError("误差棒线宽或端帽宽度小于画布绘制精度")
    return _Layout(
        ticks,
        labels,
        left,
        right,
        stride,
        lane,
        reserved,
        spread - 2 * reserved,
        width,
        cap,
    )


def _draw(
    surface,
    heading,
    names,
    values,
    stats,
    label,
    condition=None,
    indices=None,
    *,
    edits=None,
):
    w, h = surface.size
    unit = min(w, h)
    indices = indices or {}
    scale = pt(unit)
    axis = defaults("axis")
    font = axis["font_size_pt"] * scale
    key_font = defaults("legend")["font_size_pt"] * scale
    size = marker_size(scale)
    edits = edits or {}
    paired = _paired(names)
    if paired:
        samples, levels, order = paired
    else:
        samples = names
        levels = []
        order = [(i, 0) for i in range(len(names))]
    slots = [indices.get(s, i) for i, s in enumerate(samples)]
    layout = _layout(surface.size, names, values, stats, edits)
    ticks, labels = layout.ticks, layout.labels
    left, right = layout.left, layout.right
    bottom = (0.177 if paired else 0.138) * unit
    top = h - 0.122 * unit

    def py(value):
        return bottom + (value - ticks[0]) / (ticks[-1] - ticks[0]) * (top - bottom)

    stride, lane = layout.stride, layout.lane
    sw = axis["line_width_pt"] * scale
    tick = scale * axis["tick_length_pt"]
    tw = scale * axis["major_tick_width_pt"]
    surface.draw("SetRGBStrokeColor", *rgb(axis["color"]), 1)
    surface.segment(left, top, left, bottom, sw)
    surface.segment(left - sw / 2, bottom, right, bottom, sw)
    surface.draw("SetRGBStrokeColor", *rgb(axis["tick_color"]), 1)
    for v, text in zip(ticks, labels, strict=True):
        y = py(v)
        surface.segment(left - tick, y, left, y, tw)
        surface.text(
            text, left - tick - scale * axis["tick_label_padding_pt"], y, font, align=1
        )
    surface.text(
        heading,
        0.055 * unit,
        (top + bottom) / 2,
        font,
        vertical=True,
        limit=0.99 * (top - bottom),
    )
    panel_label(surface, label, unit)
    if not edits.get("legend.visible", True):
        levels = []
    described = (
        levels
        and condition == "Weight reduction"
        and all(level.endswith("%") for level in levels)
    )
    if described:
        surface.text(
            condition, 0.30 * w, h - 0.058 * unit, key_font, limit=0.36 * w, legend=True
        )
    for i, level in enumerate(levels):
        x = (
            (0.56 + i * 0.23) * w
            if described
            else left + (right - left) * (0.17 + i * 0.47)
        )
        y = h - 0.058 * unit
        surface.point(x, y, size, i)
        surface.text(
            level,
            x + 0.033 * unit,
            y,
            key_font,
            legend=True,
            align=0,
            limit=0.16 * w if described else (right - left) * 0.29,
        )
    if len(samples) > 1 and any(len(s) * font * 0.60 > stride * 0.94 for s in samples):
        samples = [str(i + 1) for i in range(len(samples))]
    surface.draw("SetRGBStrokeColor", *rgb(axis["tick_color"]), 1)
    for i, sample in enumerate(samples):
        x = left + stride * (i + 0.5)
        surface.segment(x, bottom, x, bottom - tick, tw)
        surface.text(sample, x, bottom - unit * 0.061, font, limit=0.93 * stride)
    if paired:
        surface.text("Sample", (right + left) / 2, 0.046 * unit, font)
    # Reserve a separate strip for the mean and sample SD so dense clouds
    # cannot obscure either the centre or the ends of the error bars.
    reserved, available = layout.reserved, layout.available
    rows = [[py(v) for v in group] for group in values]
    # At a fixed step, a row needs as many lanes as the maximum number
    # of samples within that vertical distance. Find the largest step that fits.
    lo, hi = (
        available / (2 * ceil(max(map(len, rows)) / 2)),
        min(size / 0.89, available),
    )
    lo = min(lo, hi)
    for _ in range(9):
        step = (lo + hi) / 2
        if all(_offsets(row, step, reserved)[1] * step <= available for row in rows):
            lo = step
        else:
            hi = step
    step = lo
    offsets = [_offsets(row, step, reserved) for row in rows]
    for k, ((idx, series), (points, _)) in enumerate(zip(order, offsets, strict=True)):
        center = left + stride * (idx + 0.5) + ((series - 0.5) * lane if paired else 0)
        slot = slots[idx]
        if stats:
            err = defaults("errorbar", slot)
            surface.draw("SetRGBStrokeColor", *rgb(err["line_color"]), 1)
            width, cap = layout.width, layout.cap
            m, s = stats[k]
            lo, hi = py(m - s), py(m + s)
            bar = center
            surface.segment(bar, lo, bar, hi, width)
            for y in (lo, hi):
                surface.segment(bar - cap, y, bar + cap, y, width)
            surface.segment(
                bar - cap * 1.35, py(m), bar + cap * 1.35, py(m), width * 1.5
            )
        for dx, y in points:
            surface.point(center + dx, y, 0.89 * step, series if paired else None, slot)


def _number(value):
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


def _size(aspect):
    if not _number(aspect) or aspect <= 0:
        raise ValueError("请选择有效的单图尺寸和预览样式")
    aspect = max(0.65, min(2.4, aspect))
    return round(_FULL * min(1, aspect)), round(_FULL * min(1, 1 / aspect))


def _prepare(data, style, edits, label=""):
    if style not in ("points", "mean-sd"):
        raise ValueError("请选择有效的单图尺寸和预览样式")
    if edits is None:
        edits = {}
    if not isinstance(edits, dict) or edits.keys() - {
        "legend.visible",
        "y.max",
        "s1.error_width",
        "s1.cap",
    }:
        raise ValueError("请核对单图编辑字段")
    if type(edits.get("legend.visible", True)) is not bool:
        raise ValueError("请用布尔值设置图例显隐")
    if "y.max" in edits and not _number(edits["y.max"]):
        raise ValueError("请指定有限的纵轴上限")
    for key in ("s1.error_width", "s1.cap"):
        if key in edits and (
            style != "mean-sd" or not _number(edits[key]) or edits[key] <= 0
        ):
            raise ValueError(
                "请仅为均值与样本标准差图指定正数的误差棒线宽或端帽宽度（pt）"
            )
    check(data)
    groups = data["groups"]
    names = [g["name"] for g in groups]
    values = [g["values"] for g in groups]
    heading = data["heading"]
    if (
        not 1 <= len(groups) <= 8
        or any(not 1 <= len(v) <= 100 for v in values)
        or any(not _number(v) for row in values for v in row)
    ):
        raise ValueError("请核实绘图数据中的组数、试样数和数值")
    if (
        any(
            not isinstance(s, str) or not s.isprintable() or len(s) > 256
            for s in [heading, label, *names]
        )
        or not heading
    ):
        raise ValueError("请核对绘图表的列名和组名")
    if edits.get("legend.visible") and not _paired(names):
        raise ValueError("未找到成对条件，无法显示空实点图例")
    stats = []
    if style == "mean-sd":
        if any(len(row) < 2 for row in values):
            raise ValueError("显示样本标准差时，每组至少需要两个实测值")
        stats = [(mean(row), stdev(row)) for row in values]
    return names, values, stats, edits


def axis_ticks(data, style, edits=None):
    """Actual tick positions in data units, including both limits."""
    _, values, stats, edits = _prepare(data, style, edits)
    return _axis(values, stats, edits)[0]


def axis_range(data, style, edits=None):
    ticks = axis_ticks(data, style, edits)
    return ticks[0], ticks[-1]


def error_style(data, style, aspect, edits=None):
    """Read back the widths actually drawn, including automatic fitting."""
    size = _size(aspect)
    layout = _layout(size, *_prepare(data, style, edits))
    if not layout.width:
        return {}
    scale = pt(min(size))
    return dict(line_width_pt=layout.width / scale, cap_width_pt=layout.cap * 2 / scale)


def _paint(stack, surface_type, data, style, label, aspect, edits):
    size = _size(aspect)
    names, values, stats, edits = _prepare(data, style, edits, label)
    surface = surface_type(stack, *size)
    _draw(
        surface,
        data["heading"],
        names,
        values,
        stats,
        label,
        data.get("condition"),
        data.get("sample_indices"),
        edits=edits,
    )
    return surface


def render(data: dict, style: str, label: str, aspect: float, *, edits=None) -> bytes:
    """Render a non-publishing panel preview, preserving every observation."""
    with ExitStack() as stack:
        return _paint(stack, _Surface, data, style, label, aspect, edits).png()


def render_document(data, style, label, aspect, *, edits=None, tiff=False):
    """Render one vector page and optionally rasterize that page at 300 dpi."""
    from .panelpdf import PDFSurface, tiff_300

    if type(tiff) is not bool:
        raise ValueError("请用布尔值选择是否同时生成 TIFF")
    with ExitStack() as stack:
        pdf = _paint(stack, PDFSurface, data, style, label, aspect, edits).document()
    return pdf, tiff_300(pdf) if tiff else None
