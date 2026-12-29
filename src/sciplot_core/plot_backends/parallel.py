"""Independent physical rulers. Paths and tick positions use the very same transform."""

from sciplot_core.rendering_contract.registry import ink as pen_width
from math import ceil, log10

from sciplot_core.plot_grammar.continuous import color
from sciplot_core.plot_layout.decorations import text_width_mm
from .spatial import ticks as physical_ticks


def _project(axis, limits, value):
    lo, hi = limits
    if axis["scale"] == "log":
        lo, hi, value = map(log10, (lo, hi, value))
    t = (value - lo) / (hi - lo)
    return t if axis["direction"] == "descending" else 1 - t


def _ticks(axis, limits):
    ticks = physical_ticks(axis, limits)
    if len(ticks) > 7:
        ticks = ticks[:: ceil(len(ticks) / 7)]
    return [(x, label.replace("-", "−")) for x, label in ticks]


def _overlap(lines, column, side, y, start, end, step):
    # Prefer a clear side for each tick. Only the shortened interval under the glyphs matters.
    hits = 0
    for line in lines:
        here = line[column][1]
        gradient = (line[column + side][1] - here) / step
        a, b = sorted((here + start * gradient, here + end * gradient))
        hits += a <= y + 1.5 and b >= y - 1.5
    return hits


def draw_profiles(canvas, raw, domains):
    info = canvas.info
    axes = info["axes"]
    left, top, width, height = canvas.frame
    highlights = info["highlight_samples"]
    selected = highlights or raw["x"]
    field = canvas.view.get("continuous")
    keys = highlights or ([] if field else selected)
    samples = raw["x"]
    index_by_sample = {s: i for i, s in enumerate(samples)}
    ink = {
        s: color(field, raw["color"][index_by_sample[s]]) if field else canvas.swatch(i)
        for i, s in enumerate(selected)
    }
    bottom = top + canvas.legend("sample", {s: ink[s] for s in keys})
    y0, y1 = top + 10, bottom - 10
    ticks = [_ticks(axis, domain) for axis, domain in zip(axes, domains, strict=True)]
    pad = max(10, max(text_width_mm(label, 6.5) for line in ticks for _, label in line) + 2)
    pad = max(pad, max(text_width_mm(axes[i]["name"], 7) / 2 for i in [0, -1]) + 1)
    step = (width - 2 * pad) / (len(axes) - 1)
    if y1 - y0 < 19 or step < 8:
        raise ValueError("Increase the parallel panel or select highlight_samples to fit.")
    xs = [left + pad + i * step for i in range(len(axes))]

    def ordinate(j, value):
        return y0 + (y1 - y0) * _project(axes[j], domains[j], value)

    foreground = []
    for row, s in sorted(enumerate(samples), key=lambda pair: pair[1] in ink):
        points = [(xs[j], ordinate(j, raw[a["column"]][row])) for j, a in enumerate(axes)]
        if s in ink:
            foreground.append(points)
        canvas.trace(
            "profile",
            row,
            points,
            ink=ink.get(s, "#D1D6DE"),
            width=pen_width(canvas.binding, "line.width_pt", 1.3 if highlights else 0.92)
            if s in ink
            else pen_width(canvas.binding, "guide.line_width_pt", 0.48),
        )
    axis_ink = "#485361"
    reserved = []
    index = -1
    for j, (x, axis) in enumerate(zip(xs, axes, strict=True)):
        canvas.trace(
            "ruler",
            j,
            [(x, y0), (x, y1)],
            ink=axis_ink,
            width=pen_width(canvas.binding, "axis.line_width_pt", 0.65),
            axis=True,
        )
        title = top + 1.8 if j % 2 == 0 else y1 + 4.5
        canvas.caption("quantity", j, axis["name"], x, title, role="axis_label", bold=True)
        canvas.caption(
            "unit", j, "(" + (axis["unit"] or "1") + ")", x, title + 3.5, role="axis_label"
        )
        for value, label in ticks[j]:
            index += 1
            y = ordinate(j, value)
            # Opaque backing reserves readable tick text on dense bundles of crossing lines.
            reach = text_width_mm(label, 6.5) * 0.82 + 1.85
            side = 1 if j == len(axes) - 1 else -1
            if 0 < j < len(axes) - 1:
                occupied = any(
                    abs(y - ty) < 3 and x - reach < right + 0.3 for ty, right in reserved
                )
                if occupied or _overlap(foreground, j, 1, y, 1.1, reach, step) < _overlap(
                    foreground, j, -1, y, 1.1, reach, step
                ):
                    side = 1
                    reserved.append((y, x + reach))
            x1 = x + side * 1.1
            x2 = x + side * reach
            canvas.trace(
                "tick-background",
                index,
                [(x1, y - 1.25), (x2, y - 1.25), (x2, y + 1.25), (x1, y + 1.25)],
                ink="#FFFFFF",
                fill="#FFFFFF",
                axis=True,
            )
            canvas.trace(
                "tick",
                index,
                [(x, y), (x + side * 0.9, y)],
                ink=axis_ink,
                width=pen_width(canvas.binding, "axis.major_tick_width_pt", 0.6),
                axis=True,
            )
            canvas.caption(
                "tick-value",
                index,
                label,
                x + side * 1.4,
                y,
                align="right" if side < 0 else "left",
                role="tick_label",
                size=6.5,
            )
