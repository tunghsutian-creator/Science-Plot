"""Campaign 2: scientific units, physical metrics and independent journal policy."""

import json
import pytest
from jsonschema import Draft202012Validator

from sciplot_core.current import figure, project, publication, print_review, service
from sciplot_core.rendering_contract import registry
from sciplot_core.rendering_contract.schema import rendering_contract_schema
from sciplot_core.study import composer, plate_labels


def build(tmp_path, data, **options):
    path = tmp_path / "points.csv"
    path.write_text(data)
    return figure.build(
        dict(
            {"rule_id": "ordinary_xy", "source": str(path), "x": 0, "y": 1, "panel_size": "90x55"},
            **options,
        ),
        project.new(),
        {},
    )


def test_dimension_validation_keeps_original_numbers(tmp_path):
    for unit in ("mm", "Å", "nm", "cm", "m", "µm"):
        fig = build(
            tmp_path, f"Wavelength ({unit}),Absorbance (a.u.)\n2,1\n4,3\n", rule_id="uvvis_spectrum"
        )
        assert fig["datasets"]["source:0"]["columns"]["x"]["values"] == [2, 4]
        assert fig["spec"]["scales"][0]["unit"] == unit
    with pytest.raises(ValueError, match="Convert externally"):
        build(tmp_path, "Wavelength (keV),Absorbance (a.u.)\n1,2\n2,3\n", rule_id="uvvis_spectrum")


@pytest.mark.parametrize("limits", [{}, {"x": [-2, 2], "y": [-2, 2]}, {"x": [-2, 2]}])
def test_semicircle(tmp_path, limits):
    fig = build(tmp_path, "Real (Ω),Imag (Ω)\n-1,0\n0,1\n1,0\n", aspect="equal", limits=limits)
    ir = figure.compile_plot(fig)
    assert ir["views"][0]["aspect"] == "equal"
    _, _, w, h = ir["layout"]["panels"][0]["plot_mm"]
    x, y = [s["domain"] for s in ir["scales"]]
    assert abs(w / (x[1] - x[0]) - h / (y[1] - y[0])) < 1e-4
    for scale in ir["scales"]:
        if scale["dimension"] in limits:
            assert scale["domain"] == limits[scale["dimension"]]
    with publication.worker() as renderer:
        assert (
            publication.render(fig, tmp_path, False, renderer, svg=True)["scientific_audit"]
            == "passed"
        )


def test_physical_aspect(tmp_path):
    fig = build(tmp_path, "x,y\n0,0\n10,1\n", aspect=1.25)
    w, h = figure.compile_plot(fig)["layout"]["panels"][0]["plot_mm"][2:]
    assert w / h == pytest.approx(1.25)


def test_ordered_branches(tmp_path):
    from sciplot_core.current.observations import channels
    from sciplot_core.plot_backends.figure_marks import mark_geometry

    fig = build(
        tmp_path,
        "x,y,Cycle,Branch\n0,0,1,up\n1,1,1,up\n1,1,1,down\n0,0,1,down\n0,0,2,up\n1,2,2,up\n",
        cycle=2,
        branch=3,
        trajectory=True,
        marks="line",
    )
    ir = figure.compile_plot(fig)
    view = ir["views"][0]
    layer = view["layers"][0]
    paths = mark_geometry(ir, view, layer, layer["marks"][0])
    assert [p["xData"] for p in paths] == [[0, 1], [1, 0], [0, 1]]
    assert paths[-1]["PlotLine/transparency"] > paths[0].get("PlotLine/transparency", 0)
    columns = channels(fig["datasets"]["source:0"], fig["sources"][0])
    assert columns["branch_id"]["values"] == ["up", "up", "down", "down", "up", "up"]
    with publication.worker() as renderer:
        assert (
            publication.render(fig, tmp_path, False, renderer, svg=True)["publication_qa"]
            == "passed"
        )


@pytest.mark.parametrize(
    "cid",
    [
        registry.HOUSE_ID,
        *registry.PRESETS,
        registry.LEGACY_HOUSE_ID,
        *registry.LEGACY_PRESETS,
        registry.COMPOSITION_CONTRACT_ID,
    ],
)
def test_clean_style_in_v4_container(cid):
    data = registry.load_contract(cid)
    assert data["kind"] == "sciplot_visual_theme_v4" and data["schema_version"] == 4
    assert not any(
        k in json.dumps(data) for k in ("source_file", "source_symbol", "adapter_baseline", "notes")
    )
    if "line.width_pt" in data["properties"]:
        data["properties"]["line.width_pt"] = "1.0"
        assert not Draft202012Validator(rendering_contract_schema()).is_valid(data)


