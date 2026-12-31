"""Scientific drawing and measurement-space publication regressions."""

from tempfile import TemporaryDirectory
from pathlib import Path

from copy import deepcopy

import pymupdf
import pytest
from openpyxl import load_workbook

from sciplot_core.current import figure, project, service, publication
from sciplot_core.study import exports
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
        dict(
            project_file=file,
            figures=panels,
            paper=dict(samples=styles or STYLES, tables=tables),
        )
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
    styles["A"]["radar"] = dict(allow_missing=False)
    for bad in (rows.replace(",6,", ",11,"), rows.replace(",6,", ",,")):
        with pytest.raises(ValueError, match="out of range"):
            make(tmp_path, {"p": bad}, [panel], styles)
    file, (fig,) = make(tmp_path, {"p": rows}, [panel], styles)
    assert Panel(fig).overview()["physical_values"] == {
        "A": [6, 3, 8],
        "B": [2, None, None],
    }
    assert fig["datasets"]["source:0"]["columns"]["y"]["values"][0] == pytest.approx(0.4)
    ir = figure.compile_plot(fig)
    plan = drawing_plan(ir)
    if size == "120x55":
        w, h = ir["layout"]["panels"][0]["plot_mm"][2:]
        assert w * h >= 120 * 55 * 0.30
    sample, ref = ir["views"][0]["layers"]
    assert sample["closed"] and not ref["closed"]
    assert ref["marks"][0]["style"]["marker_fill_color"] == "#ffffff"
    assert sum(n["type"] == "polygon" for n in plan) == 5
    assert fig["spec"]["layout"]["width_mm"] == SIZES[size]
    output = tmp_path / "out"
    rec = frozen_proof(file, output)
    with pymupdf.open(output / "figures" / "Fig1a.pdf") as doc:
        spans = [
            span
            for block in doc[0].get_text("dict", flags=0)["blocks"]
            for line in block["lines"]
            for span in line["spans"]
        ]
        assert spans and all(abs(s["size"] - 6) < 0.05 for s in spans)
        assert all(doc[0].rect.contains(s["bbox"]) for s in spans)
    wb = load_workbook(output / "source-data.xlsx")
    assert list(wb.active.values)[-1] == (6, 3, 8, 2)
    assert list(wb.active.values)[1] == ("Mass (g)", "Force (N)", "Depth (mm)", "Mass (g)")
    wb.active.cell(wb.active.max_row, 2, 9)
    wb.save(output / "source-data.xlsx")
    wb.close()
    with pytest.raises(ValueError):
        exports.receipt(output, rec["manifest_sha256"])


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
        for kind, v in (
            ("value", 1),
            ("value", 2),
            ("value", 3),
            ("mean", 2),
            ("sd", 1),
        )
    )
    base = dict(
        name="Fig1b",
        rule_id="impact_metric",
        table="q",
        conditions=["dry", "wet"],
        marks="bar",
    )
    file, fs = make(
        tmp_path,
        {"p": parts, "q": values},
        [
            spec,
            dict(
                spec,
                name="S1a",
                marks="point",
                bounds=["Low", "High"],
                evidence_for="Fig1a",
            ),
            base,
            dict(base, name="Fig1c", marks="point", connect=True, show_values=True),
        ],
        styles,
    )
    assert all(f["spec"]["layout"]["width_mm"] == 60 for f in fs)
    ir = figure.compile_plot(fs[0])
    assert ir["datasets"]["source:1"]["columns"]["y"]["values"] == [7]
    assert fs[0]["datasets"]["source:1"]["columns"]["y"]["values"] == [4]
    assert key_text(calls(fs[0])) == ["U", "V"]
    bars = figure.compile_plot(fs[0])["views"][0]["layers"]
    assert [layer["marks"][0]["style"]["border_width_pt"] for layer in bars] == [
        0.75,
        0.75,
        0.75,
        0.75,
    ]
    layers = fs[1]["spec"]["views"][0]["layers"]
    assert all([m["type"] for m in l0["marks"]] == ["point", "errorbar"] for l0 in layers)
    assert (
        layers[0]["marks"][1]["style"]["line_color"] != layers[1]["marks"][1]["style"]["line_color"]
    )
    assert fs[1]["sources"][0]["interval"] == "absolute bounds"
    assert fs[2]["spec"]["views"][0]["axes"][0]["tick_labels"] == ["A", "B"]
    assert len(figure.compile_plot(fs[3])["views"][0]["layers"]) == 10
    out = tmp_path / "out"
    frozen_proof(file, out)
    wb = load_workbook(out / "source-data.xlsx")
    rows = list(wb.active.values)
    assert rows[1][8] == "A (U)" and rows[3][8:11] == (4, 2, 5)
    for page in ("Fig 1b", "Fig 1c"):
        assert list(wb[page].values)[1:] == [
            ("A (dry)", "A (wet)", "B (dry)", "B (wet)"),
            (1,) * 4,
            (2,) * 4,
            (3,) * 4,
        ]
    wb.close()


