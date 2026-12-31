"""Pure style values shared by semantic contracts and native style validation."""

import math
import re
from typing import Any


def luminance(rgb):
    """Relative luminance of sRGB channels in [0, 255], including composited colors."""

    def linear(c):
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return sum(w * linear(c) for w, c in zip((0.2126, 0.7152, 0.0722), rgb, strict=True))


# Accepted native patterns are persisted in the document schema. A plotting
# preset may choose a sequence without changing the readable vocabulary.
DEFAULT_LINE_STYLE_SEQUENCE = (
    "solid",
    "dashed",
    "dotted",
    "dash-dot",
    "dash-dot-dot",
    "dashed-fine",
    "dotted-fine",
)


_LINE_STYLE_ALIASES = {"dash": "dashed", "dot": "dotted", "dashdot": "dash-dot"}
LINE_STYLE_VALUES = (*DEFAULT_LINE_STYLE_SEQUENCE, *_LINE_STYLE_ALIASES)


def normalize_line_style(value: Any) -> str:
    """Use the existing visible native patterns, retaining historical IR aliases."""
    if not isinstance(value, str):
        raise ValueError("Use a visible line_style such as solid, dashed, dotted or dashdot.")
    pattern = _LINE_STYLE_ALIASES.get(value, value)
    if pattern not in DEFAULT_LINE_STYLE_SEQUENCE:
        raise ValueError("Use a visible line_style such as solid, dashed, dotted or dashdot.")
    return pattern


def marker_transparency(opacity: float) -> int:
    """Convert semantic marker opacity to the native percentage setting."""
    return round((1 - opacity) * 100)


_PHYSICAL_SIZE = re.compile(r"\s*(\d+(?:\.\d*)?|\.\d+)\s*(pt|mm|cm|in|inch)\s*")


def normalize_physical_size(value: Any) -> str:
    """Remove accepted whitespace only; retain the exact numeric lexeme and unit."""
    match = _PHYSICAL_SIZE.fullmatch(str(value))
    if match is None or not 0 < float(match[1]) < math.inf:
        raise ValueError("Use a positive physical size with pt, mm, cm, in or inch, such as 0.7pt.")
    return match[1] + match[2]


def physical_size_points(value: str) -> float:
    """Resolve a validated physical size with the existing exact unit factors."""
    normalized = normalize_physical_size(value)
    match = re.fullmatch(r"([0-9.]+)(pt|mm|cm|in|inch)", normalized)
    assert match is not None
    return (
        float(match[1])
        * {"pt": 1, "mm": 72 / 25.4, "cm": 72 / 2.54, "in": 72, "inch": 72}[match[2]]
    )


def error_contrast(background, bar, ink, minimum):
    """Contrast after native fill opacity quantization, against both face and paper."""

    def rgb(color):
        return bytes.fromhex(color[1:])[:3]

    page = rgb(background)
    opacity = 1 - round(100 * (1 - bar["fill_opacity"])) / 100
    face = 0.05 + luminance(
        [a * opacity + b * (1 - opacity) for a, b in zip(rgb(bar["fill_color"]), page, strict=True)]
    )
    pen = 0.05 + luminance(rgb(ink))
    paper = 0.05 + luminance(page)
    ratio = max(face, pen) / min(face, pen)
    return dict(
        face_ratio=ratio,
        paper_ratio=max(paper, pen) / min(paper, pen),
        minimum=minimum,
        reverse=bool(opacity and ratio < minimum and 1.05 / face >= minimum),
    )