@pytest.mark.parametrize(
    ("name", "width", "letter"),
    [("nature", 88, "a"), ("wiley", 84, "a)"), ("acs", 82.5, "A"), ("elsevier", 90, "a")],
)
def test_journal(tmp_path, name, width, letter):
    doc = project.new()
    path = tmp_path / "source.csv"
    path.write_text("x,y\n1,2\n2,3\n")
    service.assemble(
        doc,
        dict(paper=dict(theme="minimal", journal=name)),
        [dict(name="Panel", rule_id="ordinary_xy", source=str(path), x=0, y=1)],
    )
    fig = doc["figures"][0]
    assert fig["spec"]["layout"]["width_mm"] == width
    assert fig["spec"]["rendering_contract"]["contract_id"] == "sciplot-minimal-v5"
    assert not print_review.canvas(fig)
    style = plate_labels.style(doc)
    assert plate_labels.format_label("a", style) == letter
    grid = [dict(id="a", panels=["Panel"])]
    composer.compose(grid, "a", [dict(kind="panel", panel="Panel", col=0, row=0)], doc)
    assert composer.items(grid[0])[0][1]["box_mm"][2] == width
    if name == "nature":
        axis = figure.compile_plot(fig)["views"][0]["axes"][0]["style"]
        assert axis["font_size_pt"] == 6.5 and axis["tick_font_size_pt"] == 6
    with publication.worker() as renderer:
        assert (
            publication.render(fig, tmp_path, False, renderer, svg=True)["publication_qa"]
            == "passed"
        )


@pytest.mark.parametrize(
    "fields",
    [
        dict(aspect=-1),
        dict(aspect=True),
        dict(aspect="equal", x_scale="log"),
        dict(aspect="equal", limits={"x": [1, 2]}),
    ],
)
def test_no_invalid_aspect_or_hidden_rows(tmp_path, fields):
    with pytest.raises(ValueError):
        build(tmp_path, "x,y\n1,1\n2,2\n3,1\n", **fields)


def test_journal_advice_and_toc(tmp_path):
    from sciplot_core.rendering_contract.journals import apply

    fig = build(tmp_path, "x,y\n1,2\n2,3\n", marks="line")
    fig["spec"]["views"][0]["layers"][0]["marks"][0]["style"]["line_width_pt"] = 0.2
    apply(fig["spec"], "nature")
    fig["spec"]["views"][0]["axes"][0]["style"]["font_size_pt"] = 8
    assert {v["code"] for v in print_review.canvas(fig)} == {
        "journal_canvas",
        "journal_line",
        "journal_type",
    }
    assert print_review.advice(fig, preflight=True) == print_review.canvas(fig)
    doc = project.new()
    doc["paper"] = dict(journal="acs", samples={}, units={})
    toc = figure.build(
        dict(
            rule_id="ordinary_xy", source=str(tmp_path / "points.csv"), x=0, y=1, panel_size="toc"
        ),
        doc,
        {},
    )
    assert toc["declaration"]["panel_size"] == "82.5x44.5"
    assert not print_review.canvas(toc)


def test_journal_switch_and_workbook(tmp_path, study_home):
    from test_workbench_3_0 import cli
    from openpyxl import load_workbook
    from sciplot_core.study import Study

    cli(tmp_path, "init", title="Ordered branches")
    (tmp_path / "prepared" / "loop.csv").write_text(
        "x,y,Cycle,Branch\n0,0,1,up\n1,1,1,up\n1,1,1,down\n0,0,1,down\n0,0,2,up\n1,2,2,up\n"
    )
    panel = dict(
        name="Loop",
        rule_id="ordinary_xy",
        source="prepared/loop.csv",
        x=0,
        y=1,
        cycle=2,
        branch=3,
        marks="line",
        aspect="equal",
        trajectory=dict(subsequent_style="dashed"),
    )

    def review(**request):
        pending = cli(tmp_path, "propose", **request)
        cli(tmp_path, "accept", proposal_id=pending["proposal_id"])

    review(kind="create", paper=dict(journal="nature", theme="enclosed"), figures=[panel])
    review(kind="compose", group="Fig1", cells=[dict(kind="panel", panel="Loop", row=0, col=0)])
    review(kind="revise", journal="acs")
    state, _, doc, _ = Study(tmp_path).snapshot()
    assert doc["paper"]["theme"] == "enclosed"
    assert composer.items(state["grid"][0])[0][1]["box_mm"][2] == 82.5
    cli(tmp_path, "export", formats=["pdf", "svg"])
    workbook = load_workbook(tmp_path / "exports/submission/Source Data.xlsx")
    rows = list(workbook.active.values)
    assert rows[1] == ("x", "y", "Cycle", "Branch")
    assert rows[-3:] == [(0, 0, 1, "down"), (0, 0, 2, "up"), (1, 2, 2, "up")]
    workbook.close()
