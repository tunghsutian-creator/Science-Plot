"""Publication and replay through the normal study transaction and native painter."""

import pytest
import pymupdf
from openpyxl import load_workbook

from sciplot_core.current import figure
from sciplot_core.study import Study, handle
from sciplot_core.study.mcp import rules

BASE = dict(
    rule_id="composite_plot",
    source="prepared/sample.csv",
    x="Dose",
    y="A",
    layers=[dict(type="line", sample_id="ref")],
)
pytestmark = pytest.mark.usefixtures("study_home")


@pytest.fixture
def paper(tmp_path):
    handle(tmp_path, dict(op="init"))
    (tmp_path / "prepared/sample.csv").write_text(
        "Dose,A,B,Low,High\n1,2,8,1,3\n2,3,6,2,4\n3,4,4,3,5\n4,5,2,4,6\n"
    )
    return tmp_path


def create(paper, figs):
    proposal = handle(
        paper,
        dict(
            op="propose",
            kind="create",
            figures=[
                dict(BASE, name=f"Fig1{letter}", **row)
                for letter, row in zip("abcdefg", figs, strict=False)
            ],
        ),
    )
    handle(paper, dict(op="accept", proposal_id=proposal["proposal_id"]))
    return Study(paper).document()[0]["figures"]


def test_views_and_history(paper):
    assert "inset" in str(rules({"rule_id": "composite_plot"}))
    stack = dict(
        layers=[dict(type="line"), dict(type="scatter", y="B")],
        stack=dict(share="x", facets=[dict(layers=[1], weight=7), dict(layers=[2], weight=3)]),
    )
    stack["layers"][1]["y_unit"] = "V"
    figures = create(
        paper,
        [
            dict(inset=dict(x=[1, 2], y=[2, 3], position="bottom-right")),
            stack,
            dict(
                stack,
                layers=[dict(type="line"), dict(type="scatter", y="B")],
                stack=dict(stack["stack"], share="y"),
            ),
            *[dict(axis_break=dict(axis=k, range=[2.4, 2.8])) for k in "xy"],
        ],
    )
    for n, f in enumerate(figures):
        ir = figure.compile_plot(f)
        assert ir["schema_version"] == 3 and ir["ir_hash"]
        a, b = ir["layout"]["panels"]
        assert a["view_id"] != b["view_id"]
        if n == 0:
            assert b["parent_view"] == a["view_id"]
            assert ir["scales"][2]["domain"] == [1, 2]
        if n in (1, 2):
            i = 2 if n == 1 else 3
            assert a["plot_mm"][i] == b["plot_mm"][i]
            assert a["plot_mm"][5 - i] / b["plot_mm"][5 - i] == pytest.approx(7 / 3)
        if n > 2:
            k = n - 3
            left, right = sorted(s["domain"] for s in ir["scales"] if s["dimension"] == "xy"[k])
            assert (left[1], right[0]) == (2.4, 2.8)
    assert handle(paper, dict(op="deliver"))["verified"] == 5
    book = load_workbook(paper / "delivery/source-data.xlsx", read_only=True)
    assert book.sheetnames == ["Fig 1" + k for k in "abcde"]
    for page in [book["Fig 1b"], book["Fig 1c"]]:
        rows = list(page.values)
        assert rows[0][0].startswith("Main:") and rows[0][3].startswith("View 2:")
        assert all(row[2] is None for row in rows)
    assert any(4 in row for row in book.active.values)
    book.close()
    handle(
        paper, dict(op="context", selected_panel="Fig1a", add_pin=dict(x=0.2, y=0.3, text="width"))
    )
    p = handle(
        paper,
        dict(op="propose", kind="adjust", edits=dict(Fig1a={"layer:main:ref.line_width_pt": 1.42})),
    )
    handle(paper, dict(op="accept", proposal_id=p["proposal_id"]))
    assert not handle(paper, dict(op="brief"))["context"]["panel_pins"]
    key = handle(paper, dict(op="history"))["history"][0]["id"]
    assert list(handle(paper, dict(op="rollback", history_id=key))["panels"]) == ["Fig1a"]


