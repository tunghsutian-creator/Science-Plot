"""Point placement, sample SD, and the shipping Mac bitmap path."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from itertools import combinations
from math import isfinite
import sys

from PIL import Image
import pytest

from sciplot_core.study import panelart as art


def table(groups=(("E4", [-4, 1, 1, 3, 5]),)):
    return {
        "heading": "Specific tensile toughness (J g⁻¹)",
        "groups": [{"name": name, "values": values} for name, values in groups],
    }


class Canvas:
    size = (1400, 1302)

    def __init__(self):
        self.segments = []
        self.points = []
        self.labels = []

    def segment(self, *s):
        self.segments.append(s)

    def point(self, *p):
        self.points.append(p)

    def text(self, text, *_, **__):
        self.labels.append(text)

    def draw(self, *_):
        pass


def test_complete_grid_preserves_associations_and_lanes():
    names = [f"E{i} · {r}%" for r in (33, 50) for i in [0, 2, 3, 4]]
    assert art._paired(names) == (
        ["E0", "E2", "E3", "E4"],
        ["33%", "50%"],
        [(i, r) for r in [0, 1] for i in range(4)],
    )
    assert art._paired(names[:-1]) is None
    assert art._paired(names[:-1] + names[:1]) is None
    assert art._paired(["A · B · C", "A · B · D"]) is None
    for stats in (False, True):
        rows = [[2 + group + k / 10 for k in range(5)] for group in range(8)]
        c = Canvas()
        art._draw(
            c,
            "Response (J g⁻¹)",
            names,
            rows,
            [(art.mean(r), art.stdev(r)) for r in rows] if stats else [],
            "c",
        )
        assert c.labels[-7:-1] == ["33%", "50%", "E0", "E2", "E3", "E4"]
        marks = c.points[2:]  # omit legend swatches
        assert len(marks) == 40
        assert {m[3] for m in marks[:20]} == {0}
        assert {m[3] for m in marks[20:]} == {1}
        assert min(p[2] for p in marks) * 300 / 1400 > 3.5
        for a, b in combinations(marks, 2):
            assert max(abs(a[0] - b[0]), abs(a[1] - b[1])) > a[2]
        if stats:
            bars = [s[0] for s in c.segments if s[0] == s[2] and s[1] < s[3]]
            assert len(bars) == 8
            for i, (x, *_) in enumerate(marks):
                assert min(range(8), key=lambda k, x=x: abs(x - bars[k])) == i // 5


def test_y_coordinates_and_sd_are_not_jittered(monkeypatch):
    c = Canvas()
    c.png = lambda: b"preview"
    monkeypatch.setattr(art, "_Surface", lambda *_: c)
    assert art.render(table([("A", [-2, 0, 2])]), "mean-sd", "d", 1.075) == b"preview"
    assert "Specific tensile toughness (J g⁻¹)" in c.labels and "d" in c.labels
    low, mid, high = [p[1] for p in c.points]
    assert low < mid < high and mid == pytest.approx((low + high) / 2)
    # mean 0, sample SD 2, so the caps must touch the heights of the extrema.
    vertical = [s for s in c.segments if s[0] == s[2] and s[1] < s[3]]
    assert len(vertical) == 1
    assert (vertical[0][1], vertical[0][3]) == pytest.approx((low, high))
    assert c.segments[-1][1] == pytest.approx(mid)


@pytest.mark.parametrize("reserved", [0, 7])
def test_identical_values_have_distinct_positions(reserved):
    row = [-8.5] * 100
    points, n = art._offsets(row, 3, reserved)
    assert n == 100 and len(set(points)) == 100
    assert all(y == -8.5 and abs(x) >= reserved for x, y in points)


@pytest.mark.parametrize(
    "lo,hi", [(0, 0), (-1, -1), (-1e-19, 2e-19), (-3.4, 12.7), (30, 31)]
)
def test_ticks_leave_room_for_the_observations(lo, hi):
    t = art._ticks(lo, hi)
    assert t[0] < lo <= hi < t[-1]
    assert 2 <= len(t) <= 12 and all(map(isfinite, t))


@pytest.mark.parametrize(
    "values,style,aspect",
    [
        ([1], "mean-sd", 1),
        ([None], "points", 1),
        ([True], "points", 1),
        ([float("nan")], "points", 1),
        ([float("inf")], "points", 1),
        ([1, 2], "invent", 1),
        ([1, 2], "points", float("inf")),
        ([], "points", 1),
        ([1] * 101, "points", 1),
        ([1], "points", 0),
    ],
)
def test_reject_invalid_requests(values, style, aspect):
    with pytest.raises(ValueError):
        art.render(table([("a", values)]), style, "a", aspect)


@pytest.mark.skipif(sys.platform != "darwin", reason="uses macOS CoreText")
def test_parallel_memory_pngs():
    # Mac bundle lacks the optional Pillow FreeType module.
    data = table([("开模 4 mm", [-2, -1, 4, 4, 5])])

    def render(style):
        return art.render(data, style, "c", 1.075)

    with ThreadPoolExecutor(max_workers=3) as pool:
        bitmaps = list(pool.map(render, ["points", "mean-sd"] * 3))
    assert bitmaps[0] != bitmaps[1] and bitmaps[:2] * 3 == bitmaps
    for bitmap in bitmaps[:2]:
        with Image.open(BytesIO(bitmap)) as img:
            assert img.format == "PNG" and img.mode == "RGB"
            assert img.size == (1400, 1302)
            assert img.getpixel((0, 0)) == (255, 255, 255)
            assert min(c[0] for c in img.getextrema()) < 24


def test_legend_does_not_guess_the_meaning_of_percentages():
    for heading in (None, "Condition", "Weight reduction"):
        c = Canvas()
        art._draw(
            c,
            "Stress (MPa)",
            ["A · 33%", "A · 50%"],
            [[1, 2], [3, 5]],
            [],
            "c",
            heading,
        )
        assert ("Weight reduction" in c.labels) == (heading == "Weight reduction")
