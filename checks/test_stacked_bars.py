"""Composition values are prepared observations. Only geometry may be cumulative."""

from xml.etree import ElementTree as ET

import pytest

from sciplot_core.current import figure, project, public_data, publication
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.studio_core.svg_interop_audit import audit
from test_scientific_modules import make


def style():
    return dict(enabled=True, ribbons=True, composition_100=True, segment_labels="auto")


def bars(root, *, error=False):
    file = root / "parts.csv"
    file.write_text(
        "Category,Glass (%),Binder (%),Filler (%),Lower (%),Upper (%)\n"
        "A,35,20,45,96,104\nB,24,75,1,97,105\nC,54,46,0,98,102\n"
    )
    items = [dict(y=i + 1, label=label) for i, label in enumerate(("Glass", "Binder", "Filler"))]
    if error:
        items[-1].update(low=4, high=5)
    return dict(
        name="Fig1a",
        rule_id="categorical",
        panel_size="120x65",
        source=str(file),
        x=0,
        series=items,
        stack_bars=style(),
    )


def build(req):
    return figure.build(req, project.new(), {})


@pytest.mark.parametrize("value", ["32", "57", "44.8499", "45.1501"])
def test_reject_bad_total(tmp_path, value):
    req = bars(tmp_path)
    file = tmp_path / "parts.csv"
    file.write_text(file.read_text().replace("20,45,", "20," + value + ","))
    with pytest.raises(ValueError, match="composition_100.*A"):
        build(req)


@pytest.mark.parametrize("value", ["44.85", "45.15"])
def test_keep_exact_values_at_tolerance_limits(tmp_path, value):
    req = bars(tmp_path)
    file = tmp_path / "parts.csv"
    file.write_text(file.read_text().replace("20,45,", "20," + value + ","))
    fig = build(req)
    assert list(public_data.sheet(fig).rows())[-3] == ["A", 35, 20, float(value)]


def test_invalid_components_and_units(tmp_path):
    req = bars(tmp_path)
    file = tmp_path / "parts.csv"
    raw = file.read_text()
    for old, new, error in [
        ("35,20,45", "35,-1,66", "grouped"),
        ("Binder (%)", "Binder (g)", "unit"),
        ("%", "g", "composition_100"),
        ("35,20,45", "35,NaN,45", "finite|numeric|NaN"),
    ]:
        file.write_text(raw.replace(old, new))
        with pytest.raises(ValueError, match=error):
            build(req)


def test_wide_stack_and_total_interval(tmp_path):
    fig = build(bars(tmp_path, error=True))
    ir = figure.compile_plot(fig)
    assert [s["columns"]["y"]["values"] for s in fig["datasets"].values()] == [
        [35, 24, 54],
        [20, 75, 46],
        [45, 1, 0],
    ]
    assert list(public_data.sheet(fig).rows())[-4:] == [
        ["Category", "Glass (%)", "Binder (%)", "Filler (%)", "Lower (%)", "Upper (%)"],
        ["A", 35, 20, 45, 96, 104],
        ["B", 24, 75, 1, 97, 105],
        ["C", 54, 46, 0, 98, 102],
    ]
    shafts = [
        n["settings"]
        for n in drawing_plan(ir)
        if n["type"] == "line" and n["settings"].get("positioning") == "axes"
    ]
    assert any(n["yPos"] == [96] and n["yPos2"] == [104] for n in shafts)
    for layer in ir["views"][0]["layers"]:
        assert layer["marks"][0]["type"] == "bar"


def test_720dpi_stack_labels_and_ribbons(tmp_path):
    fig = build(bars(tmp_path))
    with publication.worker() as worker:
        result = publication.render(fig, tmp_path, False, worker, svg=True, watch={})
    assert result["publication_qa"] == result["scientific_audit"] == "passed"
    assert result["measurement"]["dpi"] == 720
    root = ET.parse(tmp_path / "figure.svg").getroot()
    audit(root)
    group = root.find(".//{*}g[@id='ribbons']")
    assert group is not None and group.get("data-target")
    paths = group.findall(".//{*}path")
    assert len(paths) == 6 and all(
        float(p.get("fill-opacity")) == 0.2 and p.get("stroke") == "none" for p in paths
    )
    texts = ["".join(n.itertext()) for n in root.findall(".//{*}text")]
    assert {"35%", "20%", "45%", "24%", "75%", "54%", "46%"} <= set(texts)
    assert "1%" not in texts and "0%" not in texts


