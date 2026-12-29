"""Publication choices must be reversible and must never become observations."""

import pytest
from sciplot_core.current import figure, project
from sciplot_core.plot_grammar.mark_geometry import coordinates, layer_geometry
from sciplot_core.study import Study, source_data
from test_current_contracts import compile_table
from test_entrypoint_parity import stdio, study

RELAX = "rheology_stress_relaxation"
SWEEP = "rheology_frequency_sweep"
pytestmark = pytest.mark.usefixtures("study_home")


def scales(fig):
    return [s["transform"] for s in fig["spec"]["scales"]]


def test_explicit_and_legacy_scales_win_over_dynamic_range(tmp_path):
    text = "Time (s),G(t) (Pa)\n.1,1000\n1,100\n10,1"
    auto = compile_table(tmp_path, RELAX, text, x=0, y=1)
    for options in [
        dict(y_scale="linear"),
        dict(limits={"y": [0, 1050]}),
    ]:
        manual = compile_table(tmp_path, RELAX, text, x=0, y=1, **options)
        assert scales(manual) == ["log", "linear"]
        assert manual["datasets"] == auto["datasets"]
        assert list(source_data.rows(manual)) == list(source_data.rows(auto))
        assert figure.token(manual)["scientific_hash"] == figure.token(auto)["scientific_hash"]
    assert scales(auto) == ["log", "log"]


def test_positive_log_companion_keeps_negative_and_full_domain(tmp_path):
    text = "Time (s),G(t) (Pa)\n.1,70\n1,55\n2,-2\n3,36\n4,1"
    path = tmp_path / "aurora.csv"
    path.write_text(text)
    req = dict(
        name="Trace",
        panel_size="120x112.5",
        bindings={"sig": dict(source=str(path), x=0, y=1, sample_id="Spruce")},
        views=[
            dict(id="signed", rule_id=RELAX, bindings=["sig"], y_scale="linear"),
            dict(id="detail", rule_id=RELAX, bindings=["sig"], y_scale="log"),
        ],
    )
    fig = figure.build(req, project.new(), {})
    assert scales(fig) == ["log", "linear", "log", "log"]
    ir = figure.compile_plot(fig)
    a, b = [view["layers"][0] for view in ir["views"]]
    assert coordinates(ir, a)["y"] == [70, 55, -2, 36, 1]
    assert coordinates(ir, b)["y"] == [70, 55, None, 36, 1]
    assert [list(g.points) for g in layer_geometry(b, ir["datasets"]) if g.kind == "path"] == [
        [(0.1, 70), (1, 55)],
        [(3, 36), (4, 1)],
    ]
    assert fig["datasets"]["sig"]["columns"]["y"]["values"] == [70, 55, -2, 36, 1]
    assert list(source_data.rows(fig))[-3][:2] == [2, -2]


def test_singletons_between_log_gaps_are_visible_alongside_line_runs(tmp_path):
    text = "Time (s),G(t) (Pa)\n.1,70\n1,55\n2,-2\n3,36\n4,0\n5,1"
    fig = compile_table(tmp_path, RELAX, text, x=0, y=1, y_scale="log")
    assert len(fig["spec"]["views"][0]["layers"]) == 1
    ir = figure.compile_plot(fig)
    line, island = ir["views"][0]["layers"]
    assert [list(g.points) for g in layer_geometry(line, ir["datasets"]) if g.kind == "path"] == [
        [(0.1, 70), (1, 55)]
    ]
    assert [g.points[0] for g in layer_geometry(island, ir["datasets"]) if g.kind == "point"] == [
        (3, 36),
        (5, 1),
    ]
    assert not island["legend"]["visible"]
    assert line["marks"][0]["style"]["line_color"] == island["marks"][0]["style"]["marker_color"]
    assert fig["datasets"]["source:0"]["columns"]["y"]["values"] == [70, 55, -2, 36, 0, 1]


