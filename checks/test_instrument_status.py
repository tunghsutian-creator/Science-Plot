"""Status evidence is independent of print density and of the steady curve."""

from itertools import combinations
from math import dist
from openpyxl import load_workbook
import pytest
import pymupdf
from benchmarks.sciplot_bench.vector_ink import close, outer

from sciplot_core.current import display_gaps, figure
from sciplot_core.plot_backends.physical_markers import physical_marker_occurrence
from sciplot_core.plot_grammar.mark_geometry import coordinates
from sciplot_core.study import Study
from test_current_contracts import compile_table
from test_entrypoint_parity import study
from test_table_inspect import inspect

pytestmark = pytest.mark.usefixtures("study_home")
RULE = "rheology_temperature_sweep"


def sweep(codes):
    return "Temperature (°C),G′ (Pa),Status\n" + "".join(
        f"{30 + i / 10:.1f},{500 + i},{code}\n" for i, code in enumerate(codes)
    )


def test_normal_controls_stay_on_the_main_trace(tmp_path):
    codes = [
        "TruStrain™",
        "Dy_auto",
        "AR+",
        "TruStrain / AR+",
        "Dy_auto; WMa",
        "clipped",
        "超限",
        "OK",
        "Mode B",
    ]
    study(tmp_path, op="init")
    (tmp_path / "prepared/a.csv").write_text(sweep(codes))
    result = inspect(tmp_path, rule_id=RULE, x=0, y=1)
    (status,) = result["instrument_status"]
    assert status["column"] == 2 and status["warning_rows"] == [6, 7, 8]
    assert set(status["controls"]) == set(codes[:4])
    assert status["unclassified"] == ["Mode B"]
    fig = compile_table(tmp_path, RULE, sweep(codes).strip(), x=0, y=1)
    assert fig["sources"][0]["quality_flag"]["values"] == codes
    assert display_gaps.flagged(fig["sources"][0]) == {4, 5, 6}
    ir = figure.compile_plot(fig)
    a, b = ir["views"][0]["layers"]
    assert coordinates(ir, a)["y"] == [500, 501, 502, 503, None, None, None, 507, 508]
    assert coordinates(ir, b)["y"] == [None] * 4 + [504, 505, 506, None, None]


@pytest.mark.parametrize(
    "codes",
    [
        ["WMa"] * 300,
        ["OK"] * 15 + ["clipped"] * 300 + ["AR+"] * 30,
        ["OK"] * 2 + ["WMa"] * 9 + ["OK"] + ["WMa"] * 300 + ["OK"] * 20,
    ],
)
def test_dense_warning_spacing_on_every_occurrence(tmp_path, codes):
    fig = compile_table(tmp_path, RULE, sweep(codes).strip(), x=0, y=1, panel_size="60x55")
    ir = figure.compile_plot(fig)
    view = ir["views"][0]
    weak = view["layers"][-1]
    line, point = weak["marks"]
    assert line["style"]["line_style"] == "dashed"
    assert point["style"]["marker_density"] == "physical"
    selection = physical_marker_occurrence(ir, view)
    glyphs = [g for g in selection.glyphs if g.representative.layer_id == weak["id"]]
    assert 1 < len(glyphs) < 30
    for a, b in combinations(glyphs, 2):
        assert dist((a.x_mm, a.y_mm), (b.x_mm, b.y_mm)) >= 1.5 * (a.radius_mm + b.radius_mm)
    assert sum(v is not None for v in coordinates(ir, weak)["y"]) == sum(
        v in ("WMa", "clipped") for v in codes
    )


