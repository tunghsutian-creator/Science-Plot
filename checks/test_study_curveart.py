"""Exact XY projection and Mac rendering checks, with synthetic inputs only."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import BytesIO
from itertools import product
from math import log10
import sys

from PIL import Image
import pytest

from sciplot_core.study import curveart as art


def data(names=("A",), kind="curve"):
    return dict(
        kind=kind,
        xheading="Time (s)",
        heading="Normalized stress, σ/σ₀",
        xlog=True,
        ylog=False,
        groups=[
            dict(name=name, x=[0.01, 0.1, 1, 10, 100], values=[1, 0.7, 0.2, 0.06, -0.1])
            for name in names
        ],
    )


@pytest.mark.parametrize(
    "positive,high", [(0.01, 100), (0.59, 1.63), (1, 1), (1e-7, 3e4), (1e-130, 1e140)]
)
def test_log_ticks_and_projection(positive, high):
    axis = art._axis(positive, high, True, 5)
    assert axis.lo < log10(positive) <= log10(high) < axis.hi
    assert axis.map((positive * high) ** 0.5) == pytest.approx(
        (axis.map(positive) + axis.map(high)) / 2
    )
    assert 2 <= len(axis.ticks) <= 9
    assert len({t for _, t in axis.ticks}) == len(axis.ticks)
    assert axis.ticks == sorted(axis.ticks)
    assert all(axis.lo <= x <= axis.hi for x, _ in axis.ticks)


def test_coordinates_keep_repeats_negative_values_and_input_order():
    row = dict(x=[1, 10, 10, 1, 100], values=[1, -2, 0, 0.25, 0.5])
    before = deepcopy(row)
    values = art._project(
        row, art._Axis(0, 2, True, []), art._Axis(-2, 1, False, []), (10, 50, 110, 350)
    )
    assert list(values) == pytest.approx([10, 350, 60, 50, 60, 250, 10, 275, 110, 300])
    assert row == before


@pytest.mark.parametrize("separator", [", ", " · "])
def test_factorization_needs_each_sample_at_each_level(separator):
    names = [
        a + separator + b + " weight reduction"
        for a, b in product(["R", "P"], ["20%", "40%"])
    ]
    assert art._factor(names) == (
        ["R", "P"],
        ["20%", "40%"],
        [(0, 0), (0, 1), (1, 0), (1, 1)],
    )
    assert art._factor(names[:-1]) is None
    assert art._factor(names[:-1] + names[:1]) is None
    assert art._factor([s.removesuffix(" weight reduction") for s in names]) is None


class Recorder:
    series = art._Canvas.series

    def __init__(self):
        self.paths = []
        self.symbols = []

    def path(self, coords):
        self.paths.append(coords)

    def symbol(self, x, y, *_):
        self.symbols.append((x, y))

    def stroke(self, *_):
        pass

    def draw(self, *_):
        pass


def test_sparse_and_dense_styles_do_not_alter_the_line_or_connect_scatter():
    pts = [(i / 5, i / 8) for i in range(2000)]
    coords = [v for point in pts for v in point]
    c = Recorder()
    c.series(coords, 0, 0, "scatter", 1000, [])
    assert c.symbols == pts and c.paths == []
    c = Recorder()
    c.series(coords, 0, 0, "curve", 1000, [])
    assert not c.symbols and c.paths == [coords]
    c.series(coords, 0, 0, "curve-points", 1000, [])
    assert 0 < len(c.symbols) < len(pts) and set(c.symbols) <= set(pts)
    assert c.paths == [coords, coords]
    c = Recorder()
    c.series(coords[:32], 1, 0, "curve-points", 1000, [])
    assert c.symbols == pts[:16]


@pytest.mark.parametrize(
    "field,invalid",
    [
        ("x", [0, 1, 1, 2, 3]),
        ("x", [1, 2]),
        ("x", [1e-315, 1, 2, 3, 4]),
        ("values", [True, 1, 2, 3, 4]),
        ("values", [None, 1, 2, 3, 4]),
        ("values", [float("nan"), 1, 2, 3, 4]),
        ("values", [float("inf"), 1, 2, 3, 4]),
        ("values", [10**400, 1, 2, 3, 4]),
        ("name", ""),
        ("name", "A\nB"),
    ],
)
def test_invalid_coordinates_or_titles(field, invalid):
    d = data()
    d["groups"][0][field] = invalid
    with pytest.raises(ValueError):
        art.render(d, "curve", "b", 1)


@pytest.mark.parametrize(
    "style,kind,aspect",
    [
        ("mean-sd", "curve", 1),
        ("curve", "scatter", 1),
        ("scatter", "curve", 1),
        ("curve-points", "scatter", 1),
        ("curve", "curve", float("nan")),
        ("curve", "curve", True),
        ("curve", "curve", 0.1),
        ("curve", "curve", 3),
    ],
)
def test_styles_never_implicitly_reinterpret_data(style, kind, aspect):
    with pytest.raises(ValueError):
        art.render(data(kind=kind), style, "a", aspect)


@pytest.mark.parametrize("names", [[], ["A", "A"], list("ABCDEFGHI")])
def test_group_limits(names):
    with pytest.raises(ValueError):
        art.render(data(names), "curve", "c", 1)


@pytest.mark.skipif(sys.platform != "darwin", reason="CoreText on macOS only")
@pytest.mark.parametrize("aspect", [0.65, 1.06, 2.4])
def test_concurrent_previews_support_labels_and_unit_exponents(aspect):
    cases = [
        data(
            [
                a + ", " + b + " weight reduction"
                for a, b in product(["S0", "S2", "S3", "S4"], ["30%", "60%"])
            ]
        ),
        data(["Measured", "Total fit", "Component A", "Component B", "Baseline"]),
        data(["本组", "Polymer", "Foam"], kind="scatter"),
    ]
    cases[1].update(xheading="Temperature (°C)", heading="Heat flow (W g⁻¹)")
    cases[2].update(xheading="Time (s)", heading="Velocity (µm s⁻¹)")
    original = deepcopy(cases)

    def render(style):
        return art.render(
            cases[{"curve": 0, "curve-points": 1, "scatter": 2}[style]],
            style,
            "a",
            aspect,
        )

    with ThreadPoolExecutor(max_workers=3) as pool:
        pictures = list(pool.map(render, ["curve", "curve-points", "scatter"] * 2))
    assert pictures[:3] == pictures[3:] and len(set(pictures)) == 3
    assert cases == original
    for raw in pictures[:3]:
        with Image.open(BytesIO(raw)) as image:
            assert image.format == "PNG" and image.mode == "RGB"
            assert image.size == (
                round(min(1, aspect) * 1400),
                round(min(1, 1 / aspect) * 1400),
            )
            assert image.getpixel((0, 0)) == (255, 255, 255)
            assert min(v[0] for v in image.getextrema()) < 24


def test_scatter_neighbours_in_different_series_have_a_clear_gap_and_no_jitter():
    groups = [[50, 41, 480, 211], [50, 68, 240, 330]]
    original = deepcopy(groups)
    diameter = art._diameter(groups, 1280)
    assert diameter == pytest.approx(21.6)
    assert 68 - 41 > diameter
    assert art._diameter(groups[::-1], 1280) == diameter
    assert groups == original
    assert art._diameter([[1, 1], [1, 1]], 1000) == 12
    assert art._diameter([[50, 10], [50, 350]], 1000) == 32


def test_condition_keys_and_points_share_slots_across_reversed_grids():
    slots = {"A": 0, "B": 1, "C": 2}
    d = data(["50% weight reduction", "33% weight reduction"], kind="scatter")
    d["sample_indices"] = slots
    for g, labels in zip(d["groups"], ["CBA", "ABC"], strict=True):
        g.update(labels=list(labels), x=[1, 2, 3], values=[2, 3, 4])
    rows, _, marks = art._keys(d, 1400, 1300)
    assert [key[0] for key in rows[0]] == list(slots)
    assert rows[1] == [
        ("33% weight reduction", None, 0),
        ("50% weight reduction", None, 1),
    ]
    assert marks == {0: [(2, 1), (1, 1), (0, 1)], 1: [(0, 0), (1, 0), (2, 0)]}
    mixed = dict(
        d,
        groups=[
            dict(name="Bulk polymer", labels=["C"], values=[5]),
            dict(
                name="This work",
                labels=["C (50%)", "B (33%)", "C (33%)", "B (50%)"],
                values=[1, 2, 3, 4],
            ),
        ],
    )
    rows, order, marks = art._keys(mixed, 1400, 1300)
    assert order[0][0] not in (1, 2)
    assert marks == {1: [(2, 1), (1, 0), (2, 0), (1, 1)]}
    assert rows[-1] == [("Bulk polymer", *order[0])]
    lines = data(
        [s + ", " + v + "% weight reduction" for s in "CB" for v in ("50", "33")]
    )
    lines["sample_indices"] = slots
    assert art._keys(lines, 1400, 1300)[1] == [(2, 1), (2, 0), (1, 1), (1, 0)]