@pytest.mark.parametrize("explicit", [True, False])
def test_named_records_keep_component_order(tmp_path, explicit):
    req = dict(
        name="Fig1a",
        rule_id="crystal_mass_fraction",
        table="p",
        components=["V", "U"],
        stack_bars=style(),
        panel_size="120x65",
    )
    rows = "Sample,Component,Crystal mass fraction (%)\nA,U,20\nA,V,80\nB,U,55\nB,V,45\n"
    if not explicit:
        req.pop("components")
    file, (fig,) = make(tmp_path, {"p": rows}, [req])
    for _ in range(2):
        ir = figure.compile_plot(fig)
        colors = [layer["marks"][0]["style"]["fill_color"] for layer in ir["views"][0]["layers"]]
        assert colors[:2] == colors[2:] and colors[0] != colors[1]
        if not explicit:
            assert list(public_data.sheet(fig).rows())[-3:] == [
                ["Category", "U (%)", "V (%)"],
                ["A", 20, 80],
                ["B", 55, 45],
            ]
            return
        assert list(public_data.sheet(fig).rows())[-3:] == [
            ["Category", "V (%)", "U (%)"],
            ["A", 80, 20],
            ["B", 45, 55],
        ]
        figure.compile_plot(fig)
        fig = project.unpack(project.pack(project.read(file)[0])[0])[0]["figures"][0]


def test_ribbon_boundaries_seams_and_rounded_free_end(tmp_path):
    ir = figure.compile_plot(build(bars(tmp_path)))
    nodes = drawing_plan(ir)
    view = ir["views"][0]
    lower, middle, upper = [layer["marks"][0] for layer in view["layers"]]

    def geometry(mark):
        return [n["settings"] for n in nodes if n.get("mark_id") == mark["id"]]

    # The bottom face has two sides but no stroke across the axis or the next seam.
    assert [n["yData"] for n in geometry(lower) if "yData" in n] == [
        [0, 35],
        [0, 35],
        [0, 24],
        [0, 24],
        [0, 54],
        [0, 54],
    ]
    assert [n["yData"] for n in geometry(middle) if "yData" in n and len(set(n["yData"])) == 1] == [
        [35, 35],
        [24, 24],
    ]
    tops = [n for n in geometry(upper) if "yPos" in n]
    assert len(tops[0]["yPos"]) > 10 and not tops[0]["Line/hide"]
    assert tops[-1]["Fill/hide"] and tops[-1]["Line/hide"]
    assert len(geometry(middle)[-1]["yPos"]) > 10  # last component at C has zero height
    assert ir["datasets"]["source:1"]["columns"]["y"]["values"] == [20, 75, 46]
    bands = [n["settings"] for n in nodes if n.get("role") == "ribbon"]
    band = next(b for b in bands if b["yPos"] == [35, 24, 99, 55])
    assert band["xPos"] == pytest.approx([1.2, 1.8, 1.8, 1.2])
    assert band["Fill/color"] == middle["style"]["fill_color"] and band["Line/hide"]
    assert band["Fill/transparency"] == 80
    assert ir["guides"][0]["location"].startswith("top")