def test_three_warning_points_and_full_workbook(tmp_path):
    study(tmp_path, op="init")
    code = ["Dy_auto WMa"] * 3 + ["AR+"] * 6
    dense = ["TruStrain™"] * 8 + ["WMa"] * 300 + [""] + ["Dy_auto"] * 8
    panels = []
    for name, codes in (("Short", code), ("Dense", dense)):
        rel = f"prepared/{name}.csv"
        (tmp_path / rel).write_text(sweep(codes))
        panels.append(dict(name=name, source=rel, rule_id=RULE, x=0, y=1))
    result = study(tmp_path, op="preflight", measure=True, kind="create", figures=panels)
    assert result["status"] == "ready"
    proposal = study(tmp_path, op="propose", kind="create", figures=panels)
    assert proposal["display_gaps"]["Short"][0]["flagged_rows"] == [2, 3, 4]
    assert proposal["display_gaps"]["Dense"][0]["flagged_count"] == 300
    study(tmp_path, op="accept", proposal_id=proposal["proposal_id"])
    short, _ = Study(tmp_path).document()[0]["figures"]
    ir = figure.compile_plot(short)
    view = ir["views"][0]
    mark = view["layers"][-1]["marks"][-1]
    st = mark["style"]
    assert (
        st["marker_line_width_pt"] == 0.5
        and st["marker_fill_color"] == "#ffffff"
        and st["marker_opacity"] == 0.45
    )
    assert 2 * st["marker_size_pt"] + 0.5 == pytest.approx(3.8)
    assert physical_marker_occurrence(ir, view).indices(mark["id"]) == (0, 1, 2)
    study(tmp_path, op="export", formats=["pdf", "svg"])
    out = tmp_path / "exports/submission"
    for suffix in (".svg", ".pdf"):
        for name in ("Fig1a", "Fig1b"):
            with pymupdf.open(out / "figures" / (name + suffix)) as doc:
                faint = [
                    p["rect"]
                    for p in doc[0].get_drawings()
                    if (
                        (p["color"] and close(p["stroke_opacity"], 0.45))
                        or (p["fill"] and close(p["fill_opacity"], 0.45))
                    )
                    and close(outer(p), 3.8)
                ]
                if name == "Fig1a":
                    assert len(faint) == 3
                else:
                    assert 1 < len(faint) < 30
                centers = [((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2) for r in faint]
                assert min(dist(a, b) for a, b in combinations(centers, 2)) >= 1.5 * 3.8
    book = load_workbook(out / "Source Data.xlsx", read_only=True)
    try:
        for sheet, codes in zip(book, [code, dense], strict=True):
            _, header, *rows = sheet.values
            assert header[2] == "Status"
            assert [r[1] for r in rows] == list(range(500, 500 + len(codes)))
            assert [(r[2] if len(r) > 2 else None) or "" for r in rows] == codes
    finally:
        book.close()


def test_old_flags_replay_verbatim(tmp_path):
    fig = compile_table(tmp_path, RULE, sweep(["AR+"] * 10 + ["WMa"] * 20).strip(), x=0, y=1)
    flags = fig["sources"][0]["quality_flag"]
    flags.pop("policy", None)
    assert len(display_gaps.flagged(fig["sources"][0])) == 30
    mark = figure.compile_plot(fig)["views"][0]["layers"][0]["marks"][-1]
    assert mark["style"]["marker_density"] == "manual"


def test_close_status_runs_are_visible_and_reported_at_print_size(tmp_path):
    from sciplot_core.current.print_review import advice

    series = []
    for sample, delta in zip("ABC", (0, 2, 4), strict=True):
        source = tmp_path / f"{sample}.csv"
        source.write_text(
            "Temperature (°C),G′ (Pa),Status\n"
            f"10,10,OK\n20,{60 + delta},WMa\n30,{70 + delta},WMa\n40,100,OK\n"
        )
        series.append(dict(source=str(source), x=0, y=1, sample_id=sample, label=sample))
    from test_paper_ink import build

    fig = build(
        dict(name="Sweep", rule_id=RULE, series=series, y_scale="linear", panel_size="90x55")
    )
    ir = figure.compile_plot(fig)
    view = ir["views"][0]
    selection = physical_marker_occurrence(ir, view)
    statuses = [
        m for layer in view["layers"] for m in layer["marks"] if "min_separation_diameters" in m
    ]
    assert len(statuses) == 3
    assert [selection.indices(m["id"]) for m in statuses] == [(1, 2)] * 3
    assert all(
        m["style"]["marker_opacity"] == 1 and m["style"]["marker_fill_color"] == "#ffffff"
        for m in statuses
    )
    assert any(
        item["code"] == "crowded_markers" and item["distance_mm"] < 1
        for item in advice(fig, preflight=True)
    )


def test_warning_display_keeps_status_evidence_and_true_gaps(tmp_path):
    from sciplot_core.current import project, service, view_graph
    from sciplot_core.plot_grammar.mark_geometry import layer_geometry
    from sciplot_core.study import source_data

    path = tmp_path / "scan.csv"
    path.write_text(
        "Time (s),Stress (MPa),Status\n1,1,AR+\n2,2,OK\n3,3,clipped\n4,4,overload\n"
        "5,5,TruStrain™\n6,6,Dy_auto\n7,-1,OK\n8,8,OK\n9,9,OK\n10,,OK\n11,11,OK\n12,12,OK\n"
    )
    panels = []
    for mode in (None, "continuous", "isolated"):
        layer = dict(binding_id="scan", marks="line")
        if mode:
            layer["warning_display"] = mode
        view = dict(
            id="main", rule_id="ordinary_xy", y_scale="log", interpolation="linear", layers=[layer]
        )
        panels.append(
            dict(
                name=mode or "default",
                bindings=dict(scan=dict(source=str(path), x=0, y=1)),
                views=[view],
            )
        )
    doc = project.new()
    figs, _, _ = service.assemble(doc, {}, panels)
    assert len({figure.token(f)["scientific_hash"] for f in figs}) == 1
    assert len({figure.token(f)["presentation_hash"] for f in figs}) == 3
    for fig in figs:
        assert list(source_data.rows(fig)) == list(source_data.rows(figs[0]))
        receipt = display_gaps.receipt([fig])
        (info,) = receipt["display_gaps"][fig["name"]]
        assert info["flagged_rows"] == [4, 5] and info["nonpositive_rows"] == [8]
        note = receipt["quality_notes"][fig["name"]]
        assert note["codes"] == ["clipped", "overload"]
        ir = figure.compile_plot(fig)
        main, *extra = ir["views"][0]["layers"]
        runs = [len(p.points) for p in layer_geometry(main, ir["datasets"]) if p.kind == "path"]
        if fig["name"] == "continuous":
            assert runs == [6, 2, 2] and not extra and "main trace" in note["message"]
        else:
            assert runs == [2, 2, 2, 2]
            (weak,) = extra
            assert coordinates(ir, weak)["y"] == [None, None, 3, 4] + [None] * 8
            default = fig["name"] == "default"
            assert [m["type"] for m in weak["marks"]] == (
                ["line", "point"] if default else ["point"]
            )
            assert ("dashed" in note["message"]) == default

    path.write_text("Time (s),Stress (MPa),Status\n1,1,OK\n2,2,fault\n3,3,AR+\n")
    patch = dict(bindings=dict(scan=dict(source=str(path))))
    view_graph.rebind(figs[1], doc, patch, {})
    figure.fit(figs[1])
    assert display_gaps.receipt([figs[1]])["display_gaps"]["continuous"][0]["flagged_rows"] == [3]
    assert list(source_data.rows(figs[1]))[-2] == [2, 2, "fault"]
    assert len(figure.compile_plot(figs[1])["views"][0]["layers"]) == 1
    path.write_text(path.read_text().replace("Status", "Instrument code"))
    with pytest.raises(ValueError, match="status column"):
        view_graph.rebind(figs[1], doc, patch, {})


@pytest.mark.parametrize("rule", ["ordinary_xy", "geometry"])
def test_trace_status_modes_on_the_same_frozen_rows(tmp_path, rule):
    from sciplot_core.current import project, view_graph
    from sciplot_core.plot_grammar.mark_geometry import layer_geometry
    from sciplot_core.study import source_data, handle

    study(tmp_path, op="init")
    path = tmp_path / "prepared/scan.csv"
    path.write_text(
        "Time (s),Stress (MPa),Status\n1,1,AR+\n2,2,ok\n3,3,WMa\n4,4,overload\n"
        "5,5,ok\n6,6,ok\n7,,ok\n8,8,ok\n9,9,ok\n10,-2,ok\n11,11,ok\n12,12,ok\n"
    )
    layer = dict(binding_id="s", marks="point_line", mappings=dict(x=0, y=1))
    req = dict(
        name="Scan",
        bindings=dict(s=dict(source="prepared/scan.csv")),
        views=[dict(id="main", rule_id=rule, layers=[layer], y_scale="log")],
    )
    first = handle(tmp_path, dict(op="study_propose", kind="create", figures=[req]))

    def candidate(r):
        return project.read(Study(tmp_path).proposals / r["proposal_id"] / "candidate.sciplot")[0][
            "figures"
        ][0]

    original = candidate(first)
    baseline = list(source_data.rows(original))
    assert [r[-1] for r in baseline[-12:]][:4] == ["AR+", "ok", "WMa", "overload"]
    assert baseline[-6][1] is None and baseline[-3][1] == -2
    assert original["datasets"]["s"]["provenance"]["sources"][0]["rows"] == list(range(1, 13))
    for mode in ("isolated", "continuous", "default"):
        change = dict(
            kind="adjust",
            panel="Scan",
            proposal_id=first["proposal_id"],
            patch={"layer:main:s.warning_display": mode},
        )
        first = handle(tmp_path, dict(op="study_propose", **change))
        f = candidate(first)
        assert list(source_data.rows(f)) == baseline
        assert figure.token(f)["scientific_hash"] == figure.token(original)["scientific_hash"]
        assert display_gaps.flagged(f["sources"][0]) == {2, 3}
        ir = figure.compile_plot(f)
        main = ir["views"][0]["layers"][0]
        lengths = [len(p.points) for p in layer_geometry(main, ir["datasets"]) if p.kind == "path"]
        assert lengths == ([6, 2, 2] if mode == "continuous" else [2, 2, 2, 2])
    path.write_text(path.read_text().replace("Status", "Quality flag"))
    with pytest.raises(ValueError, match="status column"):
        view_graph.rebind(f, project.new(), dict(bindings=dict(s=dict(source=str(path)))), {})
    path.write_text("Time (s),Stress (MPa),Status,Quality flag\n1,1,ok,ok\n2,2,WMa,ok\n")
    report = handle(tmp_path, dict(op="study_preflight", kind="create", figures=[req]))
    assert report["status"] == "blocked" and report["issues"][0]["expected"] == [2, 3]
    req["bindings"]["s"]["quality_flag"] = 2
    assert (
        handle(tmp_path, dict(op="study_preflight", kind="create", figures=[req]))["status"]
        == "ready"
    )
