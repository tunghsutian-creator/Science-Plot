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