def test_named_bindings_and_actual_ink_clearance(tmp_path):
    from sciplot_core.study.manuscript_ledger import panel_facts

    req = bars(tmp_path, error=True)
    bindings = {s["label"]: dict(source=req["source"], x=0, **s) for s in req["series"]}
    view = dict(
        id="main", rule_id="categorical", bindings=list(bindings), stack_bars=style(), marks="bar"
    )
    fig = build(dict(name="Fig1a", panel_size=req["panel_size"], bindings=bindings, views=[view]))
    ir = figure.compile_plot(fig)
    with publication.worker() as worker:
        qa = worker.paint(ir, tmp_path, False, svg={})["publication_qa"]
    gaps = qa["stack_label_clearance_mm"]
    assert len(gaps) == 7 and min(gaps.values()) >= 1.2
    assert not qa["hard"]
    facts = list(panel_facts(fig))
    assert {f["component"] for f in facts} == set(bindings)
    assert [(f["sample_id"], f["min"]) for f in facts if f["component"] == "Binder"] == [
        ("A", 20),
        ("B", 75),
        ("C", 46),
    ]
    assert facts[-1]["bounds"] == dict(total_y_low=[98], total_y_high=[102])


def test_reject_interval_on_segment_or_excluding_total(tmp_path):
    req = bars(tmp_path, error=True)
    req["series"][0].update(low=4, high=5)
    with pytest.raises(ValueError, match="stack total"):
        build(req)
    req = bars(tmp_path, error=True)
    file = tmp_path / "parts.csv"
    file.write_text(file.read_text().replace("96,104", "40,50"))
    with pytest.raises(ValueError, match="stack total"):
        build(req)


def test_no_percentage_calculation_and_optional_layers(tmp_path):
    req = bars(tmp_path)
    file = tmp_path / "parts.csv"
    file.write_text(file.read_text().replace("%", "g").replace("35,20,45", "3,5,60"))
    req.pop("series")
    req.update(y=[1, 2, 3], stack_bars={"enabled": True})
    fig = build(req)
    sheet = list(public_data.sheet(fig).rows())
    assert sheet[-4:][:2] == [
        ["Category", "Glass (g)", "Binder (g)", "Filler (g)"],
        ["A", 3, 5, 60],
    ]
    ir = figure.compile_plot(fig)
    assert ir["views"][0]["layers"][-1]["marks"][0]["stack_rows"][0]["tip"] == 68
    assert not any(n.get("role") == "ribbon" or "segment_target" in n for n in drawing_plan(ir))


def test_stack_identity_and_order(tmp_path):
    req = bars(tmp_path)
    file = tmp_path / "other.csv"
    file.write_text("Category,Binder (%)\nC,46\nB,75\nA,20\n")
    req["series"][1].update(source=str(file), y=1)
    with pytest.raises(ValueError, match="ordered categories"):
        build(req)
    fig = build(bars(tmp_path))
    fig["spec"]["views"][0]["layers"][0]["marks"][0]["stack_rows"][0]["tip"] = 99
    with pytest.raises(ValueError, match="geometry"):
        figure.compile_plot(fig)


@pytest.mark.parametrize(
    "bad",
    [
        True,
        {"enabled": "yes"},
        {"ribbons": 0},
        {"segment_labels": "all"},
        {"composition_100": True, "enabled": False},
    ],
)
def test_validate_stack_policy(tmp_path, bad):
    req = bars(tmp_path)
    req["stack_bars"] = bad
    with pytest.raises(ValueError, match="stack|Stack|segment_labels"):
        build(req)


def test_stack_recipe_replay(tmp_path, study_home):
    from test_recipe_catalog import verify

    req = bars(tmp_path, error=True)
    bindings = {
        f"source:{i}": dict(source=req["source"], x=0, **s) for i, s in enumerate(req["series"])
    }
    verify(tmp_path, req, bindings)


@pytest.mark.parametrize("size", ["60x55", "90x55", "120x55"])
def test_reflow_key_above_stacks(tmp_path, size):
    req = bars(tmp_path, error=True)
    req["panel_size"] = size
    f = build(req)
    ir = figure.compile_plot(f)
    guide = ir["guides"][0]
    if size == "60x55":
        assert guide["columns"] < 3
    assert guide["location"].startswith("top")
    with publication.worker() as worker:
        qa = worker.paint(ir, tmp_path, False, svg={})["publication_qa"]
    assert not qa["hard"]
    # In the narrow layout the 1% strip is thinner than the pen.
    assert {item["code"] for item in qa["soft"]} <= {"sub_stroke_bar"}
