"""A physical grid has one authoritative interpretation for human and agent edits."""

from xml.etree import ElementTree as ET
import pymupdf
import pytest

from sciplot_core.study import composer as cm


def test_grid():
    cells = cm.initial()
    assert len(cells) == 9 and sum(c["col_span"] for c in cells) == 18

    def change(op, *ids):
        nonlocal cells
        cells = cm.edit(cells, {}, op, list(ids))

    change("merge", "r0c0", "r0c2", "r0c4")
    change("split", "r1c2")
    change("merge", "r1c0", "r1c2")
    change("merge", "r1c3", "r1c4")
    assert [c["col_span"] for c in cells] == [6, 3, 3, 2, 2, 2]
    change("merge", "r2c0", "r2c2")
    assert [c["col_span"] for c in cells[-2:]] == [4, 2]
    change("append")
    change("merge", "r2c4", "r3c4")
    assert cells[4]["row_span"] == 2
    change("unstack", "r2c4")
    change("trim")
    assert len(cells) == 5
    with pytest.raises(ValueError):
        cm.edit(cm.initial(), {}, "merge", ["r0c0", "r0c4"])
    assert [
        s
        for s, _ in cm.labeled([cm.cell(i // 3, i % 3 * 2, kind="placeholder") for i in range(27)])
    ][-2:] == ["z", "aa"]


@pytest.mark.parametrize("w", [2, 4, 6])
@pytest.mark.parametrize("h", [1, 2])
def test_native_slots(w, h):
    size = {"A": (w, h)}
    cells = cm.edit(cm.initial(), size, "place", ["r0c0"], panel="A")
    assert cm.labeled(cells) == [("a", cm.cell(0, 0, w, h, "panel", panel="A"))]
    assert sum(len(cm.coordinates(c)) for c in cells) == 18
    with pytest.raises(ValueError):
        cm.layout([cm.cell(0, 0, w - 1, h, "panel", panel="A")], size)
    with pytest.raises(ValueError):
        cm.layout([cells[0], cm.cell(0, 0, kind="placeholder")], size)


def check_page(path):
    plate = ET.parse(path / "Figure1.svg")
    assert plate.getroot().get("width") == "180mm" and plate.getroot().get("height") == "165mm"
    assert len(plate.findall(".//{*}g[@id='placeholders']/{*}rect")) == 3
    assert [el.text for el in plate.findall(".//{*}g[@id='labels']/{*}text")] == list("abcdef")
    ids = [el.get("id") for el in plate.findall(".//*[@id]")]
    assert len(ids) == len(set(ids))
    doc = pymupdf.open(path / "Figure1.pdf")
    page = doc[0]
    assert page.rect.width == pytest.approx(180 * 72 / 25.4, abs=0.001)
    assert page.rect.height == pytest.approx(165 * 72 / 25.4, abs=0.001)
    assert not page.get_images() and page.get_drawings()
    assert {row["name"] for row in doc.get_ocgs().values()} == {
        "panel-d",
        "panel-e",
        "panel-f",
        "placeholders",
        "labels",
    }
    assert list("abcdef") == page.get_text().splitlines()[-6:]
    return doc


def test_source_measurement_headers():
    from sciplot_core.study.source_data import rows

    columns = {
        "x": dict(label="Frequency (rad/s)", unit="rad s⁻¹", values=[5, 10]),
        "y": dict(label="tan (1)", unit="", values=[0.1, 0.15]),
    }
    figure = dict(
        sources=[dict(dataset_id="d", sample="A", y_quantity="tan")],
        datasets={"d": dict(columns=columns)},
    )
    assert list(rows(figure)) == [
        ["Sample", "Frequency (rad s⁻¹)", "tan δ (1)"],
        ["A", 5, 0.1],
        ["A", 10, 0.15],
    ]
