"""The page uses existing verified artwork; moving one panel cannot repaint the rest."""

from copy import deepcopy
from io import BytesIO
import sys

from PIL import Image
import pytest

from sciplot_core.study import pageart
from test_study_curvepdf import table as curve
from test_study_panelpdf import table as measurements


def inputs():
    return [
        dict(label=label, x=i / 2, y=0, w=0.5, h=1) for i, label in enumerate("ab")
    ], {
        "a": dict(
            number="3",
            aspect=1,
            edits={},
            data=dict(
                curve(),
                target="3a",
                heading="Specific impact strength (kJ m⁻² cm³ g⁻¹)",
            ),
        ),
        "b": dict(
            number="3", aspect=1, edits={}, data=dict(measurements(), target="3b")
        ),
    }


@pytest.mark.parametrize(
    "move",
    [
        dict(x=0.46),
        dict(x=0.51),
        dict(w=0),
        dict(label="a"),
        dict(h=False),
        dict(asset="reference.png"),
    ],
)
def test_rejects_invalid_placements_before_paint(move):
    tiles, groups = inputs()
    tiles[1].update(move)
    with pytest.raises(ValueError):
        pageart.render_document(2, tiles, groups)


def test_missing_panel_or_unbound_axis():
    tiles, groups = inputs()
    with pytest.raises(ValueError):
        pageart.render_document(2, tiles, groups, split_y=["c"])
    del groups["a"]
    with pytest.raises(ValueError):
        pageart.render_document(2, tiles, groups)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS PDF output")
def test_vector_page_preserves_unselected_art_and_reverts():
    fitz = pytest.importorskip("fitz")
    tiles, groups = inputs()
    initial = deepcopy((tiles, groups))

    def sample(layout, parts, split):
        pdf, tiff = pageart.render_document(2, layout, parts, split_y=split, tiff=True)
        with Image.open(BytesIO(tiff)) as raster:
            assert raster.size == (2126, 1063)
            assert raster.info["dpi"] == (300, 300)
        with fitz.open(stream=pdf, filetype="pdf") as doc:
            page = doc[0]
            assert len(doc) == 1 and page.get_images() == []
            assert page.rect.width == pytest.approx(180 * 72 / 25.4, abs=0.001)
            assert "Specific tensile toughness" in page.get_text()
            assert "Specific impact strength" in page.get_text()
            if split:
                assert "Specific impact strength\n" in page.get_text()
            halves = [
                fitz.Rect(
                    page.rect.width * i / 2,
                    0,
                    page.rect.width * (i + 1) / 2,
                    page.rect.height,
                )
                for i in (0, 1)
            ]
            return [
                page.get_pixmap(matrix=fitz.Matrix(3, 3), clip=r).samples
                for r in halves
            ]

    a, b = sample(tiles, groups, [])
    c, d = sample(tiles, groups, ["a"])
    assert a != c and b == d
    proposed, changed = deepcopy(initial)
    proposed[1].update(x=0.55, w=0.4, h=0.8, y=0.1)
    changed["b"]["edits"] = {"y.max": 40}
    e, f = sample(proposed, changed, ["a"])
    assert c == e and d != f
    assert sample(tiles, groups, ["a"]) == [c, d]
    assert (tiles, groups) == initial
