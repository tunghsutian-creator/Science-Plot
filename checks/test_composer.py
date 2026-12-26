"""A physical grid has one authoritative interpretation for human and agent edits."""

from xml.etree import ElementTree as ET
import pymupdf
import pytest

from sciplot_core.study import composer as cm


def test_plate_namespace_is_independent_of_marker_serializer():
    from sciplot_core.studio_core import svg_markers
    from sciplot_core.study import plates, plate_labels

    items = [("a", cm.cell(0, 0, kind="panel", panel="A"))]
    spec = plate_labels.style(dict(figures=[]))
    w, h = plates.rectangle(items[0][1])[2:]
    panel = f'<svg viewBox="0 0 {w} {h}" xmlns:xlink="{plates.XLINK}"><image xlink:href="data:example"/></svg>'
    svg_markers.serialize(ET.fromstring(panel))
    xml = plates.svg(items, {"A": panel}, spec)
    # Inline HTML only recognizes the standard XLink prefix on SVG fragments.
    assert b'xmlns:xlink="http://www.w3.org/1999/xlink"' in xml
    assert b'xlink:href="data:example"' in xml
    assert ET.fromstring(xml).find(".//{*}image").get(f"{{{plates.XLINK}}}href") == "data:example"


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
    size = {"A": (30 * w, 55 * h)}
    cells = cm.edit(cm.initial(), size, "place", ["r0c0"], panel="A")
    assert cm.labeled(cells)[0] == ("a", cm.cell(0, 0, w, h, "panel", panel="A"))
    assert [c for _, c in cm.labeled(cells)] == [c for c in cells if c["row"] < h]
    assert sum(len(cm.coordinates(c)) for c in cells) == 18
    with pytest.raises(ValueError):
        cm.layout([cm.cell(0, 0, w - 1, h, "panel", panel="A")], size)
    with pytest.raises(ValueError):
        cm.layout([cells[0], cm.cell(0, 0, kind="placeholder")], size)


def check_page(path):
    plate = ET.parse(path / "Figure1.svg")
    assert plate.getroot().get("width") == "180mm" and plate.getroot().get("height") == "170mm"
    assert len(plate.findall(".//{*}g[@id='placeholders']/{*}rect")) == 3
    assert [el.text for el in plate.findall(".//{*}g[@id='labels']/{*}text")] == list("abcdef")
    ids = [el.get("id") for el in plate.findall(".//*[@id]")]
    assert len(ids) == len(set(ids))
    doc = pymupdf.open(path / "Figure1.pdf")
    page = doc[0]
    assert page.rect.width == pytest.approx(180 * 72 / 25.4, abs=0.001)
    assert page.rect.height == pytest.approx(170 * 72 / 25.4, abs=0.001)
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
        ["A", None],
        ["Frequency (rad s⁻¹)", "tan δ (1)"],
        [5, 0.1],
        [10, 0.15],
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
    assert data[0] == ["A", None] * 4 and data[2:] == [[0, 1] * 4]
    sources.append(dict(dataset_id="d", sample="B", link={"condition": 0}))
    data = list(rows(fig))
    assert data[0][-2] == "B (0)" and data[-1] == [0, 1] * 5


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


def test_grid_order_native_height_and_gutter():
    from sciplot_core.study import plates, plate_labels

    spec = plate_labels.style(dict(figures=[]))
    pt = plate_labels.PT
    assert not cm.labeled(cm.initial())
    sparse = cm.layout([cm.cell(2, 4, kind="panel", panel="A")], {"A": (60, 55)})
    items = cm.labeled(sparse)
    assert [name for name, _ in items] == list("abcdefghi")
    assert items[-1][1]["panel"] == "A"
    assert plates.height(items) == 170
    assert plates.rectangle(items[-1][1]) == pytest.approx((120 * pt, 115 * pt, 60 * pt, 55 * pt))
    tall = cm.edit(cm.initial(), {"B": (60, 110)}, "place", ["r0c0"], panel="B")
    assert plates.height(cm.labeled(tall)) == 112.5
    assert plates.rectangle(tall[0]) == pytest.approx((0, 0, 60 * pt, 110 * pt))
    tall[0] = cm.cell(0, 0, 2, 2, "placeholder")
    assert plates.rectangle(tall[0])[3] == pytest.approx(112.5 * pt)
    trimmed = cm.edit(cm.initial(), {}, "placeholder", ["r0c2"])
    assert plates.height(cm.labeled(trimmed)) == 55
    sparse[-1] = cm.cell(2, 4, kind="placeholder")
    page = ET.fromstring(plates.svg(cm.labeled(sparse), {}, spec))
    assert len(page.findall(".//{*}g[@id='placeholders']/{*}rect")) == 1
    labels = page.findall(".//{*}g[@id='labels']/{*}text")
    assert [el.text for el in labels] == list("abcdefghi")
    for i in range(0, 9, 3):
        assert len({el.get("y") for el in labels[i : i + 3]}) == 1
        assert [
            float(el.get("x")) - j * 60 * pt for j, el in enumerate(labels[i : i + 3])
        ] == pytest.approx([spec["left"]] * 3)
    assert float(labels[4].get("y")) - 57.5 * pt == pytest.approx(spec["gutter_baseline"])
    assert -2.5 * pt < spec["gutter_baseline"] < 0