def test_cli_log_gaps_and_source_data_survive_export(tmp_path):
    from openpyxl import load_workbook
    from xml.etree import ElementTree as et
    import pymupdf

    study(tmp_path, op="init", title="Pine")
    file = tmp_path / "prepared/night.csv"
    data = "Time (s),G(t) (Pa)\n.1,110\n.5,55\n1,-3\n2,21\n5,2"
    file.write_text(data)
    req = dict(
        rule_id=RELAX, x=0, y=1, source="prepared/night.csv", panel_size="85x55", marks="point_line"
    )
    panels = [dict(name="All", **req), dict(name="Positive", **req, y_scale="log")]
    proposal = study(tmp_path, op="propose", kind="create", figures=panels)
    assert proposal["display_gaps"]["Positive"][0]["nonpositive_rows"] == [4]
    study(tmp_path, op="accept", proposal_id=proposal["proposal_id"])
    study(tmp_path, op="export", formats=["pdf", "svg"])
    signed, log = Study(tmp_path).document()[0]["figures"]
    assert signed["datasets"] == log["datasets"]
    assert list(source_data.rows(signed)) == list(source_data.rows(log))
    folder = tmp_path / "exports/submission"
    book = load_workbook(folder / "Source Data.xlsx", data_only=True)
    assert sum(v == -3 for ws in book for row in ws.values for v in row) >= 2
    pdf = folder / "figures/Fig1b.pdf"
    with pymupdf.open(pdf) as document:
        assert len(document) == 1 and document[0].get_text()
        assert document[0].rect.width * 25.4 / 72 == pytest.approx(85, abs=0.01)
    root = et.parse(pdf.with_suffix(".svg")).getroot()
    assert root.get("width") == "85mm"
    group = next(g for g in root.iter() if g.get("data-target", "").startswith("layer:"))
    assert [len(p.get("points").split()) for p in group.findall(".//{*}polyline")] == [2, 2]
    assert (tmp_path / "figures/Positive.png").read_bytes().startswith(b"\x89PNG")
    assert file.read_text() == data


@pytest.mark.parametrize("hi,scale", [(10, "linear"), (31.62277, "linear"), (31.62278, "log")])
def test_threshold(tmp_path, hi, scale):
    fig = compile_table(tmp_path, SWEEP, f"Frequency (Hz),tan δ (1)\n1,1\n2,2\n3,{hi}", x=0, y=1)
    assert scales(fig) == ["log", scale]


@pytest.mark.parametrize("q", ["G' (Pa)", "G'' (Pa)", "|η*| (Pa s)"])
def test_other_responses(tmp_path, q):
    fig = compile_table(tmp_path, "rheology_time_sweep", f"Time (s),{q}\n1,1\n2,3\n3,100", x=0, y=1)
    assert scales(fig) == ["linear", "log"]


def test_vgp_alias(tmp_path):
    for q in ("|η*| (Pa s)", "|G*| (Pa)"):
        fig = compile_table(
            tmp_path, "rheology_vgp", f"{q},Phase angle (°)\n1,13\n2,23\n3,55", x=0, y=1
        )
        assert fig["rule_id"] == "van_gurp_palmen"


