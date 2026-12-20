"""3.1 scientific drawing and measurement-space publication regressions."""

from copy import deepcopy

import pytest
from openpyxl import load_workbook

from sciplot_core.current import figure, manuscript, project, service
from sciplot_core.current.scene import Panel
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_grammar.boxplots import jitter
from sciplot_core.plot_grammar.mark_geometry import data_coordinates

STYLES = dict(A=dict(color="#113355", marker="circle"), B=dict(color="#773311", marker="square"))
SIZES = {"60x55": 60, "120x55": 120}


def make(tmp_path, files, panels, styles=None):
    tables = {}
    for name, text in files.items():
        source = tmp_path / f"{name}.csv"
        source.write_text(text)
        tables[name] = dict(source=str(source), layout="records", samples=["A", "B"])
    file = tmp_path / "Paper.sciplot"
    service.create(
        dict(project_file=file, figures=panels, paper=dict(samples=styles or STYLES, tables=tables))
    )
    return file, project.read(file)[0]["figures"]


@pytest.mark.parametrize("size", SIZES)
def test_radar_evidence(tmp_path, size):
    fields = ("Mass", "Force", "Depth")
    axes = [
        dict(name=k, unit=u, scale_min=0, scale_max=10, direction=d + "_is_better")
        for k, u, d in zip(fields, ["g", "N", "mm"], ["lower", "higher", "higher"], strict=True)
    ]
    panel = dict(name="Fig1a", table="p", rule_id="performance_radar", axes=axes, panel_size=size)
    styles = deepcopy(STYLES)
    styles["B"].update(role="reference", material="Foam type B", group="Foams")
    rows = "Sample,Mass (g),Force (N),Depth (mm)\nA,6,3,8\nB,2,,\n"
    for bad in (rows.replace(",6,", ",11,"), rows.replace(",6,", ",,")):
        with pytest.raises(ValueError, match="out of range"):
            make(tmp_path, {"p": bad}, [panel], styles)
    file, (fig,) = make(tmp_path, {"p": rows}, [panel], styles)
    assert Panel(fig).overview()["physical_values"] == {"A": [6, 3, 8], "B": [2, None, None]}
    assert fig["datasets"]["source:0"]["columns"]["y"]["values"][0] == pytest.approx(0.4)
    plan = drawing_plan(figure.compile_plot(fig))
    assert sum(n["type"] == "polygon" for n in plan) == 5
    assert fig["spec"]["layout"]["width_mm"] == SIZES[size]
    output = tmp_path / "out"
    rec = manuscript.run(file, output_dir=output)
    wb = load_workbook(output / "source-data.xlsx")
    assert list(wb.active.values)[-1][:4] == ("Foam type B", 2, None, None)
    wb.active.cell(wb.active.max_row, 2, 9)
    wb.save(output / "source-data.xlsx")
    wb.close()
    with pytest.raises(ValueError):
        manuscript.run(file, verify=output, manifest_sha256=rec["manifest_sha256"])


def test_components_bounds_and_replicates(tmp_path):
    parts = "Sample,Component,Crystal mass fraction (%),Low (%),High (%)\nA,U,4,2,5\nA,V,3,2,7\nB,U,5,3,6\nB,V,3,1,4\n"
    spec = dict(name="Fig1a", rule_id="crystal_mass_fraction", table="p", components=["V", "U"])
    with pytest.raises(ValueError, match="Component"):
        make(tmp_path, {"p": parts.replace("Component", "Parts")}, [spec])
    styles = deepcopy(STYLES)
    for s in styles.values():
        s.update(conditions={"dry": "#222222", "wet": "#888888"})
    values = "Sample,Condition,Statistic,Impact strength (kJ/m2)\n" + "".join(
        f"{s},{c},{kind},{v}\n"
        for s in styles
        for c in ("dry", "wet")
        for kind, v in (("value", 1), ("value", 2), ("value", 3), ("mean", 2), ("sd", 1))
    )
    base = dict(name="Fig1b", rule_id="impact_metric", table="q", conditions=["dry", "wet"], marks="bar")
    file, fs = make(
        tmp_path,
        {"p": parts, "q": values},
        [
            spec,
            dict(spec, name="S1a", bounds=["Low", "High"], evidence_for="Fig1a"),
            base,
            dict(base, name="Fig1c", marks="point", connect=True, show_values=True),
        ],
        styles,
    )
    assert all(f["spec"]["layout"]["width_mm"] == 60 for f in fs)
    ir = figure.compile_plot(fs[0])
    assert ir["datasets"]["source:1"]["columns"]["y"]["values"] == [7]
    assert fs[0]["datasets"]["source:1"]["columns"]["y"]["values"] == [4]
    assert fs[1]["sources"][0]["interval"] == "absolute bounds"
    assert fs[2]["spec"]["views"][0]["axes"][0]["tick_labels"] == ["A", "B"]
    assert len(figure.compile_plot(fs[3])["views"][0]["layers"]) == 10
    out = tmp_path / "out"
    manuscript.run(file, output_dir=out)
    wb = load_workbook(out / "source-data.xlsx")
    rows = list(wb.active.values)
    assert sum(r[1] == "value" for r in rows) == 24
    assert ("A U", 4, 2, 5) in [r[:4] for r in rows]
    wb.close()


