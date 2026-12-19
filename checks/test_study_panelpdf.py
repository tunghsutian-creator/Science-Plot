"""One study drawing drives the screen preview, vector page and print bitmap."""

from copy import deepcopy
from io import BytesIO
from statistics import mean, stdev
import sys

from PIL import Image, ImageChops, ImageFilter
import pytest

from sciplot_core.study import panelart as art


def table():
    names = [f"E{i} · {r}%" for r in (33, 50) for i in (0, 2, 3, 4)]
    return dict(
        heading="Specific tensile toughness (J g⁻¹)",
        condition="Weight reduction",
        groups=[
            dict(name=name, values=[k * 4 + v for v in (1.7, 2.6, 2.6, 3.2, 3.7)])
            for k, name in enumerate(names)
        ],
    )


def test_automatic_and_edited_limits_use_all_observations_and_sample_sd():
    data = table()
    assert art.axis_range(data, "mean-sd") == (0, 35)
    assert art.axis_ticks(data, "mean-sd", {"y.max": 40}) == list(range(0, 41, 5))
    ticks = art.axis_ticks(data, "mean-sd", {"y.max": 37.3})
    assert ticks == sorted(set(ticks)) and ticks[-1] == 37.3
    with pytest.raises(ValueError, match="裁切"):
        art.axis_range(data, "mean-sd", {"y.max": 31.6})
    # The highest observation fits, but its group's upper SD limit does not.
    data["groups"] = [dict(name="A", values=[0, 10])]
    assert art.axis_range(data, "points", {"y.max": 11})[-1] == 11
    with pytest.raises(ValueError, match="裁切"):
        art.axis_range(data, "mean-sd", {"y.max": 11})


@pytest.mark.parametrize(
    "edits",
    [
        {"x.min": 0},
        {"legend.visible": 1},
        {"s1.cap": 0},
        {"s1.error_width": -1},
        {"s1.cap": True},
        {"s1.error_width": float("inf")},
        {"s1.cap": 100},
        {"s1.error_width": 100},
        {"y.max": float("nan")},
        {"y.max": 10**400},
        [],
    ],
)
def test_reject_invalid_or_unrenderable_edits(edits):
    with pytest.raises(ValueError):
        art.error_style(table(), "mean-sd", 1.113, edits)


def test_respect_preview_contract_and_point_only_mode():
    data = table()
    assert art.error_style(data, "points", 1.113) == {}
    with pytest.raises(ValueError):
        art.axis_range(data, "points", {"s1.cap": 4})
    with pytest.raises(ValueError, match="成对"):
        art.axis_range(
            dict(data, groups=data["groups"][:1]), "mean-sd", {"legend.visible": True}
        )
    with pytest.raises(ValueError, match="契约"):
        art.render_document(dict(data, rendering_contract={}), "mean-sd", "c", 1)


def _ink(image):
    return image.convert("L").point(lambda v: 255 if v < 210 else 0)


def _nearby(a, b):
    # Allow renderer differences in hinting and antialiasing, in both directions.
    missing = ImageChops.subtract(a, b.filter(ImageFilter.MaxFilter(5)))
    assert missing.histogram()[255] < a.histogram()[255] * 0.02


@pytest.mark.skipif(sys.platform != "darwin", reason="Core Graphics and CoreText")
@pytest.mark.parametrize("edited", [False, True])
def test_vector_geometry_and_companion_tiff(edited):
    fitz = pytest.importorskip("pymupdf")
    data = table()
    original = deepcopy(data)
    edits = (
        {"y.max": 40, "legend.visible": False, "s1.cap": 6, "s1.error_width": 1.1}
        if edited
        else {}
    )
    args = (data, "mean-sd", "c", 1.113)
    pdf, tiff = art.render_document(*args, edits=edits, tiff=True)
    png = art.render(*args, edits=edits)
    assert data == original
    style = art.error_style(data, "mean-sd", 1.113, edits)
    if edited:
        assert style == pytest.approx(dict(line_width_pt=1.1, cap_width_pt=6))
    else:
        assert png == art.render(*args, edits={"y.max": 35, "legend.visible": True})
        assert art.render_document(*args)[1] is None
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        assert len(doc) == 1
        page = doc[0]
        assert not page.get_image_info()
        text = page.get_text()
        assert data["heading"] in text
        for label in ["Weight reduction", "33%", "50%"]:
            assert (label in text) == (not edited)
        paths = page.get_drawings()
        markers = [p for p in paths if p["type"] == "fs"]
        assert len(markers) == (40 if edited else 42)
        axis = max(
            (p["rect"] for p in paths if p["type"] == "s"), key=lambda r: r.height
        )
        ymax = 40 if edited else 35

        def value(y):
            return (axis.y1 - y) * ymax / axis.height

        # Read the actual PDF paths back, independently of the packing algorithm.
        for i, group in enumerate(data["groups"]):
            packet = paths[-72 + 9 * i :][:9]
            bar, lower, upper, center, *points = packet
            assert bar["width"] == pytest.approx(style["line_width_pt"], abs=1e-4)
            for cap in (lower, upper):
                assert cap["rect"].width == pytest.approx(
                    style["cap_width_pt"], abs=1e-4
                )
            ys = group["values"]
            m, s = mean(ys), stdev(ys)
            actual = [value(p["rect"].y0) for p in (lower, center, upper)]
            assert actual == pytest.approx([m - s, m, m + s], abs=1e-4)
            assert all((p["fill"] == (1, 1, 1)) == (i < 4) for p in points)
            observations = [value((p["rect"].y0 + p["rect"].y1) / 2) for p in points]
            assert sorted(observations) == pytest.approx(sorted(ys), abs=1e-4)
        with (
            Image.open(BytesIO(tiff)) as print_image,
            Image.open(BytesIO(png)) as preview,
        ):
            assert print_image.format == "TIFF" and print_image.mode == "RGB"
            assert print_image.info["dpi"] == (300, 300)
            assert print_image.size == tuple(
                round(v * 300 / 72) for v in (page.rect.width, page.rect.height)
            )
            pix = page.get_pixmap(dpi=300)
            raster = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            ref = _ink(raster.resize(print_image.size))
            for img in (print_image, preview):
                ink = _ink(img.resize(print_image.size))
                _nearby(ink, ref)
                _nearby(ref, ink)
