"""Choose marker spacing once when authoring a continuous point-line.

The native line and its source retain every measurement. Only the symbol
stride is recorded, so a saved plot never needs the current spacing policy.
"""
from collections.abc import Iterable
from math import ceil, isfinite, log10
from typing import Any


def marker_stride(xs: Iterable[Any], *, low: float, high: float, scale: str,
                  width_mm: float, size_pt: float, stroke_pt: float, layer: int = 0) -> int:
    """Space dense markers along the occupied part of the printed x axis."""
    left, right, count = high, low, 0
    for raw in xs:
        if raw is None:
            continue
        x = float(raw)
        if isfinite(x) and low <= x <= high:
            left, right, count = min(left, x), max(right, x), count + 1
    if count < 3 or right <= left or width_mm <= 0:
        return 1
    if scale == "log":
        left, right, low, high = map(log10, (left, right, low, high))
    pitch = width_mm * (right - left) / (high - low) / (count - 1)
    diameter = (2 * size_pt + stroke_pt) * 25.4 / 72
    # Keep sparse experimental series intact. For crowded sweeps leave
    # one symbol's width of line visible between successive symbols.
    if pitch >= 1.1 * diameter:
        return 1
    if pitch <= 0:
        return 1
    stride = min(count - 1, ceil(2 * diameter / pitch))
    # Offset alternate crowded traces by half a symbol interval at the
    # far end. Native XY supports an integer stride but no phase parameter.
    if layer % 2:
        stride += round(.5 * stride**2 / (count - 1))
    return min(count - 1, stride)


def space_curve_markers(series: list[dict[str, Any]], axis: dict[str, Any], width_mm: float) -> None:
    """Freeze the same stride in the native encoding and its flat projection."""
    for index, item in enumerate(series):
        encoding = item["encoding"]
        marker = encoding["marker"]
        if (item["presentation_kind"] != "curve" or not encoding["line"]["visible"]
                or marker["shape"] == "none" or item.get("error_values")):
            continue
        marker["thin_factor"] = item["marker_thin_factor"] = marker_stride(
            item["x_values"], low=axis["min"], high=axis["max"], scale=axis["scale"],
            width_mm=width_mm, layer=index, size_pt=marker["size_pt"], stroke_pt=marker["line_width_pt"],
        )
