"""Physical distances shared by domain preflight and final native key QA."""

from math import hypot
import numpy as np


class Clearance:
    def __init__(self, frame, physical, axis, edge, gap, segments, obstacles=(), areas=()):
        self.frame, self.physical = frame, physical
        self.axis, self.edge, self.gap = axis, edge, gap
        self.areas = areas
        if areas:
            from itertools import pairwise

            segments = list(segments)
            for rings, radius in areas:
                for ring in rings:
                    segments.extend((*a, *b, radius) for a, b in pairwise((*ring, ring[0])))
        self.segments = np.asarray(segments, dtype=float).reshape(-1, 5).T
        self.obstacles = np.array(obstacles, dtype=float).reshape(-1, 5).T

    def gaps(self, rect, cells=()):
        if cells:
            x, y, _, _ = rect
            return self.gaps(rect)[0], min(
                self.gaps((x + a, y + b, w, h))[1] for a, b, w, h in cells
            )
        x, y, w, h = rect
        a, b, u, v, r = self.obstacles
        dx = np.maximum(0, np.maximum(a - x - w, x - u))
        dy = np.maximum(0, np.maximum(b - y - h, y - v))
        data = float((np.hypot(dx, dy) - r).min(initial=1e6))
        if self.segments.size:
            # Exact segment distance: orthogonal projections of the four corners,
            # endpoints and intersections. No interpolation or vertex sampling.
            a, b, u, v, r = self.segments
            dx, dy = u - a, v - b
            d2 = np.maximum(1e-30, dx * dx + dy * dy)
            s = np.minimum.reduce(
                [
                    np.hypot(
                        np.maximum(0, np.maximum(x - i, i - x - w)),
                        np.maximum(0, np.maximum(y - j, j - y - h)),
                    )
                    for i, j in ((a, b), (u, v))
                ]
            )
            for i in (x, x + w):
                for j in (y, y + h):
                    k = np.clip(((i - a) * dx + (j - b) * dy) / d2, 0, 1)
                    s = np.minimum(s, np.hypot(a + dx * k - i, b + dy * k - j))
            # Separating axes of a segment and an axis-aligned rectangle.
            hit = (
                (np.minimum(a, u) <= x + w)
                & (np.maximum(a, u) >= x)
                & (np.minimum(b, v) <= y + h)
                & (np.maximum(b, v) >= y)
                & (
                    abs((x + w / 2 - a) * dy - (y + h / 2 - b) * dx)
                    <= (w * abs(dy) + h * abs(dx)) / 2
                )
            )
            data = min(data, float((np.where(hit, 0, s) - r).min()))
        if self.areas and data > 0:
            from sciplot_core.plot_grammar.mark_geometry import _in_polygon

            for rings, radius in self.areas:
                if sum(_in_polygon((x, y), ring) for ring in rings) % 2:
                    data = min(data, -radius)
        left, t, width, height = self.frame
        axis = min(x - left, left + width - x - w, y - t, t + height - y - h) - self.axis
        return axis, data

    def placement_gaps(self, rect, cells, avoid):
        x, y, width, height = rect
        edge, gap = self.gaps(rect, cells)
        for a, b, u, v in avoid:
            gap = min(
                gap,
                hypot(
                    max(a - x - width, x - a - u, 0),
                    max(b - y - height, y - b - v, 0),
                ),
            )
        return edge, gap

    def place(self, width, height, preferred, *, avoid=(), fixed=False, cells=()):
        origin, t, w, h = self.frame
        pad = self.edge + self.axis + (self.physical["key_pad_mm"] if self.physical else 0.18)
        left, top = origin + pad, t + pad
        right, bottom = origin + w - pad - width, t + h - pad - height
        corners = {
            "top-right": (right, top),
            "top-left": (left, top),
            "bottom-left": (left, bottom),
            "bottom-right": (right, bottom),
        }
        if preferred == "top-center":
            corners[preferred] = ((left + right) / 2, top)
        candidates = [corners[preferred]]
        if not fixed:
            candidates.extend(corners.values())
            for j in range(1, 12):
                f = j / 12
                candidates.extend((x, top + (bottom - top) * f) for x in (left, right))
                candidates.extend((left + (right - left) * f, y) for y in (top, bottom))
        best = None
        for x, y in candidates:
            rect = [x, y, width, height]
            edge, gap = self.placement_gaps(rect, cells, avoid)
            score = min(edge - self.edge, gap - self.gap)
            if score >= 0.06:
                return rect
            if best is None or score > best[0]:
                best = score, rect
        return best[1]
