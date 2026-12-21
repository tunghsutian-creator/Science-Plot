"""Local contribution to the native raster, not a claim about individual data rows.

Replay the same ordered records, once without the specified widget paths.
One changed 8-bit channel in the requested region is measurable. Identical
ink over identical ink can therefore count as covered, regardless of z order.
"""

from collections import defaultdict
from math import ceil, floor, isfinite


class Ink:
    """Read-only probes of a completed, unscaled Veusz PaintHelper."""

    def __init__(self, helper, nodes, dpi):
        self._px = dpi / 25.4
        self._page = helper.pagesize
        self._paths = defaultdict(set)
        self._records = []
        if helper.rootstate is None or helper.scaling != 1:
            return
        # Same preorder as PaintHelper._renderState. Bound replay cost before
        # painting even a small tile: each XY record can contain many paths.
        remaining = 50_000
        stack = [helper.rootstate]
        while stack:
            state = stack.pop()
            count = getattr(state.record, "drawItemCount", None)
            if count is None or len(self._records) >= 4096:
                return
            remaining -= count()
            if remaining < 0:
                return
            self._records.append((state.widget.path, state.record))
            stack.extend(reversed(state.children))
        live = {path for path, _ in self._records}
        for node in nodes:
            if "semantic_id" in node and node["path"] in live:
                self._paths[node["semantic_id"]].add(node["path"])

    def probe(self, mark_id, box_mm, *, paths=None):
        """Test [left, top, width, height] mm on the page, with Y downward."""
        try:
            selected = self._paths.get(mark_id, set())
            if paths is not None:
                selected = selected.intersection(paths)
            if not selected:
                return "unknown"
            x, y, w, h = (v * self._px for v in box_mm)
            if not all(map(isfinite, (x, y, w, h))) or w <= 0 or h <= 0:
                return "unknown"
            limits = max(x, 0), max(y, 0), min(x + w, self._page[0]), min(y + h, self._page[1])
            return self._compare(selected, limits)
        except (RuntimeError, ValueError, TypeError, OverflowError):
            return "unknown"

    def _compare(self, selected, limits):
        from PyQt6.QtGui import QImage, QPainter

        # 4x sampling (600 dpi at the standard QA resolution). QPainter's
        # integer window includes a fringe: compare only pixel centers in the
        # actual box. A world translation would be overwritten during replay.
        left, top, right, bottom = limits
        x, y = floor(left), floor(top)
        w, h = ceil(right) - x, ceil(bottom) - y
        a, b, c, d = (ceil(v * 4 - 0.5) for v in limits)
        if c <= a or d <= b or 16 * w * h > 512 * 512:
            return "unknown"

        def replay(only=None):
            tile = QImage(w * 4, h * 4, QImage.Format.Format_ARGB32_Premultiplied)
            tile.fill(0 if only else 0xFFFFFFFF)
            painter = QPainter(tile)
            if not painter.isActive():
                raise RuntimeError("Cannot replay native paint records.")
            try:
                painter.setRenderHints(
                    QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                )
                painter.setWindow(x, y, w, h)
                for path, record in self._records:
                    if only is None or (path in selected) == only:
                        painter.save()
                        record.play(painter)
                        painter.restore()
            finally:
                painter.end()
            return tile.copy(a - x * 4, b - y * 4, c - a, d - b)

        if replay() != replay(only=False):
            return "visible"
        isolated = replay(only=True)
        blank = QImage(isolated.size(), isolated.format())
        blank.fill(0)
        return "empty" if isolated == blank else "covered"
