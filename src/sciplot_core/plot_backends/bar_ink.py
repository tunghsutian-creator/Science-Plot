"""Bar ink at the final physical size. No change to a measurement or error extent."""

from sciplot_core.plot_grammar.mark_geometry import (
    fraction,
    error_caps,
    coordinates,
    mark_data_geometry,
)
from sciplot_core.style_values import luminance
from sciplot_core.plot_layout.decorations import PT_MM
from sciplot_core.rendering_contract.registry import capabilities, render_value


def _base(value, scale):
    return scale["domain"][0] if scale["transform"] == "log" and value <= 0 else value


def thin_face(points, mark, sx, sy, frame):
    """For a sub-pen rectangle the inward border occupies its entire area."""
    (x, y), _, (u, v), _ = points
    width = abs(fraction(x, sx) - fraction(u, sx)) * frame[2]
    height = abs(fraction(_base(y, sy), sy) - fraction(v, sy)) * frame[3]
    style = mark["style"]
    if min(width, height) > style["border_width_pt"] * PT_MM:
        return mark, {}
    return dict(mark, style=dict(style, border_width_pt=0)), {
        "Line/hide": True,
        "Fill/color": style["border_color"],
        "Fill/transparency": 0,
        "Fill/hide": not (width and height),
    }


def contrasting_ink(ir, bar, error):
    """Detect dark-on-dark after compositing the actual bar fill on the page."""
    style = bar["style"]
    opacity = style["fill_opacity"]

    def rgb(color):
        return bytes.fromhex(color[1:])[:3]

    background = rgb(ir["figure"]["background_color"])
    face = 0.05 + luminance(
        [
            a * opacity + b * (1 - opacity)
            for a, b in zip(rgb(style["fill_color"]), background, strict=True)
        ]
    )
    ink = 0.05 + luminance(rgb(error["style"]["line_color"]))
    ratio = render_value("bar.minimum_contrast", ir["rendering_contract"])
    return opacity and max(face, ink) < ratio * min(face, ink) and 1.05 > ratio * face


def audit_bars(ir, report):
    if not capabilities(ir.get("rendering_contract")).ink_aware:
        return
    scales = {s["id"]: s for s in ir["scales"]}
    frames = {p["view_id"]: p["plot_mm"] for p in ir["layout"]["panels"]}
    for view in ir["views"]:
        for layer in view["layers"]:
            marks = {m["type"]: m for m in layer["marks"]}
            if not layer.get("visible", True) or "bar" not in marks:
                continue
            bar, error = marks["bar"], marks.get("errorbar")
            sx, sy = (scales[layer[d + "_scale"]] for d in "xy")
            if bar["style"]["border_width_pt"]:
                for item in mark_data_geometry(coordinates(ir, layer), bar):
                    _, face = thin_face(item.points, bar, sx, sy, frames[view["id"]])
                    if face and not face["Fill/hide"]:
                        report["soft"].append(
                            dict(
                                code="sub_stroke_bar",
                                semantic_id=bar["id"],
                                remedy="Bar below stroke width. Inspect its numerical value.",
                            )
                        )
                        break
            if (
                error
                and not error.get("auto_contrast")
                and contrasting_ink(ir, bar, error)
            ):
                report["soft"].append(
                    dict(
                        code="low_errorbar_contrast",
                        semantic_id=error["id"],
                        remedy="Explicit error color retained. Choose a contrasting bar fill.",
                    )
                )


def clipped_strokes(data, bar, mark, sx, sy, frame):
    """Keep the three exact native strokes. Repaint only their intersection with the bar."""
    _, _, width, height = frame
    half = mark["style"]["line_width_pt"] * PT_MM / 2
    base = fraction(_base(bar["baseline"], sy), sy)
    result = []
    for x, y, low, high in zip(
        *(data[k] for k in ("x", "y", "y_low", "y_high")), strict=True
    ):
        if None in (x, y, low, high):
            continue
        cx, top = fraction(x, sx), fraction(y, sy)
        a, b = fraction(low, sy), fraction(high, sy)
        left, right = sorted(
            fraction(x + sign * bar["width_data"] / 2, sx) for sign in (-1, 1)
        )
        bottom, upper = sorted((base, top))
        caps = error_caps(((cx, a), (cx, b)), mark["style"]["cap_width_pt"], width)

        def clip(x1, y1, x2, y2, left=left, right=right, bottom=bottom, upper=upper):
            x_left, r = max(left, x1), min(right, x2)
            d, u = max(bottom, y1), min(upper, y2)
            if x_left < r and d < u:
                result.append(
                    {
                        "positioning": "relative",
                        "xPos": [x_left, r, r, x_left],
                        "yPos": [d, d, u, u],
                        "Fill/color": "#ffffff",
                    }
                )

        # Veusz paints the first sibling last. Caps keep their measured centers,
        # even if the interval is shorter than one stroke or crosses the baseline.
        clip(cx - half / width, min(a, b), cx + half / width, max(a, b))
        for (x_left, t), (r, _) in caps:
            clip(x_left, t - half / height, r, t + half / height)
        result.append(dict(xPos=[x], yPos=[low], xPos2=[x], yPos2=[high]))
        result.extend(
            dict(positioning="relative", xPos=[x_left], yPos=[t], xPos2=[r], yPos2=[t])
            for (x_left, t), (r, _) in caps
        )
    return result