@pytest.mark.parametrize("count,reverse", [(10, False), (11, False), (11, True)])
def test_waterfall_preserves_layer_order_after_reopening(paper, count, reverse):
    names = [f"Y{i}" for i in range(count)]
    (paper / "prepared/sample.csv").write_text(
        "Dose,"
        + ",".join(names)
        + "\n"
        + "".join(
            f"{j}," + ",".join(str(j % 7 + i * 0.002) for i in range(count)) + "\n"
            for j in range(32)
        )
    )
    (fig,) = create(
        paper,
        [
            dict(
                panel_size="180x110",
                legend=False,
                y_label="Intensity",
                layers=[dict(type="line", y=name, label=f"S{i}") for i, name in enumerate(names)],
                waterfall=dict(labels="right", offset_fraction=1, reverse=reverse),
            )
        ],
    )
    ir = figure.compile_plot(fig)
    projected = ir["display_curves"]
    span = 6 + (count - 1) * 0.002
    for i, src in enumerate(fig["sources"]):
        key = src["dataset_id"]
        raw = fig["datasets"][key]["columns"]["y"]["values"][0]
        assert raw == pytest.approx(i * 0.002)
        offset = count - 1 - i if reverse else i
        assert ir["datasets"][key]["columns"]["y"]["values"][0] == raw
        assert next(r for r in projected.values() if r["source_dataset_id"] == key)["curve"]["y"][
            0
        ] == pytest.approx(raw + offset * span)
    assert handle(paper, dict(op="deliver"))["verified"] == 1


def test_mark_families(paper):
    layers = [dict(type=k, low="Low", high="High") for k in ("band", "errorbar")]
    layers.extend(
        [
            dict(type="line"),
            dict(type="scatter"),
            dict(type="fit", y="B"),
            dict(type="bar"),
            dict(type="rule", axis="y", value=4),
            dict(type="region", axis="x", range=[1, 2]),
            dict(type="annotation", text="Test", at=[2, 6], arrow_to=[3, 4]),
        ]
    )
    create(paper, [dict(legend=False, layers=layers)])
    with pymupdf.open(paper / "figures/Fig1a.pdf") as doc:
        assert "Test" in doc[0].get_text()
        assert len(doc[0].get_drawings()) > 20


def test_box(paper):
    (paper / "prepared/sample.csv").write_text("Dose,A\n1,1\n1,3\n1,5\n2,1\n2,3\n2,5\n")
    box = dict(whisker_low=1, q1=2, median=3, q3=4, whisker_high=5, mean=3)
    create(paper, [dict(layers=[dict(type="box", boxes={"1": box, "2": box})])])


@pytest.mark.parametrize(
    "config",
    [
        dict(axis_break=dict(axis="y", range=[2, 1])),
        dict(inset=dict(x=[-5, 0], y=[4, 6])),
        dict(stack=dict(share="x", facets=[dict(layers=[1]), dict(layers=[1])])),
        dict(layers=[dict(type="band", low="Low")]),
    ],
)
def test_invalid_layout(paper, config):
    with pytest.raises(ValueError):
        create(paper, [config])
    assert not (paper / "Paper.sciplot").exists()


