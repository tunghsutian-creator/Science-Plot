from xml.etree import ElementTree as ET
import pymupdf
import pytest
from sciplot_core.study import handle, Study, previews
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.plot_grammar.isolines import field, mesh
from sciplot_core.current.figure import compile_plot

pytestmark = pytest.mark.usefixtures("study_home")


@pytest.fixture
def project(tmp_path):
    handle(tmp_path, dict(op="init"))
    (tmp_path / "prepared/xy.csv").write_text(
        "X,Y,Z\n0,0,1\n1,0,2\n2,0,4\n0,1,2\n1,1,6\n2,1,3\n0,2,4\n1,2,3\n2,2,1\n"
    )
    (tmp_path / "prepared/curve.csv").write_text("X,Y,Z\n0,1,3\n1,2,4\n2,1,3\n")
    return tmp_path


def create(project, **kw):
    f = dict(
        rule_id="composite_plot", name="Fig1a", source="prepared/curve.csv", x="X", legend=False
    )
    if "coordinate" in kw:
        del f["x"]
    elif "low" not in kw["layers"][0]:
        f["y"] = "Y"
    result = handle(project, dict(op="propose", kind="create", figures=[f | kw]))
    handle(project, dict(op="accept", proposal_id=result["proposal_id"]))
    study = Study(project)
    fig = study.document()[0]["figures"][0]
    with Renderer() as renderer:
        raw = previews.svg(study, renderer, "Fig1a")
    svg = ET.fromstring(raw)
    assert not svg.findall(".//{*}image")
    with pymupdf.open(project / "figures/Fig1a.pdf") as doc:
        assert not doc[0].get_images()
        assert len(doc[0].get_drawings()) > 3
        text = doc[0].get_text()
    return fig, svg, text


def test_contours(project):
    from sciplot_core.plot_backends.managed import NativeLayoutConflict

    layers = [
        dict(type="contour", source="prepared/xy.csv", z="Z", levels=[2, 3, 4, 5]),
        dict(type="polygon"),
        dict(type="annotation", at=[1, 1], text="Phase"),
    ]
    with pytest.raises(NativeLayoutConflict) as rejected:
        create(project, layers=layers)
    assert rejected.value.issues[0]["code"] == "text_data_collision"
    assert not list(Study(project).proposals.iterdir())
    layers[-1]["at"] = [1, 2.6]
    f, svg, _ = create(project, layers=layers, limits=dict(y=[0, 3]))
    assert f["spec"]["views"][0]["contour"]["binding_id"] == "source:0"
    assert "Phase" in "".join(svg.itertext())
    faces = [
        m
        for v in compile_plot(f)["views"]
        for layer in v["layers"]
        for m in layer["marks"]
        if m["type"] == "polygon"
    ]
    assert len(faces) == 2
    assert faces[1]["style"]["fill_opacity"] == 0.34
    assert faces[1]["style"]["fill_color"] == "#2b5c8f"
    colors = {part["color"].lower() for part in faces[0]["parts"]}
    assert colors and colors <= {
        p.get("fill", "").lower()
        for p in svg.findall(".//{*}path")
        if p.get("fill-opacity", "1") == "1"
    }


def test_envelope_opacity_limit(project):
    with pytest.raises(ValueError, match="fill.maximum_opacity"):
        create(project, layers=[dict(type="polygon", low="Y", high="Z", opacity=0.46)])


def test_bridges(project):
    f, svg, text = create(
        project, layers=[dict(type="scatter"), dict(type="bracket", x1=0, x2=2, y=3, text="***")]
    )
    assert "***" in text
    assert compile_plot(f)["scales"][1]["domain"][1] > 3
    assert f["spec"]["views"][0]["decorations"][0]["derived"]["inputs"] == ["source:0"]


def test_waterfall(project):
    f, svg, text = create(
        project,
        waterfall={"labels": "right"},
        layers=[dict(type="line", label="cold"), dict(type="line", label="hot", y="Z")],
    )
    assert "hot" in text
    assert f["datasets"]["source:1"]["columns"]["y"]["values"] == [3, 4, 3]
    ir = compile_plot(f)
    assert ir["datasets"]["source:1"]["columns"]["y"]["values"][0] == 3
    assert list(ir["display_curves"].values())[1]["curve"]["y"][0] > 3


def test_missing_and_saddles():
    assert list(mesh([(0, 0, 0), (1, 0, 2), (1, 1, 1)], None)) == []
    with pytest.raises(ValueError):
        list(mesh([(0, 0, 0), (0, 0, 1)], None))
    points = [(0, 0, 1), (1, 0, 2), (0, 1, 2), (1, 1, 2), (0.25, 0.25, 1)]
    assert len(list(mesh(points, [[0, 1, 2], [1, 2, 3]]))) == 2
    with pytest.raises(ValueError, match="Overlapping"):
        list(mesh(points, [[0, 1, 2], [4, 1, 3]]))
    columns = dict(
        x={"values": [0, 1, 1, 0]},
        y={"values": [0, 0, 1, 1]},
        z={"values": [0, 1, 0, 1], "label": "Z"},
    )
    fills, lines, _ = field(columns, {"levels": [0.6]})
    assert len(fills) == 3 and len(lines) == 2


