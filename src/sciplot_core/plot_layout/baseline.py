"""Place complete labels above measured spectral baselines in page millimetres."""

from math import atan2
from itertools import pairwise

from sciplot_core.foundation.rectangle_geometry import clip_segment, rectangle_distance
from .decorations import PT_MM
from .direct_labels import _text_width

FONT_PT = 6
GAP_MM = 1.1
EDGE_MM = 0.4


def _slice(segments, lo, hi, height):
    """Include crossings of the window between samples, never bridge a gap."""
    for a, b in segments:
        if max(a[0], b[0]) < lo or min(a[0], b[0]) > hi:
            continue
        if part := clip_segment(a, b, [lo, 0, hi, height]):
            yield part


def _variation(parts):
    slopes = [atan2(b[1] - a[1], abs(b[0] - a[0])) for a, b in parts if a != b]
    return sum(abs(b[1] - a[1]) for a, b in parts) + PT_MM * sum(
        abs(b - a) for a, b in pairwise(slopes)
    )


def anchors(traces, width, height):
    """Return bottom-centre anchors or None to use one compact key for the view."""
    placed = []
    for text, radius, segments in traces:
        if not text.strip() or "\n" in text:
            return None
        half = _text_width(text, FONT_PT) / 2 + EDGE_MM
        choices = []
        for low, high in ((0.78, 0.95), (0.05, 0.22)):
            window = list(_slice(segments, width * low, width * high, height))
            if not window:
                continue
            energy = _variation(window)
            for pos in (0.5, 0.25, 0.75, 0, 1):
                x = width * (low + pos * (high - low))
                if x - half < EDGE_MM or x + half > width - EDGE_MM:
                    continue
                if not any(min(a[0], b[0]) <= x <= max(a[0], b[0]) for a, b in window):
                    continue
                part = list(_slice(segments, x - half, x + half, height))
                bottom = min(min(a[1], b[1]) for a, b in part) - radius - GAP_MM
                box = [x - half, bottom - FONT_PT * PT_MM * 1.2, x + half, bottom]
                if box[1] < EDGE_MM or any(
                    rectangle_distance(box, other) < EDGE_MM for other in placed
                ):
                    continue
                if any(_collides(box, stroke, lines, height) for _, stroke, lines in traces):
                    continue
                choices.append((energy + _variation(part), abs(pos - 0.5), box))
        if not choices:
            return None
        placed.append(min(choices, key=lambda c: (round(c[0], 6), c[1]))[-1])
    return [((b[0] + b[2]) / 2, b[3]) for b in placed]


def _collides(box, radius, segments, height):
    pad = radius + EDGE_MM
    return any(
        min(a[1], b[1]) <= box[3] + pad and max(a[1], b[1]) >= box[1] - pad
        for a, b in _slice(segments, box[0] - pad, box[2] + pad, height)
    )