def test_semantic_svg_and_pdf(paper):
    from xml.etree import ElementTree as ET
    from hashlib import sha256
    import json

    create(
        paper,
        [
            dict(inset=dict(x=[1, 2], y=[2, 3], position="bottom-right")),
            dict(
                layers=[
                    dict(type="line", sample_id="ref"),
                    dict(type="scatter", y="B", sample_id="test"),
                ]
            ),
        ],
    )
    handle(paper, dict(op="deliver"))
    root = paper / "delivery"
    manifest = json.loads((root / "manifest.json").read_bytes())
    for path in sorted((root / "figures_svg").glob("*.svg")):
        assert (
            manifest["files"]["figures_svg/" + path.name] == sha256(path.read_bytes()).hexdigest()
        )
        svg = ET.parse(path)
        ids = {g.get("id") for g in svg.findall(".//{*}g") if g.get("id")}
        prefix = "main__" if path.stem == "Fig1a" else ""
        assert {prefix + "Sample-ref", prefix + "axes"} <= ids
        if path.stem == "Fig1a":
            assert any(i.startswith("main-zoom__Sample-") for i in ids)
            # The same data fit the parent axes but cross the zoom window.
            main = svg.find(".//{*}g[@id='main__Sample-ref']")
            zoom = svg.find(".//{*}g[@id='main-zoom__Sample-ref']")
            assert not main.get("clip-path") and not main.findall(".//*[@clip-path]")
            assert zoom.get("clip-path") in {
                f"url(#{c.get('id')})" for c in svg.findall("./{*}defs/{*}clipPath")
            }
            assert any(i.startswith("main__") and i.endswith("guides") for i in ids)
        else:
            assert {"legend", "Sample-test"} <= ids
        assert all(len(g) for g in svg.findall(".//{*}g"))
        assert all(p.get("d") for p in svg.findall(".//{*}path"))
        assert not svg.findall(".//{*}use")
        assert all(not g.findall(".//*[@clip-path]") for g in svg.findall(".//*[@clip-path]"))
        assert all(t.get("font-family") for t in svg.findall(".//{*}text"))
        with pymupdf.open(root / "figures" / (path.stem + ".pdf")) as pdf:
            page = pdf[0]
            assert "Dose" in page.get_text()
            xy = tuple(map(float, svg.getroot().attrib["viewBox"].split()))
            assert tuple(page.rect) == pytest.approx(xy, abs=0.001)
            title = next(t for t in svg.findall(".//{*}text") if t.text == "Dose")
            assert float(title.get("font-size")) == 7
            assert 7 == pytest.approx(
                next(
                    span["size"]
                    for block in page.get_text("dict")["blocks"]
                    for row in block["lines"]
                    for span in row["spans"]
                    if span["text"].strip() == "Dose"
                ),
                abs=0.01,
            )
            group = "main__Sample-ref" if path.stem == "Fig1a" else "Sample-ref"
            line = svg.find(f".//{{*}}g[@id='{group}']/{{*}}polyline")
            assert line is not None
            vertices = [tuple(map(float, p.split(","))) for p in line.get("points").split()]
            # Qt's translucent curve is a filled outline. The first outer edge
            # runs half a stroke away from each knot of this collinear fixture.
            from math import dist

            trace = next(
                t
                for t in page.get_drawings()
                if t["type"] == "f"
                and t["rect"].width > 240
                and t["fill"] == pytest.approx((31 / 255, 36 / 255, 43 / 255))
            )
            edges = trace["items"][: len(vertices) - 1]
            outer = [edges[0][1], *[segment[2] for segment in edges]]
            assert [
                2 * dist(pt, xy) for pt, xy in zip(outer, vertices, strict=True)
            ] == pytest.approx([float(line.get("stroke-width"))] * len(vertices), abs=0.025)
    assert len(list((root / "figures_svg").glob("*.svg"))) == 2


def test_closed_marker_paths():
    from sciplot_core.studio_core.svg_markers import closed_marker

    for contour in (
        "m0,-2.48l2.15,3.73l-4.3,0l2.15,-3.73",
        "m-1.41,-1.41l2.83,0l0,2.83l-2.83,0l0,-2.83",
        "m0,2l2,-2l-2,-2l-2,2l2,2",
    ):
        assert closed_marker(contour) == contour.rsplit("l", 1)[0] + "Z"
    circle = "m1,0c0,1,0,1,-1,1c-1,0,-1,0,-1,-1c0,-1,0,-1,1,-1c1,0,1,0,1,1"
    assert closed_marker(circle) == circle + "Z"
    for path in ("m0,1l2,1l-2,0l2,1", "m0,1l0,2m0,2l0,-2", circle + "Z"):
        assert closed_marker(path) == path


def test_region_spellings_share_a_decoration_and_no_series(paper):
    regions = [
        dict(type="region", axis="x", low=1, high=2),
        dict(kind="span", x=[1, 2]),
        dict(type="region", axis="x", range=[1, 2]),
    ]
    proposal = handle(
        paper,
        dict(
            op="propose",
            kind="create",
            figures=[
                dict(
                    name=f"Fig1{letter}",
                    rule_id="ordinary_xy",
                    source=BASE["source"],
                    x=0,
                    y=1,
                    decorations=[dict(r, label="Edge")],
                )
                for letter, r in zip("abc", regions, strict=True)
            ],
        ),
    )
    handle(paper, dict(op="accept", proposal_id=proposal["proposal_id"]))
    figures = Study(paper).document()[0]["figures"]
    views = [fig["spec"]["views"][0] for fig in figures]
    assert all(v["decorations"] == views[0]["decorations"] and len(v["layers"]) == 1 for v in views)
    with pymupdf.open(paper / "figures/Fig1a.pdf") as doc:
        assert doc[0].get_text().count("Edge") == 1
