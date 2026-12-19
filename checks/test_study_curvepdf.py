"""Read back the vector paths, with no dependency on local study files."""

from copy import deepcopy
from io import BytesIO
import sys

from PIL import Image, ImageChops
import pytest

from sciplot_core.study import curveart as art


def table(style="curve", ys=(0.1, 2, 0.6, 4, 8), log=True):
    return dict(
        kind="scatter" if style == "scatter" else "curve",
        xheading="Time (s)",
        heading="Stress (Pa)",
        xlog=False,
        ylog=log,
        groups=[dict(name="Material", x=[1, 4, 4, 3, 5], values=list(ys))],
        sample_indices={"Material": 2},
    )


@pytest.mark.parametrize(
    "ys, log, upper",
    [
        ([-8, -6, -4, -2, -1], False, -0.75),
        ([0, 1, 2, 3, 4], False, 4),
        ([1] * 5, True, 1.5),
        ([1, 1.1, 1.2, 1.5, 2], True, 2.6),
        ([1, 1.1, 1.2, 1.5, 2], True, 1e6),
        ([1e-8, 1e-5, 1, 1e2, 1e5], True, 230000),
    ],
)
def test_limits_are_exact_and_reversible_in_data_units(ys, log, upper):
    args = (table(ys=ys, log=log), "curve", "b", 1.1)
    x, y = art.axes(*args)
    assert art.axes(*args, edits={"legend.visible": False}) == (x, y)
    x2, y2 = art.axes(*args, edits={"y.max": upper})
    assert x2 == x and y2.domain == (y.domain[0], upper)
    assert y2.map(upper) == 1 and all(0 <= y2.map(v) <= 1 for v in ys)
    assert y2.tick_values == sorted(set(y2.tick_values))
    assert y2.tick_values[-1] == upper
    assert art.axes(*args, edits={"y.max": y.domain[1]}) == (x, y)
    with pytest.raises(ValueError, match="裁切"):
        art.axes(*args, edits={"y.max": max(ys) - 0.01})


@pytest.mark.parametrize(
    "edits",
    [
        {"y.max": None},
        {"y.max": True},
        {"y.max": 0},
        {"y.max": float("inf")},
        {"y.max": float("nan")},
        {"y.max": 10**400},
        {"s1.cap": 4},
        {"legend.visible": 1},
        [],
    ],
)
def test_shared_validation_before_native_drawing(edits):
    for call in (art.axes, art.render, art.render_document):
        with pytest.raises(ValueError):
            call(table(), "curve", "c", 1, edits=edits)


@pytest.mark.skipif(sys.platform != "darwin", reason="Core Graphics and CoreText")
@pytest.mark.parametrize("style", ["curve", "curve-points", "scatter"])
def test_page_and_bitmap_retain_the_series_when_legend_hidden(style):
    fitz = pytest.importorskip("pymupdf")
    data = table(style)
    before = deepcopy(data)
    args = data, style, "c", 1.1
    edits = {"y.max": 16, "legend.visible": False}
    x, y = art.axes(*args, edits=edits)
    png = art.render(*args, edits=edits)
    visible = art.render(*args, edits={"y.max": 16})
    with Image.open(BytesIO(png)) as a, Image.open(BytesIO(visible)) as b:
        difference = ImageChops.difference(a, b).getbbox()
        assert difference and difference[3] < a.height * 0.12
    original = art.render(*args)
    assert original == art.render(*args, edits={"y.max": art.axes(*args)[1].domain[1]})
    assert art.render_document(*args)[1] is None
    pdf, tiff = art.render_document(*args, edits=edits, tiff=True)
    assert before == data
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        assert len(doc) == 1
        page = doc[0]
        text = page.get_text()
        assert data["heading"] in text and data["xheading"] in text
        assert "Material" not in text and not page.get_image_info()
        paths = page.get_drawings()
        lines = [p["items"] for p in paths if p["type"] == "s" and len(p["items"]) > 1]
        dots = [p["rect"] for p in paths if p["type"] == "fs"]
        assert len(lines) == (0 if style == "scatter" else 1)
        assert len(dots) == (0 if style == "curve" else 5)
        vertical, horizontal = paths[1]["rect"], paths[2]["rect"]
        group = data["groups"][0]
        expected = [
            (
                vertical.x0 + (horizontal.x1 - vertical.x0) * x.map(a),
                vertical.y1 - vertical.height * y.map(b),
            )
            for a, b in zip(group["x"], group["values"], strict=True)
        ]
        if lines:
            # Include the repeated abscissa and the turn back towards x=3.
            observed = [lines[0][0][1]] + [p[2] for p in lines[0]]
            for point, pair in zip(observed, expected, strict=True):
                assert tuple(point) == pytest.approx(pair, abs=1e-4)
        for i, r in enumerate(dots):
            assert ((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) == pytest.approx(
                expected[i], abs=1e-4
            )
        with Image.open(BytesIO(tiff)) as img:
            assert img.format == "TIFF" and img.info["dpi"] == (300, 300)
            assert img.size == tuple(
                round(n * 300 / 72) for n in (page.rect.width, page.rect.height)
            )
            assert img.getextrema()[0][0] < 50


@pytest.mark.skipif(sys.platform != "darwin", reason="Core Graphics and CoreText")
def test_hidden_scatter_legend_preserves_reversed_sample_and_condition_order():
    fitz = pytest.importorskip("pymupdf")
    data = table("scatter")
    data["sample_indices"] = {"A": 0, "B": 1, "C": 2}
    data["groups"] = [
        dict(
            name=f"{level}% weight reduction",
            labels=list(names),
            x=[1, 2, 3],
            values=[v, 2 * v, 4 * v],
        )
        for level, names, v in [(50, "CBA", 1), (33, "ABC", 3)]
    ]

    def points(visible):
        pdf, _ = art.render_document(
            data, "scatter", "c", 1.1, edits={"legend.visible": visible}
        )
        with fitz.open(stream=pdf, filetype="pdf") as doc:
            marks = [p for p in doc[0].get_drawings() if p["type"] == "fs"][-6:]
            return [(p["rect"], p["color"], p["fill"]) for p in marks]

    shown = points(True)
    assert shown == points(False) and len(shown) == 6
    colors = [p[1] for p in shown]
    assert len(set(colors)) == 3 and colors[:3] == colors[3:][::-1]
    assert all((p[2] == (1, 1, 1)) == (i >= 3) for i, p in enumerate(shown))
