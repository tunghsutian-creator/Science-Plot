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


def test_condition_column_tracks_actual_observations():
    from sciplot_core.study.source_data import rows

    columns = {
        "x": dict(label="Time", unit="s", values=[0]),
        "y": dict(label="Force", unit="N", values=[1]),
    }
    sources = [
        dict(dataset_id="d", sample="A", link=link)
        for link in ({}, {"condition": None}, {"condition": ""}, {"condition": "  "})
    ]
    fig = dict(sources=sources, datasets={"d": dict(columns=columns)})
    data = list(rows(fig))
    assert "Condition" not in data[0]
    assert data[1:] == [["A", 0, 1]] * 4
    sources.append(dict(dataset_id="d", sample="B", link={"condition": 0}))
    data = list(rows(fig))
    assert data[0][1] == "Condition" and data[-1] == ["B", 0, 0, 1]


def test_plate_labels_use_archived_font(tmp_path, monkeypatch):
    from sciplot_core.current.themes import binding
    from sciplot_core.study import plate_labels, plates

    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / ".sciplot/styles/Office.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"extends":"minimal","font.family":"Times New Roman"}')
    doc = dict(figures=[dict(spec=dict(rendering_contract=binding("Office")))])
    path.unlink()
    spec = plate_labels.style(doc)
    items = cm.labeled([cm.cell(0, 0, kind="placeholder")])
    svg = ET.fromstring(plates.svg(items, {}, spec))
    labels = svg.find(".//{*}g[@id='labels']")
    assert labels.get("font-family") == "Times New Roman"
    assert labels.get("font-size") == "8" and labels.get("font-weight") == "bold"
    with pymupdf.open(stream=plates.pdf(items, {}, spec), filetype="pdf") as pdf:
        span = pdf[0].get_text("dict")["blocks"][0]["lines"][0]["spans"][0]
        assert span["text"] == "a" and span["size"] == pytest.approx(8)
        assert "Times" in span["font"] and "Bold" in span["font"]
        assert span["origin"] == pytest.approx(
            [float(labels[0].get(k)) for k in ("x", "y")], abs=0.02
        )


def test_label_clears_the_vertical_title():
    from io import BytesIO
    from PIL import Image, ImageDraw
    from sciplot_core.study import plate_labels as labels

    def position():
        png = BytesIO()
        bitmap.save(png, "PNG")
        return labels.safe_left(png.getvalue(), 8)

    bitmap = Image.new("RGBA", (600, 550))
    normal = position()
    draw = ImageDraw.Draw(bitmap)
    draw.rectangle((38, 80, 59, 470), fill="black")
    assert position() == normal
    draw.rectangle((38, 25, 59, 80), fill="black")
    assert position() >= 60 * labels.PT / 10 + labels.CLEARANCE
    draw.rectangle((0, 0, 599, 20), fill="black")
    with pytest.raises(ValueError, match="角标"):
        position()
