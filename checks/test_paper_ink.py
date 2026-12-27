"""Paper identity and native display-only geometry, measured against real ink."""

from xml.etree import ElementTree as ET

import pytest

from sciplot_core.current import figure, project, service, public_data, publication, color_review
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.policy.visual_identity import field_palette
from sciplot_core.rendering_contract import contract_value
from sciplot_core.studio_core.svg_interop_audit import audit
from test_view_graph import synthetic


def line(root, **options):
    path = root / "steps.csv"
    path.write_text("Time (s),Output (V)\n0,2\n2,4\n4,3\n")
    return dict(
        name="Fig1a",
        rule_id="ordinary_xy",
        panel_size="90x55",
        source=str(path),
        x=0,
        y=1,
        marks="line",
        **options,
    )


def build(req):
    return figure.build(req, project.new(), {})


def render(fig, root):
    with publication.worker() as worker:
        result = publication.render(fig, root, False, worker, svg=True, watch={})
    assert result["publication_qa"] == result["scientific_audit"] == "passed"
    assert result["measurement"]["dpi"] == 720
    svg = ET.parse(root / "figure.svg").getroot()
    audit(svg)
    return svg


def test_custom_palette_review_and_replay(tmp_path):
    req = synthetic(tmp_path)["column"]
    for sample in req["samples"].values():
        del sample["color"]
    colors = ["#FF0000", "#00A000"]
    doc = project.new()
    [fig], _, _ = service.assemble(doc, dict(paper=dict(palette=colors)), [req])
    codes = {w["code"] for w in color_review.review(fig, doc)["soft_warnings"]}
    assert "off_palette_color" not in codes and "cvd_indistinguishable_series" in codes
    file = tmp_path / "Paper.sciplot"
    project.save(file, doc, None)
    (tmp_path / "curve.csv").unlink()
    replay, _ = project.read(file)
    other = replay["figures"][0]
    assert figure.compile_plot(fig) == figure.compile_plot(other)
    assert [
        layer["marks"][0]["style"]["line_color"].upper()
        for layer in figure.compile_plot(other)["views"][0]["layers"]
    ] == colors


@pytest.mark.parametrize(
    "palette",
    [
        "nature_npg",
        "science_aaas",
        "acs_vivid",
        "wiley_clean",
        "lancet_clinical",
        "paired_10",
        "warm_cool_6",
        "control_first_bright",
        "tol_bright",
        "okabe_ito",
    ],
)
def test_paper_palette_and_precedence(tmp_path, palette):
    req = synthetic(tmp_path)["column"]
    req["samples"]["A"].pop("color")
    req["samples"]["B"].pop("color")
    paper = dict(palette=palette, samples=dict(A=dict(marker="circle", color="#123456")))
    [fig], _, _ = service.assemble(project.new(), dict(paper=paper), [req])
    binding = fig["spec"]["rendering_contract"]
    assert contract_value("palette.id", binding) == palette
    assert [
        layer["marks"][0]["style"]["line_color"].lower()
        for layer in figure.compile_plot(fig)["views"][0]["layers"]
    ] == ["#123456", contract_value("palette.colors", binding)[1].lower()]


@pytest.mark.parametrize(
    "palette", [["#abcdef"], ["#123456", "#abc"], ["#abc123", "#ABC12300"], ["#123456"] * 17, "bad"]
)
def test_strict_paper_palette(tmp_path, palette):
    with pytest.raises(ValueError, match="palette"):
        service.assemble(project.new(), dict(paper=dict(palette=palette)), [line(tmp_path)])


@pytest.mark.parametrize(
    "name",
    "viridis sciplot_cividis plasma inferno ylgnbu coolwarm blue_white_red grayscale".split(),
)
def test_field_palette(tmp_path, name):
    frozen = field_palette(name)
    assert len(frozen["sha256"]) == 64 and len(frozen["colors"]) >= 2
    build(line(tmp_path, field_palette=name))


@pytest.mark.parametrize(
    "mode,xs,ys",
    [
        ("step-post", [0, 2, 2, 4, 4], [2, 2, 4, 4, 3]),
        ("step-pre", [0, 0, 2, 2, 4], [2, 4, 4, 3, 3]),
        ("step-mid", [0, 1, 1, 2, 3, 3, 4], [2, 2, 4, 4, 4, 3, 3]),
    ],
)
def test_native_steps_only(tmp_path, mode, xs, ys):
    fig = build(line(tmp_path, interpolation=mode))
    ir = figure.compile_plot(fig)
    [node] = [
        n["settings"]
        for n in drawing_plan(ir)
        if n["type"] == "xy" and not n["settings"].get("PlotLine/hide")
    ]
    assert node["xData"] == xs and node["yData"] == ys
    assert list(public_data.sheet(fig).rows())[-3:] == [[0, 2], [2, 4], [4, 3]]
    assert next(iter(fig["datasets"].values()))["columns"]["x"]["values"] == [0, 2, 4]


