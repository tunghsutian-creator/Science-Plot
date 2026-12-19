"""Visual feedback must match the actual, displayed PDF page."""

import pymupdf
import pytest
from PyQt6.QtGui import QImage

from sciplot_core.current.proof_views import make_view


def _trial(path, *, rotation=0, pages=1, color=(1, 0, 0)):
    with pymupdf.open() as pdf:
        for _ in range(pages):
            page = pdf.new_page(width=170, height=156)
            page.draw_rect((64, 55, 76, 63), color=None, fill=color)
            page.set_rotation(rotation)
        pdf.save(path)
    return path


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_zoom_is_actual_displayed_region(tmp_path, angle):
    inputs = [("trial", _trial(tmp_path / "one.pdf", rotation=angle))]
    page, detail = tmp_path / "page.png", tmp_path / "detail.png"
    w, h = (156, 170) if angle % 180 else (170, 156)
    assert make_view(inputs, page, width=w * 6) == {"width": w * 6, "height": h * 6}
    mm = [n * 25.4 / 72 for n in (32, 29, 90, 84)]
    assert make_view(inputs, detail, box=mm, width=540) == {"width": 540, "height": 504}
    actual = QImage(str(detail))
    assert actual == QImage(str(page)).copy(192, 174, 540, 504)
    assert actual.pixelColor(0, 0).name() == "#ffffff"
    assert actual != QImage(str(page)).copy(190, 172, 540, 504)


def test_nominal_page_rounding(tmp_path):
    trial = [("one", _trial(tmp_path / "one.pdf"))]
    out = tmp_path / "page.png"
    # A nominal 60 mm width exports as 170 PDF points, or 59.9722… mm.
    assert make_view(trial, out, box=[0, 0, 60, 55], width=340) == {
        "width": 340,
        "height": 312,
    }


def test_sheet_order_labels_and_single_budget(tmp_path):
    red = _trial(tmp_path / "red.pdf")
    blue = _trial(tmp_path / "blue.pdf", color=(0, 0, 1))
    out = tmp_path / "sheet.png"
    names = ["red", "blue", "C", "D", "E", "F"]
    inputs = [(k, red if i % 2 == 0 else blue) for i, k in enumerate(names)]
    info = make_view(inputs, out)
    sheet = QImage(str(out))
    assert sheet.width() == info["width"] == 720 and sheet.height() == info["height"]
    for i, name in enumerate(names):
        row, col = divmod(i, 3)
        x, y = col * 242, row * 247
        assert sheet.pixelColor(x + 96, y + 105).name() == (
            "#ff0000" if i % 2 == 0 else "#0000ff"
        )
        assert any(
            sheet.pixelColor(x + j, y + 12).lightness() < 150 for j in range(8, 50)
        ), name


@pytest.mark.parametrize(
    "arguments",
    [
        {"width": 127},
        {"width": 2049},
        {"width": 128.5},
        {"width": True},
        {"box": [0, 0, 1, 100]},
        {"box": [0, 0, 61, 55]},
        {"box": [60, 0, 0.1, 1]},
        {"box": [0, 0, 1e-10, 1e-10]},
        {"box": [0, -1, 10, 15]},
        {"box": [True, 0, 1, 1]},
        {"box": [0, 0, float("nan"), 1]},
        {"box": [0, 0, 1, float("inf")]},
        {"box": [0, 0, 10]},
        {"box": "0000"},
        {"box": [0, 0, 10, 0]},
        {"box": [0, 0, 1, 4]},
    ],
)
def test_invalid_geometry_never_writes(tmp_path, arguments):
    out = tmp_path / "view.png"
    with pytest.raises(ValueError):
        make_view([("trial", _trial(tmp_path / "page.pdf"))], out, **arguments)
    assert not out.exists()


def test_input_set_and_sheet_limits(tmp_path):
    valid = _trial(tmp_path / "one.pdf")
    invalid = _trial(tmp_path / "two.pdf", pages=2)
    out = tmp_path / "view.png"
    for inputs in (
        [],
        [("A", invalid)],
        [("A", valid), ("A", valid)],
        [("A/B", valid)],
        [(str(i), valid) for i in range(7)],
    ):
        with pytest.raises(ValueError):
            make_view(inputs, out)
    with pytest.raises(ValueError, match="2048"):
        make_view(
            [("A", valid), ("B", valid), ("C", valid), ("D", valid)],
            out,
            box=[0, 0, 10, 33],
        )
    assert not out.exists()