def test_roles_and_positive_log(tmp_path):
    data = "Sample,Condition,ω (rad/s),tan δ (1)\nA,ok,2,.2\nA,ok,4,.1\nA,low,1,.5\n"
    styles = dict(A=dict(STYLES["A"], conditions={"ok": "#113355", "low": "#333333"}))
    groups = [
        dict(table="q", samples=["A"], condition=c, series_role=r)
        for c, r in [("ok", "data"), ("low", "masked")]
    ]
    panel = dict(
        name="Fig2a", rule_id="rheology_frequency_sweep", groups=groups, x="omega", y="tan", y_scale="log"
    )
    with pytest.raises(ValueError, match="positive"):
        make(tmp_path, {"q": data.replace(".5", "0")}, [panel], styles)
    _, (fig,) = make(tmp_path, {"q": data}, [panel], styles)
    assert fig["spec"]["scales"][1]["transform"] == "log"
    layer = fig["spec"]["views"][0]["layers"][1]
    assert not layer["legend"]["visible"] and [m["type"] for m in layer["marks"]] == ["point"]
    assert layer["marks"][0]["style"]["marker_color"] == "#949494"


def test_box_jitter_review(tmp_path):
    curve = "Sample,Strain (%),Flexural stress (MPa)\nA,0,0\nA,3,5\nB,0,0\nB,2,6\n"
    boxes = "Sample,Statistic,Flexural modulus (GPa)\n" + "".join(
        f"{s},{k},{v}\n"
        for s in STYLES
        for k, v in zip(
            "value value value mean whisker_low q1 median q3 whisker_high".split(),
            [1, 2, 3, 2, 1, 1.5, 2, 2.5, 3],
            strict=True,
        )
    )
    _, (_, fig) = make(
        tmp_path,
        {"f": curve, "b": boxes},
        [
            dict(name="Fig1a", rule_id="flexural_curve", table="f"),
            dict(name="Fig1b", rule_id="flexural_modulus", table="b", review_with="Fig1a"),
        ],
    )
    assert fig["sources"][0]["box_review"]["A"]["checked_hash"]
    ir = figure.compile_plot(fig)
    xs = data_coordinates(ir["datasets"], ir["views"][0]["layers"][0])["x"]
    assert xs == jitter([1, 1, 1], 0.55) and len(set(xs)) == 3 and all(abs(x - 1) < 0.275 for x in xs)


def test_fit_and_baseline_keep_short_labels(tmp_path):
    data = "Sample,Condition,Temperature (°C),Heat flow (W/g)\n" + "".join(
        f"A,{name},10,1\nA,{name},20,2\n" for name in ("Measured", "Fit", "Baseline")
    )
    groups = [
        dict(table="p", samples=["A"], condition=c, series_role=r)
        for c, r in [("Measured", "data"), ("Fit", "fit"), ("Baseline", "baseline")]
    ]
    style = dict(STYLES["A"], conditions={"Measured": "#333333", "Fit": "#dc4545", "Baseline": "#999999"})
    _, (fig,) = make(
        tmp_path, {"p": data}, [dict(name="S1a", groups=groups, rule_id="dsc_curve")], {"A": style}
    )
    layers = fig["spec"]["views"][0]["layers"]
    assert [l0["label"] for l0 in layers] == ["Measured", "Fit", "Baseline"]
    assert all(s["marks"][0]["style"]["line_style"] == "dashed" for s in layers[1:])