def test_native_area_grid_and_gaps(tmp_path):
    req = line(
        tmp_path,
        axes=dict(tick_direction="in", grid_lines=True, y=dict(tick_direction="out")),
        interpolation="step-post",
        area_fill=dict(enabled=True, baseline="axis_min", opacity=0.18),
    )
    (tmp_path / "steps.csv").write_text("Time (s),Output (V)\n0,2\n1,4\n2,\n3,1\n4,3\n")
    fig = build(req)
    ir = figure.compile_plot(fig)
    assert [a["style"]["tick_direction"] for a in ir["views"][0]["axes"]] == ["in", "out"]
    svg = render(fig, tmp_path)
    assert svg.find(".//{*}g[@data-kind='grid']") is not None
    fills = [p for p in svg.findall(".//{*}path") if p.get("fill-opacity") == "0.18"]
    assert len(fills) == 2
    assert len(next(iter(fig["datasets"].values()))["columns"]["y"]["values"]) == 5


@pytest.mark.parametrize("mode,count", [("box", 4), ("corners", 6)])
def test_native_zoom_callouts(tmp_path, mode, count):
    req = synthetic(tmp_path)["zoom"]
    req["views"][1]["zoom"]["callout"] = mode
    svg = render(build(req), tmp_path)
    g = svg.find(".//{*}g[@data-kind='zoom_callout'][@data-target='view:zoom']")
    assert g is not None and len(g.findall(".//{*}path")) == count
    assert all(p.get("stroke-dasharray") for p in g.findall(".//{*}path"))


def test_area_opacity_limit(tmp_path):
    with pytest.raises(ValueError, match="opacity"):
        build(line(tmp_path, area_fill=dict(opacity=0.46)))


@pytest.mark.usefixtures("study_home")
def test_study_palette_and_adjust(tmp_path):
    from sciplot_core.study import Study, handle, mcp, manuscript_ledger
    import json

    study = Study(tmp_path)
    study.init("Curve")
    req = line(tmp_path / "prepared", interpolation="step-mid", axes=dict(grid_lines=False))
    req["source"] = "prepared/steps.csv"
    result = mcp.call(
        tmp_path,
        None,
        dict(
            name="sciplot_study_propose",
            arguments=dict(
                kind="create", paper_config=dict(palette=["#264653", "#E76F51"]), figures=[req]
            ),
        ),
    )
    assert not result["isError"], result
    handle(
        tmp_path,
        dict(op="accept", proposal_id=json.loads(result["content"][0]["text"])["proposal_id"]),
    )
    changed = handle(
        tmp_path,
        dict(
            op="propose",
            kind="adjust",
            edits={
                "Fig1a": {
                    "view:main.axes": {"tick_direction": "in", "grid_lines": True},
                    "axis:main:y.tick_direction": "out",
                }
            },
        ),
    )
    handle(tmp_path, dict(op="accept", proposal_id=changed["proposal_id"]))
    fig = study.document()[0]["figures"][0]
    view = figure.compile_plot(fig)["views"][0]
    assert view["axes"][0]["style"]["tick_direction"] == "in"
    assert view["axes"][1]["style"]["tick_direction"] == "out"
    assert all(a["grid_lines"] for a in view["axes"])
    assert {f["point_count"] for f in manuscript_ledger.panel_facts(fig)} == {3}
    assert view["layers"][0]["marks"][0]["style"]["line_color"].upper() == "#264653"


def test_explicit_layer_display_and_color(tmp_path):
    req = line(tmp_path)
    req.pop("marks")
    req.update(
        rule_id="composite_plot",
        sample_id="A",
        layers=[
            dict(
                type="line",
                style=dict(interpolation="step-pre", line_color="#165496"),
                area_fill=True,
            )
        ],
    )
    [fig], _, _ = service.assemble(
        project.new(),
        dict(
            paper=dict(palette="acs_vivid", samples={"A": {"color": "#B41432", "marker": "circle"}})
        ),
        [req],
    )
    mark = figure.compile_plot(fig)["views"][0]["layers"][0]["marks"][0]
    assert mark["style"]["line_color"] == "#165496"
    assert mark["interpolation"] == "step-pre" and mark["area_fill"]["opacity"] == 0.18
    render(fig, tmp_path)
