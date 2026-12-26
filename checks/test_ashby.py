"""Ashby overlays preserve measured sample counts and the printed geometry."""

import math
from xml.etree import ElementTree as ET

import pytest

from sciplot_core.current import figure, observations, project, public_data
from sciplot_core.studio_core.svg_interop_audit import audit
from sciplot_core.study.manuscript_ledger import panel_facts, dictionary
from test_modular_primitives import paint
from sciplot_core.plot_backends.managed import Renderer


@pytest.fixture(scope="module")
def worker():
    with Renderer() as renderer:
        yield renderer


def ashby(root, *, crowded=False):
    ref = root / "reference.csv"
    rows = [(14 + 13 * (i % 5), 38 + 12 * (i // 5)) for i in range(20)]
    if crowded:
        rows[1] = (14, 41.1)
        rows[2] = (14, 34.9)
        rows[3] = (16.1, 38)
        rows[4] = (11.9, 38)
    ref.write_text(
        "Density,Modulus,Tag,Paper\n"
        + "".join(f"{x},{y},R{i},[{i}] Journal\n" for i, (x, y) in enumerate(rows))
    )
    ours = root / "our.csv"
    ours.write_text("Density,Modulus,Tag\n78,78,This work\n")
    return dict(
        name="Fig1a",
        panel_size="120x85",
        bindings=dict(
            ours=dict(source=str(ours), sample_id="A"),
            lab=dict(source=str(ref), series_role="literature", sample_id="Published"),
        ),
        views=[
            dict(
                id="main",
                limits=dict(x=[0, 100], y=[0, 100]),
                layers=[
                    dict(
                        binding_id=k,
                        mappings=dict(x=0, y=1, text=2, **({"reference": 3} if k == "lab" else {})),
                        marks=[dict(type="point", style=dict(marker=m, marker_size_pt=1.8))],
                    )
                    for k, m in [("lab", "hexagon"), ("ours", "star")]
                ],
            )
        ],
    )


def test_benchmarks_are_not_specimens(tmp_path):
    f = figure.build(ashby(tmp_path), project.new(), {})
    assert [s["sample_id"] for s in observations.measured_sources(f)] == ["A"]
    assert all(s["sample_id"] == "A" for s in panel_facts(f))
    assert "Published" not in dictionary(dict(figures=[f]))
    data = list(public_data.sheet(f).rows())
    assert any("Literature Benchmarks" in str(r) for r in data)
    assert any("Reference / Material" in r for r in data)
    assert sum("[12] Journal" in r for r in data) == 1
    assert not any("R12" in r for r in data)


@pytest.mark.parametrize("crowded", [True, False])
def test_native_labels(tmp_path, worker, crowded):
    req = ashby(tmp_path, crowded=crowded)
    if not crowded:
        req["views"][0]["layers"][0]["point_labels"] = dict(mode="leader", font_size_pt=6)
    fig = figure.build(req, project.new(), {})
    _, raw = paint(worker, tmp_path / "out", fig)
    svg = ET.fromstring(raw)
    audit(svg)
    labels = svg.findall(".//{*}g[@data-kind='point_label']")
    assert len(labels) == 21
    assert {"".join(g.itertext()).strip() for g in labels} == {
        "This work",
        *(f"R{i}" for i in range(20)),
    }
    lines = svg.findall(".//{*}g[@data-kind='leader_line']")
    assert 0 < len(lines) <= 20
    if not crowded:
        assert len(lines) == 20
    assert all(g.get("data-target") == "layer:main:lab" for g in lines)
    assert all(g.find(".//{*}text") is not None for g in labels)
    for key in ["lab", "ours"]:
        shapes = svg.findall(f".//{{*}}g[@data-target='layer:main:{key}']/{{*}}path")
        shapes = [p for p in shapes if p.get("stroke-linejoin") == "miter"]
        assert len(shapes) == (20 if key == "lab" else 1) and all(
            p.get("d").endswith("Z") for p in shapes
        )


@pytest.mark.parametrize("log", [False, True])
def test_iso_rotation(tmp_path, worker, log):
    req = ashby(tmp_path)
    view = req["views"][0]
    view["decorations"] = [
        dict(
            id="ratio",
            type="iso_line",
            through=[10, 2],
            slope=1 if log else 0.2,
            text="E/ρ = 10 GPa cm³ g⁻¹",
            text_position=0.68,
            line_style="dashed",
            line_color="#7a7f87",
        )
    ]
    if log:
        view.update(x_scale="log", y_scale="log", limits=dict(x=[1, 100], y=[1, 100]))
        view["layers"] = view["layers"][1:]
        req["bindings"].pop("lab")
    fig = figure.build(req, project.new(), {})
    _, raw = paint(worker, tmp_path / "out", fig)
    root = ET.fromstring(raw)
    audit(root)
    label = root.find(".//{*}g[@data-target='decoration:main:ratio']/{*}text")
    assert label is not None and label.find("{*}tspan") is not None
    assert "italic" in ET.tostring(label, encoding="unicode")
    assert "transform" in label.attrib
    from sciplot_core.plot_backends.figure_plan import drawing_plan

    ir = figure.compile_plot(fig)
    nodes = drawing_plan(ir)
    text = next(
        n for n in nodes if n.get("semantic_id") == "decoration:main:ratio" and n["type"] == "label"
    )
    x, y, w, h = ir["layout"]["panels"][0]["plot_mm"]
    assert text["settings"]["angle"] == pytest.approx(
        math.degrees(math.atan2(-h * (1 if log else 0.2), w))
    )


def test_nonintersecting_iso(tmp_path):
    req = ashby(tmp_path)
    req["views"][0]["decorations"] = [dict(type="iso_line", p1=[0, 101], p2=[50, 106])]
    with pytest.raises(ValueError, match="outside"):
        figure.build(req, project.new(), {})


@pytest.mark.parametrize("slope", [0, 1, 2, -1])
def test_infinite_line_clipping_and_physical_offset(slope):
    from sciplot_core.plot_layout.decorations import iso_line

    sx = dict(domain=[0.1, 10], transform="log", direction="descending", quantity="density")
    sy = dict(sx, direction="ascending")
    p, q, t, angle = iso_line(dict(through=[1, 1], slope=slope), [sx, sy], [4, 5, 100, 45])
    assert -90 < angle <= 90
    assert angle == pytest.approx(math.degrees(math.atan2(45 * slope, 100)))
    assert math.dist(t, [54, 27.5]) == pytest.approx(1.1)
    for x, y in [p, q]:
        assert min(abs(x - 4), abs(x - 104), abs(y - 5), abs(y - 50)) < 1e-9
    assert iso_line(dict(p1=[1, 1], p2=[1, 2]), [sx, sy], [4, 5, 100, 45])[3] == 90


def test_literature_ordinary_and_pin(tmp_path, study_home):
    from sciplot_core.study import handle, Study

    handle(tmp_path, dict(op="init"))
    path = tmp_path / "prepared/lab.csv"
    path.write_text("Time (s),Signal (V),Tag,Paper\n1,4,A,[14]\n4,1,B,[19]\n")
    fig = dict(
        rule_id="ordinary_xy",
        panel_size="90x55",
        name="Fig1a",
        source="prepared/lab.csv",
        marks="point",
        x=0,
        y=1,
        text=2,
        reference=3,
        series_role="literature",
        marker="hexagon",
    )

    def submit(**args):
        entry = handle(tmp_path, dict(op="propose", **args))
        handle(tmp_path, dict(op="accept", proposal_id=entry["proposal_id"]))
        return Study(tmp_path).document()[0]["figures"][0]

    f = submit(kind="create", figures=[fig])
    assert not list(panel_facts(f))
    assert "[14]" in str(list(public_data.sheet(f).rows()))
    target = "layer:main:signal"
    handle(
        tmp_path,
        dict(
            op="context",
            selected_panel="Fig1a",
            add_pin=dict(target=target, label_row=0, x=0.5, y=0.5, text="move"),
        ),
    )
    pin = handle(tmp_path, dict(op="brief"))["context"]["panel_pins"]["Fig1a"][0]
    assert pin["resolved_target"]["label_row"] == 0
    latest = submit(kind="adjust", edits={"Fig1a": {target + ".label_offsets.0": [5, -4]}})
    assert latest["datasets"] == f["datasets"]
    assert latest["spec"]["views"][0]["layers"][0]["label_offsets"] == {"0": [5, -4]}


def test_rotated_ink_preserves_real_hits():
    from sciplot_core.plot_grammar.mark_geometry import Geometry
    from sciplot_core.plot_layout.point_labels import rotated_hit

    text = [0, 0, 20, 2, math.pi / 4]
    assert not rotated_hit(text, Geometry("path", ((4, -6), (6, -4))))
    assert rotated_hit(text, Geometry("path", ((-6, 6), (6, -6))))
    assert rotated_hit(text, Geometry("path", ((0, 1.5), (1, 2.5)), stroke_radius=0.2))
