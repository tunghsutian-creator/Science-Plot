"""Transform finite line runs only at the display boundary."""

from itertools import pairwise
from sciplot_core.rendering_contract import contract_value


def configure(mark, options, binding):
    mode = options.get("interpolation", "linear")
    if mode not in ("linear", "step-post", "step-pre", "step-mid"):
        raise ValueError("Use linear, step-post, step-pre or step-mid interpolation.")
    if mode != "linear":
        mark["interpolation"] = mode
    fill = options.get("area_fill", False)
    if type(fill) is bool:
        fill = dict(enabled=fill)
    if (
        not isinstance(fill, dict)
        or fill.keys() - {"enabled", "opacity", "baseline"}
        or type(fill.get("enabled", True)) is not bool
    ):
        raise ValueError("Use boolean area_fill or enabled, baseline and opacity.")
    if not fill.get("enabled", True):
        return
    base = fill.get("baseline", "axis_min")
    opacity = fill.get("opacity", 0.18)
    if type(base) is bool or base not in (0, "axis_min"):
        raise ValueError("Use baseline 0 or axis_min.")
    if type(opacity) not in (float, int) or not 0 <= opacity <= contract_value(
        "fill.maximum_opacity", binding
    ):
        raise ValueError("area_fill opacity exceeds the paper limit.")
    if opacity:
        mark["area_fill"] = dict(baseline=base, opacity=opacity)


def step(points, mode):
    if mode == "linear":
        return points
    result = [points[0]]
    for (x, y), (u, v) in pairwise(points):
        if mode == "step-post":
            result.append((u, y))
        elif mode == "step-pre":
            result.append((x, v))
        else:
            mid = (x + u) / 2
            result.extend(((mid, y), (mid, v)))
        result.append((u, v))
    return tuple(result)


def geometry(data, mark, display, minimum):
    from .mark_geometry import Geometry, mark_data_geometry

    raw = {k: v for k, v in mark.items() if k not in ("area_fill", "interpolation")}
    lines = []
    faces = []
    for run in mark_data_geometry(data, raw, display=display):
        points = step(run.points, mark.get("interpolation", "linear"))
        lines.append(Geometry("path", points, mark["id"]))
        if fill := mark.get("area_fill"):
            base = fill["baseline"]
            if base == "axis_min":
                base = minimum
            if base is not None:
                ring = (*points, (points[-1][0], base), (points[0][0], base))
                faces.append(Geometry("polygon", ring, mark["id"]))
    return lines + faces