@pytest.mark.parametrize("linked", [True, False])
def test_flagged_segments_and_island(tmp_path, linked):
    from test_scientific_modules import make

    text = "Sample,Frequency (Hz),tan δ (1),Status\n" + "".join(
        f"A,{i},{i / 10},{status}\n"
        for i, status in enumerate(["OK", "OK", "WMa", "", "OK", "WMa", "WMa"], 1)
    )
    text = text.rstrip("\n")
    if linked:
        _, (fig,) = make(
            tmp_path,
            {"q": text},
            [
                dict(
                    name="Flags",
                    rule_id=SWEEP,
                    table="q",
                    samples=["A"],
                    x="frequency",
                    y="tan",
                    quality_flag="Status",
                )
            ],
        )
    else:
        fig = compile_table(tmp_path, SWEEP, text, x=1, y=2)
    assert len(fig["spec"]["views"][0]["layers"]) == 1
    ir = figure.compile_plot(fig)
    main, flagged = ir["views"][0]["layers"]
    assert coordinates(ir, main)["x"] == [1, 2, None, 4, 5, None, None]
    assert coordinates(ir, flagged)["x"] == [None, None, 3, None, None, 6, 7]
    assert [
        list(p.points) for p in layer_geometry(flagged, ir["datasets"]) if p.kind == "path"
    ] == [[(6, 0.6), (7, 0.7)]]
    styles = {m["type"]: m["style"] for m in flagged["marks"]}
    assert styles["line"]["line_style"] == "dashed"
    assert styles["line"]["line_width_pt"] == styles["point"]["marker_line_width_pt"] == 0.5
    assert styles["line"]["line_opacity"] == styles["point"]["marker_opacity"] == 0.45
    assert styles["point"]["marker_fill_color"] == "#ffffff"
    assert [row[0] for row in list(source_data.rows(fig))[2:]] == list(range(1, 8))


def test_pending_unit_all_receipts(tmp_path):
    study(tmp_path, op="init")
    (tmp_path / "prepared/raw.csv").write_text("Time (s),Signal\n0,11\n1,25\n2,12")
    panels = [
        dict(name=n, rule_id="ordinary_xy", source="prepared/raw.csv", x=0, y=1) for n in ("A", "B")
    ]
    req = dict(
        kind="create", figures=panels, title="Review units", note="Unresolved", agent="Editor"
    )
    check, result = stdio(tmp_path, [("study_preflight", req), ("study_propose", req)])
    result = result["structuredContent"]
    pending = result["unresolved_units"]
    assert len(pending) == 1 and pending[0]["panels"] == ["A", "B"] and pending[0]["column"] == 1
    assert check["structuredContent"]["unresolved_units"] == pending
    study(tmp_path, op="accept", proposal_id=result["proposal_id"])
    for op in ("manuscript_ledger", "statistical_summary"):
        assert study(tmp_path, op=op)["unresolved_units"] == pending


def test_quality_real_export(tmp_path):
    from xml.etree import ElementTree

    study(tmp_path, op="init")
    source = tmp_path / "prepared/input.csv"
    source.write_text(
        "Frequency (Hz),tan δ (1),Status\n1,.01,WMa\n2,.015,WMa\n3,.1,OK\n4,.3,OK\n5,.7,OK"
    )
    req = dict(name="Sweep", rule_id=SWEEP, x=0, y=1, source="prepared/input.csv")
    assert (
        study(tmp_path, op="table_inspect", rule_id=SWEEP, source="prepared/input.csv", x=0, y=1)[
            "axes"
        ]["y"]["scale"]
        == "log"
    )
    draft = study(tmp_path, op="propose", kind="create", figures=[req])
    assert draft["display_gaps"]["Sweep"][0]["flagged_rows"] == [2, 3]
    study(tmp_path, op="accept", proposal_id=draft["proposal_id"])
    study(tmp_path, op="export", formats=["pdf", "svg"])
    svg = next((tmp_path / "exports/submission/figures").glob("*.svg"))
    markup = ElementTree.parse(svg)
    from benchmarks.sciplot_bench.vector_ink import check_solid_svg

    weak, steady = markup.findall(".//{*}polyline")
    colors = {steady.get("stroke")}
    assert weak.get("stroke") in colors
    check_solid_svg(markup, colors, flags=True)
    with pytest.raises(AssertionError, match="Dashed measurement"):
        check_solid_svg(markup, colors)
    steady.set("stroke-dasharray", weak.get("stroke-dasharray"))
    with pytest.raises(AssertionError, match="Dashed measurement"):
        check_solid_svg(markup, colors, flags=True)