def test_roles_and_positive_log(tmp_path):
    data = "Sample,Condition,ω (rad/s),tan δ (1)\nA,ok,2,.2\nA,ok,4,.1\nA,low,1,.5\n"
    styles = dict(A=dict(STYLES["A"], conditions={"ok": "#113355", "low": "#333333"}))
    groups = [
        dict(table="q", samples=["A"], condition=c, series_role=r)
        for c, r in [("ok", "data"), ("low", "masked")]
    ]
    panel = dict(
        name="Fig2a",
        rule_id="rheology_frequency_sweep",
        groups=groups,
        x="omega",
        y="tan",
        y_scale="log",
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
    assert 0 < ir["scales"][1]["domain"][0] < 1
    plan = drawing_plan(ir)
    box = next(n for n in plan if n["type"] == "boxplot")
    assert box["settings"]["Whisker/hide"]
    stems = [
        n["settings"]
        for n in plan
        if n["type"] == "line" and n.get("semantic_id") == box["semantic_id"]
    ]
    assert [(n["yPos"][0], n["yPos2"][0]) for n in stems[:2]] == [(1, 1.5), (2.5, 3)]
    assert box["settings"]["Border/width"] == "0.75pt"
    assert [s["Line/width"] for s in stems] == ["0.75pt"] * 5
    for cap in stems[3:]:
        assert cap["xPos2"][0] - cap["xPos"][0] == pytest.approx(
            (stems[2]["xPos2"][0] - stems[2]["xPos"][0]) / 3
        )
    assert xs == [1, 1, 1]  # well-separated heights stay centred
    close = jitter([1] * 4, 0.42, [1, 1, 1.01, 2])
    assert len(set(close[:3])) == 3 and all(abs(x - 1) < 0.21 for x in close)


def test_fit_and_baseline_keep_short_labels(tmp_path):
    data = "Sample,Condition,Temperature (°C),Heat flow (W/g)\n" + "".join(
        f"A,{name},10,1\nA,{name},20,2\n" for name in ("Measured", "Fit", "Baseline")
    )
    groups = [
        dict(table="p", samples=["A"], condition=c, series_role=r)
        for c, r in [("Measured", "data"), ("Fit", "fit"), ("Baseline", "baseline")]
    ]
    style = dict(
        STYLES["A"],
        conditions={"Measured": "#333333", "Fit": "#dc4545", "Baseline": "#999999"},
    )
    _, (fig,) = make(
        tmp_path,
        {"p": data},
        [dict(name="S1a", groups=groups, rule_id="dsc_curve")],
        {"A": style},
    )
    layers = fig["spec"]["views"][0]["layers"]
    assert [l0["label"] for l0 in layers] == ["Measured", "Fit", "Baseline"]
    assert [s["marks"][0]["style"]["line_style"] for s in layers[1:]] == [
        "dashed",
        "dotted",
    ]


def calls(fig):
    return drawing_plan(figure.compile_plot(fig))


def key_text(plan):
    return [n["settings"]["label"] for n in plan if n["type"] == "label" and "caption" in n["path"]]


def series_styles():
    profiles = deepcopy(STYLES)
    for style, tint in zip(profiles.values(), ("#637689", "#c1967b"), strict=True):
        style["conditions"] = {"dry": tint, "wet": style["color"]}
    return profiles


def test_physical_bar_and_condition_trends(tmp_path):
    styles = series_styles()
    rows = "Sample,Condition,Statistic,Impact strength (kJ/m2)\n" + "".join(
        f"{s},{cond},{stat},{v if stat == 'sd' else n + v}\n"
        for n, s in enumerate(styles)
        for cond in ("dry", "wet")
        for stat, v in (
            ("value", 10),
            ("value", 12),
            ("value", 14),
            ("mean", 12),
            ("sd", 2),
        )
    )
    base = dict(
        table="q",
        rule_id="impact_metric",
        conditions=["dry", "wet"],
        panel_size="60x55",
    )
    trend = dict(base, marks="point", connect=True)
    _, (bar, aligned, dots) = make(
        tmp_path,
        {"q": rows},
        [
            dict(base, name="A1", marks="bar"),
            dict(trend, name="A2"),
            dict(trend, name="A3", show_values=True),
        ],
        styles,
    )
    ir = figure.compile_plot(bar)
    ys = ir["scales"][1]["domain"]
    assert ys[0] == 0 and 0.21 <= 1 - 15 / ys[1] <= 0.30
    assert ir["views"][0]["axes"][1]["ticks"][-1] == 20 < ys[1]
    assert all(
        lay["marks"][0]["width_data"] == pytest.approx(0.136) for lay in ir["views"][0]["layers"]
    )
    swatches = [n["settings"] for n in calls(bar) if "swatch" in n["path"]]
    from sciplot_core.rendering_contract.projection import tint

    assert [s["Fill/color"] for s in swatches] == [
        tint(c, 0.35) for c in ("#637689", "#c1967b", "#113355", "#773311")
    ]
    assert all(0.7 < s["yPos"][0] < 0.9 for s in swatches)
    for fig, dx in ((aligned, 0), (dots, 0.1)):
        ir = figure.compile_plot(fig)
        layers = ir["views"][0]["layers"]
        x = [data_coordinates(ir["datasets"], layer)["x"][0] for layer in layers[:4]]
        assert x == pytest.approx([1 - dx / 2, 1 + dx / 2, 2 - dx / 2, 2 + dx / 2])
        for j in range(2):
            color = layers[-2 + j]["marks"][0]["style"]["line_color"]
            for layer in layers[j:4:2]:
                marker, error = layer["marks"]
                assert marker["style"]["marker_color"] == error["style"]["line_color"] == color
        markers = [s["marks"][0]["style"]["marker"] for s in layers[:4]]
        assert (markers[0] == markers[1]) == bool(dx)
        if dx:
            assert markers[0] != markers[2]
        assert len([n for n in calls(fig) if "keyline" in n["path"]]) == 2
        if dx:
            for l0 in layers[4:8]:
                assert l0["z_order"] < layers[-1]["z_order"] < 0
                assert l0["marks"][0]["style"]["marker_opacity"] == 1


def test_segment_boundaries_and_shared_range(tmp_path):
    cells = "Sample,Thickness position (mm),Storage modulus (Pa),Zone\n" + "".join(
        f"{s},{i},{i + 2},{k}\n"
        for s in STYLES
        for i, k in enumerate(("extension", "model", "model", "extension"))
    )
    panel = dict(
        name="M",
        table="q",
        rule_id="modulus_profile",
        segment_column="Zone",
        y_limits=[1, 10],
        corner_label="Series",
    )
    _, (fig,) = make(tmp_path, {"q": cells}, [panel])
    assert fig["spec"]["scales"][1]["domain"] == [1, 10]
    nodes = [n["settings"] for n in calls(fig) if n["type"] == "xy" and n.get("role") == "mark"]
    assert [n["xData"] for n in nodes[:3]] == [[1, 2], [0, 1], [2, 3]]
    assert nodes[0]["PlotLine/style"] != nodes[1]["PlotLine/style"] == nodes[2]["PlotLine/style"]
    assert "Series" in key_text(calls(fig))
    assert fig["datasets"]["source:0"]["columns"]["x"]["values"] == [0, 1, 2, 3]
    tmp_path = tmp_path / "bad"
    tmp_path.mkdir()
    with pytest.raises(ValueError, match="contiguous"):
        make(
            tmp_path,
            {
                "q": cells.replace("1,3,model", "1,3,extension").replace(
                    "0,2,extension", "0,2,model"
                )
            },
            [panel],
        )


def test_layered_lines_and_comparison_keys(tmp_path):
    styles = series_styles()
    rows = "Sample,Condition,Strain (%),Tensile stress (MPa)\n" + "".join(
        f"{s},{c},0,1\n{s},{c},1,{i + 3}\n" for i, s in enumerate(styles) for c in ("dry", "wet")
    )
    _, (curve,) = make(
        tmp_path,
        {"q": rows},
        [
            dict(
                name="Curves",
                table="q",
                rule_id="tensile_curve",
                legend_mode="layered",
                conditions=["dry", "wet"],
                condition_labels={"wet": "Water"},
                condition_title="Treatment",
            )
        ],
        styles,
    )
    assert key_text(calls(curve)) == ["Treatment", "dry", "Water", "A", "B"]
    tmp_path = tmp_path / "comparison"
    tmp_path.mkdir()
    styles["B"].update(role="reference", group="Published")
    base = dict(
        table="q",
        rule_id="performance_comparison",
        x="Mass",
        y="Force",
        conditions=["dry", "wet"],
    )
    measures = "Sample,Condition,Mass (g),Force (N)\nA,dry,1,2\nA,wet,2,4\nB,dry,1,6\nB,wet,3,1\n"
    _, (overview, detail) = make(
        tmp_path,
        {"q": measures},
        [
            dict(
                base,
                name="Summary",
                legend_mode="overview",
                panel_size="60x55",
                group_order=["Published", "This work"],
                group_styles={"This work": {"marker": "circle", "color": "#0248bc"}},
            ),
            dict(base, name="Details", legend_mode="detail", panel_size="120x55"),
        ],
        styles,
    )
    assert key_text(calls(overview)) == ["Published", "This work"]
    for layer in figure.compile_plot(overview)["views"][0]["layers"][:2]:
        point = layer["marks"][0]["style"]
        assert point["marker"] == "circle" and point["marker_color"] == "#0248bc"
    assert key_text(calls(detail)) == ["This work", "A", "Published", "B dry", "B wet"]
    assert (
        detail["spec"]["views"][0]["layers"][2]["marks"][0]["style"]["marker_fill_color"]
        == "#e2cfc2"
    )


@pytest.mark.parametrize("count", [25, 180])
def test_vgp_arc_length_and_sparse_markers(tmp_path, count):
    from sciplot_core.plot_backends.physical_markers import physical_marker_occurrence

    text = "Sample,Modulus (Pa),Phase angle (°)\n" + "".join(
        f"{s},{10 ** (i / count)},{85 - 30 * n - 15 * i / count}\n"
        for n, s in enumerate(STYLES)
        for i in range(count)
    )
    _, (fig,) = make(
        tmp_path,
        {"q": text},
        [dict(name="Phase", table="q", rule_id="van_gurp_palmen")],
    )
    ir = figure.compile_plot(fig)
    view = ir["views"][0]
    assert all([m["type"] for m in layer["marks"]] == ["line", "point"] for layer in view["layers"])
    selection = physical_marker_occurrence(ir, view)
    a, b = [selection.indices(layer["marks"][1]["id"]) for layer in view["layers"]]
    assert selection.counts["eligible"] == 2 * count
    if count == 25:
        assert a == b == tuple(range(count))
    else:
        assert 3 < len(a) < count and a[1] != b[1]
        assert all(indices[0] == 0 and indices[-1] == count - 1 for indices in (a, b))


def test_fit_component_is_explicit_and_independent_of_label(tmp_path):
    from sciplot_core.current.observations import measured_sources, views

    roles = {
        "Measured": "data",
        "Real peak": "data",
        "Fit": "fit",
        "Baseline": "baseline",
        "Component I": "fit_component",
    }
    data = "Sample,Condition,Temperature (°C),Heat flow (W/g)\n" + "".join(
        f"A,{c},10,{n}\nA,{c},20,{2 * n}\n" for c in roles for n in [2 if c == "Fit" else 1]
    )
    groups = [dict(table="p", samples=["A"], condition=c, series_role=r) for c, r in roles.items()]
    style = dict(
        STYLES["A"],
        conditions=dict(
            zip(roles, ["#333333", "#776611", "#dc4545", "#999999", "#335599"], strict=True)
        ),
    )
    _, (fig,) = make(
        tmp_path,
        {"p": data},
        [dict(name="Model", groups=groups, rule_id="dsc_curve")],
        {"A": style},
    )
    layer = fig["spec"]["views"][0]["layers"][-1]
    assert layer["role"] == "fit" and layer["marks"][0]["style"]["line_style"] == "dashed"
    assert len(list(measured_sources(fig))) == 2
    assert sum(len(items) for _, items in views(fig)) == 2


def frozen_proof(file, stage):
    doc, gen = project.read(file)
    renders = {}
    with publication.worker() as worker:
        for f in doc["figures"]:
            with TemporaryDirectory(dir=file.parent) as tmp:
                renders[f["name"]] = publication.render(f, Path(tmp), False, worker)
    grid = [dict(id="Fig1", panels=list(renders))]
    digest = exports.write_proof(dict(renders=renders, grid=grid), doc, gen, stage, False, None)
    assert exports.SUMMARY in exports.receipt(stage, digest)["files"]
    return dict(exports.receipt(stage, digest), manifest_sha256=digest)


def test_sparse_sample_needs_no_per_material_policy(tmp_path):
    from sciplot_core.current.print_review import advice

    axes = [
        dict(name=k, unit=u, scale_min=0, scale_max=10, direction="higher_is_better")
        for k, u in [("Force", "N"), ("Depth", "mm"), ("Mass", "g")]
    ]
    rows = "Sample,Force (N),Depth (mm),Mass (g)\nA,3,6,8\nB,3.01,,4\n"
    panel = dict(name="Radar", rule_id="performance_radar", table="p", axes=axes)
    _, (fig,) = make(tmp_path, {"p": rows}, [panel])
    a, b = figure.compile_plot(fig)["views"][0]["layers"]
    assert a["closed"] and not b["closed"]
    assert Panel(fig).overview()["physical_values"]["B"] == [3.01, None, 4]
    assert any(w["code"] == "crowded_markers" for w in advice(fig, preflight=True))