def test_envelope(project):
    f, svg, _ = create(project, layers=[dict(type="polygon", low="Y", high="Z")])
    assert len(compile_plot(f)["datasets"]["source:0"]["columns"]["x"]["values"]) == 6
    assert len(f["datasets"]["source:0"]["columns"]["x"]["values"]) == 3


def test_bridge_fixed_conflict(project):
    f, _, _ = create(
        project, layers=[dict(type="line"), dict(type="bracket", x1=0, x2=2, y=3, text="*")]
    )
    from sciplot_core.current.figure import fit

    f["spec"]["scales"][1]["domain_rule"]["maximum"] = {"mode": "fixed", "value": 3}
    with pytest.raises(ValueError, match="headroom"):
        fit(f)


@pytest.mark.parametrize("mode", ["ternary", "polar"])
def test_projection(project, mode):
    from sciplot_core.study.source_data import rows

    (project / "prepared/abc.csv").write_text("A,B,C,Z\n1,1,8,2\n2,6,2,4\n7,1,2,6\n")
    if mode == "ternary":
        opts = dict(
            a="A",
            b="B",
            c="C",
            layers=[dict(type="contour", z="Z", triangles=[[0, 1, 2]]), dict(type="scatter")],
        )
    else:
        opts = dict(
            theta="A",
            r="B",
            polar=dict(unit="rad"),
            layers=[dict(type="polygon"), dict(type="line", closed=True)],
        )
    f, svg, text = create(
        project, coordinate=mode, source="prepared/abc.csv", panel_size="60x55", **opts
    )
    ir = compile_plot(f)
    _, _, w, h = ir["layout"]["panels"][0]["plot_mm"]
    assert w / h == pytest.approx(2 / 3**0.5 if mode == "ternary" else 1)
    rows = list(rows(f))
    assert rows[2] == ([1, 1, 8, 2] if mode == "ternary" else [1, 1])
    if mode == "polar":
        assert len(rows) == 5 and "90°" in text
    else:
        assert len(rows) == 5 and "100" in text
        import csv
        from io import StringIO
        from sciplot_core.current.publication import table

        channels = {}
        for row in csv.DictReader(StringIO(table(f).decode("utf-8-sig"))):
            channels.setdefault(row["dataset"], []).append(float(row["c"]))
        assert channels == {"source:0": [8, 2, 2], "source:1": [8, 2, 2]}
    assert handle(project, dict(op="deliver"))["verified"] == 1


def test_invalid_components():
    from sciplot_core.plot_grammar.coordinates import triangular

    for vals in [(0, 0, 0), (-1, 2, 4)]:
        with pytest.raises(ValueError):
            triangular(*vals)
    assert triangular(1, 1, 1) == pytest.approx((0.5, 1 / 3))


def test_vector_style_replay(project):
    from pathlib import Path
    from sciplot_core.current.figure import token
    from sciplot_core.study.source_data import rows
    import json

    path = Path.home() / ".sciplot/styles/Ink.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"extends": "minimal", "line.width_pt": 1.1}))
    original, _, _ = create(
        project,
        layers=[
            dict(type="line", sample_id="A"),
            dict(
                type="polygon",
                sample_id="B",
                derived=dict(inputs=[1], method="density", params={"bw": 0.4}),
            ),
        ],
    )
    assert len(list(rows(original))) == 5
    for theme in ("enclosed", "minimal", "Ink", "default"):
        q = handle(project, dict(op="propose", kind="revise", theme=theme))
        handle(project, dict(op="accept", proposal_id=q["proposal_id"]))
        if theme == "Ink":
            path.unlink()
        f = Study(project).document()[0]["figures"][0]
        assert token(f)["scientific_hash"] == token(original)["scientific_hash"]
        with Renderer() as worker:
            assert b'data-target="layer:' in previews.svg(Study(project), worker, "Fig1a")


def test_contour_color_range_is_display_only():
    cols = {
        "x": dict(values=[0, 1, 0, 1]),
        "y": dict(values=[0, 0, 1, 1]),
        "z": dict(label="Order", values=[0.0111, 0.35, 0.76, 0.998]),
    }
    cuts = [i / 10 for i in range(1, 10)]
    default = field(cols, dict(levels=cuts))[2]
    assert default["limits"] == [0.0111, *cuts, 0.998]
    key = field(cols, dict(levels=cuts, color_range=[0, 1]))[2]
    assert key["limits"] == [0, *cuts, 1] and len(key["colors"]) == 10
    assert cols["z"]["values"] == [0.0111, 0.35, 0.76, 0.998]
    for bounds in ([0.1, 1], [0, 0.9], [1, 0], [0], [False, 1], [0, float("inf")]):
        with pytest.raises(ValueError, match="color_range"):
            field(cols, dict(color_range=bounds))


def test_complete_csv_channels(project):
    from sciplot_core.current.publication import table
    import csv
    from io import StringIO

    def read(f):
        return list(csv.DictReader(StringIO(table(f).decode("utf-8-sig"))))

    f, _, _ = create(project, layers=[dict(type="polygon", low="Y", high="Z")])
    assert [float(r["upper"]) for r in read(f)] == [3, 4, 3]
