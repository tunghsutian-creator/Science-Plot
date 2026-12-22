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
    if "low" not in kw["layers"][0]:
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
    f, svg, _ = create(
        project,
        layers=[
            dict(type="contour", source="prepared/xy.csv", z="Z", levels=[2, 3, 4, 5]),
            dict(type="polygon"),
            dict(type="annotation", at=[1, 1], text="Phase"),
        ],
    )
    assert f["composition"]["field"] == "source:0"
    assert "Phase" in "".join(svg.itertext())


def test_bridges(project):
    f, svg, text = create(
        project, layers=[dict(type="scatter"), dict(type="bracket", x1=0, x2=2, y=3, text="***")]
    )
    assert "***" in text
    assert compile_plot(f)["scales"][1]["domain"][1] > 3
    assert "decoration:0" in f["composition"]["dependencies"]


def test_waterfall(project):
    f, svg, text = create(
        project,
        waterfall={"labels": "right"},
        layers=[dict(type="line", label="cold"), dict(type="line", label="hot", y="Z")],
    )
    assert "hot" in text
    assert f["datasets"]["source:1"]["columns"]["y"]["values"] == [3, 4, 3]
    assert compile_plot(f)["datasets"]["source:1"]["columns"]["y"]["values"][0] > 3


def test_missing_and_saddles():
    assert list(mesh([(0, 0, 0), (1, 0, 2), (1, 1, 1)], None)) == []
    with pytest.raises(ValueError):
        list(mesh([(0, 0, 0), (0, 0, 1)], None))
    columns = dict(
        x={"values": [0, 1, 1, 0]},
        y={"values": [0, 0, 1, 1]},
        z={"values": [0, 1, 0, 1], "label": "Z"},
    )
    fills, lines, _ = field(columns, {"levels": [0.6]})
    assert len(fills) == 2 and len(lines) == 2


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
