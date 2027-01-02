"""One authoring contract from table inspection through measured Study proposals."""

from copy import deepcopy

import pymupdf
import pytest

from sciplot_core.current import figure, project, service, unit_review
from sciplot_core.study import Study
from test_entrypoint_parity import stdio, study

pytestmark = pytest.mark.usefixtures("study_home")


def build(req):
    before = deepcopy(req)
    panel = figure.build(req, project.new(), {})
    figure.compile_plot(panel)
    assert req == before
    return panel


def test_spectral_and_categorical_study_entrypoints(tmp_path):
    study(tmp_path, op="init")
    xy = dict(source="prepared/spectrum.csv", x=0, y=1)
    data = "X,Y\n400,10\n800,20\n1000,25\n2000,70\n4000,50\n"
    path = tmp_path / xy["source"]
    path.write_text(data)
    stage = "prepared/stage.csv"
    (tmp_path / stage).write_text(
        "Stage,Heat transfer coefficient\nFilling,5000\nPacking,2400\nSeparation,1100\n"
    )
    axes = dict(
        x_quantity="wavenumber",
        y_quantity="Transmittance",
        x_unit_unreported=True,
        unit_unreported=True,
    )
    inspect = dict(rule_id="ordinary_xy", **xy, **axes)
    bounds = dict(limits={"x": [400, 4000]}, ticks={"x": [400, 1000, 2000, 3000, 4000]})
    req = dict(
        kind="create",
        figures=[
            dict(
                name="Survey",
                rule_id="ordinary_xy",
                series=[dict(**xy, sample_id="A", **axes)],
                marks="line",
                x_direction="descending",
                **bounds,
            ),
            dict(
                name="Detail",
                bindings=dict(ir=xy),
                views=[dict(id="main", rule_id="ftir_spectrum", bindings=["ir"], **axes, **bounds)],
            ),
            dict(
                name="Process",
                rule_id="categorical",
                source=stage,
                x=0,
                y=1,
                x_label="Stage",
                x_direction="descending",
                marks="bar",
                y_unit_unreported=True,
            ),
        ],
    )
    result = study(tmp_path, op="table_inspect", **inspect)
    tested, checked = stdio(
        tmp_path, [("table_inspect", inspect), ("study_preflight", dict(measure=True, **req))]
    )
    assert not result["diagnostics"] and result["mapping"] == {"x": 0, "y": 1}
    assert tested["structuredContent"]["axes"] == result["axes"]
    assert result["axes"]["x"]["direction"] == "descending"
    assert result["axes"]["y"]["unit"] == ""
    preflight = checked["structuredContent"]
    assert preflight["status"] == "ready", preflight.get("issues")
    prop = study(tmp_path, op="propose", **req)
    assert prop["status"] == "pending", prop
    assert prop["unresolved_units"] == preflight["unresolved_units"]
    assert {(row["table"], row["column"], row["reason"]) for row in prop["unresolved_units"]} == {
        (xy["source"], 0, "unreported"),
        (xy["source"], 1, "unreported"),
        (stage, 1, "unreported"),
    }
    doc, _ = Study(tmp_path).review_document(prop["proposal_id"], "Survey")
    panels = {f["name"]: f for f in doc["figures"]}
    for name in ("Survey", "Detail"):
        f = panels[name]
        x, y = f["spec"]["scales"]
        assert x["domain"] == [400, 4000] and x["direction"] == "descending"
        assert x["unit"] == y["unit"] == ""
        assert f["spec"]["views"][0]["axes"][0]["ticks"] == bounds["ticks"]["x"]
        [source] = f["datasets"].values()
        assert source["columns"]["x"]["values"] == [400, 800, 1000, 2000, 4000]
    assert panels["Process"]["spec"]["views"][0]["axes"][0]["label"] == "Stage"
    proposal = tmp_path / ".sciplot/proposals" / prop["proposal_id"]
    with pymupdf.open(proposal / "figures/Process.pdf") as pdf:
        left, middle, right = (
            pdf[0].search_for(text)[0].x0 for text in ("Separation", "Packing", "Filling")
        )
        assert left < middle < right
    assert path.read_text() == data


@pytest.mark.parametrize("title", ["Wavenumber", "Chemical shift", "Binding energy"])
def test_spectral_directions_follow_quantity_even_without_units(tmp_path, title):
    series = []
    for i, sid in enumerate(("A", "B")):
        p = tmp_path / (sid + ".csv")
        p.write_text(f"{title},Signal\n1,10\n2,{20 + i}\n3,12\n4,30\n")
        series.append(dict(source=str(p), sample_id=sid, x=0, y=1))
    missing = dict(x_unit_unreported=True, y_unit_unreported=True)
    direct = build(dict(rule_id="ordinary_xy", **series[0], **missing))
    assert direct["spec"]["scales"][0]["direction"] == "descending"
    for alias in [dict(rule_id="waterfall"), dict(rule_id="ordinary_xy", waterfall={})]:
        req = dict(**alias, series=series, **missing)
        waterfall = build(req)
        assert waterfall["spec"]["scales"][0]["direction"] == "descending"
        assert "waterfall" in waterfall["spec"]["views"][0]
    view = dict(
        id="main",
        rule_id="waterfall",
        bindings=["A", "B"],
        **missing,
        x_direction="ascending",
        y_scale="log",
        ticks={"y": [10, 20, 40]},
    )
    panel = build(dict(bindings=dict(A=series[0], B=series[1]), views=[view]))
    x, y = panel["spec"]["scales"]
    assert (x["direction"], y["transform"]) == ("ascending", "log")
    assert panel["spec"]["views"][0]["axes"][1]["ticks"] == [10, 20, 40]


@pytest.mark.parametrize("mark", ["bar", "point", "grouped_bars", "statistics"])
def test_category_title_ticks_and_log_response_are_view_local(tmp_path, mark):
    p = tmp_path / "stage.csv"
    if mark == "statistics":
        p.write_text("Sample,Value\nDry,100\nDry,105\nWet,200\nWet,205\nTest,300\nTest,305\n")
        binding = dict(replicates=dict(source=str(p)))
    elif mark == "grouped_bars":
        p.write_text(
            "Stage,Condition,Pressure\nDry,A,100\nWet,A,200\nTest,A,300\nDry,B,102\nWet,B,201\nTest,B,303\n"
        )
        binding = dict(source=str(p), x=0, condition=1, y=2)
    else:
        p.write_text("Stage,Pressure\nDry,100\nWet,200\nTest,300\n")
        binding = dict(source=str(p), x=0, y=1)
    fields = dict(
        rule_id="categorical",
        x_label="Process stage",
        y_label="Pressure",
        x_direction="descending",
        y_direction="descending",
        x_scale="linear",
        y_scale="log",
        y_unit_unreported=True,
        limits={"y": [10, 1000]},
        ticks={"x": [1, 3], "y": [10, 100, 1000]},
    )
    if mark != "statistics":
        fields["marks"] = mark
    else:
        fields["y_quantity"] = "Pressure"
    for req in [
        dict(**binding, **fields),
        dict(bindings=dict(data=binding), views=[dict(id="main", bindings=["data"], **fields)]),
    ]:
        panel = build(req)
        x, y = panel["spec"]["scales"]
        assert x["direction"] == y["direction"] == "descending"
        assert y["transform"] == "log" and y["domain"] == [10, 1000]
        [view] = panel["spec"]["views"]
        cat, response = view["axes"]
        assert (cat["label"], cat["tick_labels"]) == ("Process stage", ["Dry", "Test"])
        assert response["label"] == "Pressure" and response["ticks"] == [10, 100, 1000]
        for layer in view["layers"]:
            for m in layer["marks"]:
                if m["type"] == "bar":
                    assert m["baseline"] == 10
        assert {row["reason"] for row in unit_review.pending([panel])} == {"unreported"}


def test_explicit_scale_on_a_specialist_rule_with_missing_units(tmp_path):
    p = tmp_path / "tensile.csv"
    p.write_text("Strain,Tensile stress\n1,2\n2,4\n3,10\n4,15\n")
    req = dict(
        rule_id="tensile_curve",
        source=str(p),
        x=0,
        y=1,
        x_unit_unreported=True,
        unit_unreported=True,
        y_unit_unreported=True,
        y_scale="log",
        x_direction="descending",
    )
    panel = build(req)
    x, y = panel["spec"]["scales"]
    assert (x["direction"], y["transform"]) == ("descending", "log")
    assert len(unit_review.pending([panel])) == 2
    for invalid in (dict(y_unit="MPa"), dict(y_unit_unreported=False), dict(x_direction="other")):
        with pytest.raises(ValueError):
            build(req | invalid)
    with pytest.raises(ValueError, match="nonempty category"):
        build(dict(rule_id="categorical", source=str(p), x=0, y=1, x_label="  "))


def test_long_table_and_named_binding_choose_the_same_measured_groups(tmp_path):
    path = tmp_path / "measurements.csv"
    path.write_text("Sample,Condition,Value (MPa)\nA,Wet,20\nA,Dry,14\nA,Wet,22\nA,Dry,16\n")
    raw = dict(source=str(path))
    with pytest.raises(ValueError, match="replicates"):
        build(raw)
    direct = build(dict(replicates=raw))
    view = dict(id="main", rule_id="categorical", bindings=["s"], marks="grouped_boxes")
    named = build(dict(bindings=dict(s=raw), views=[view]))
    for panel in (direct, named):
        assert [(g["condition"], g["mean"], g["n"]) for g in panel["statistics"].values()] == [
            ("Wet", 21, 2),
            ("Dry", 15, 2),
        ]
        assert all(g["specimens"] == ["1", "2"] for g in panel["statistics"].values())
    path.write_text("Sample,Value (MPa)\nA,20\nB,14\n")
    measured = build(dict(raw, rule_id="categorical", x=0, y=1))
    assert not measured["statistics"]


def test_unreported_linked_records(tmp_path):
    path = tmp_path / "table.csv"
    path.write_text("Sample,Time,Pressure\nA,1,2\nA,2,3\nA,3,5\n")
    paper = dict(
        tables=dict(measurements=dict(source=str(path), layout="records")), samples=dict(A={})
    )
    req = dict(
        name="Trend",
        rule_id="ordinary_xy",
        table="measurements",
        x="Time",
        y="Pressure",
        samples=["A"],
        x_unit_unreported=True,
        y_unit_unreported=True,
        x_direction="descending",
        ticks={"x": [1, 2, 3]},
    )
    [panel], _, _ = service.assemble(project.new(), dict(paper=paper), [req])
    assert panel["spec"]["scales"][0]["direction"] == "descending"
    assert len(unit_review.pending([panel])) == 2


@pytest.mark.parametrize("rule", ["geometry", "ordinary_xy"])
def test_display_aliases_do_not_replace_the_bound_quantity(tmp_path, rule):
    path = tmp_path / "profile.csv"
    path.write_text("Thickness position (mm),Cell density (cells cm⁻³)\n1,1\n2,2\n")
    view = dict(
        id="v",
        rule_id=rule,
        layers=[dict(binding_id="s", marks="point_line", mappings=dict(x=0, y=1))],
    )
    req = dict(bindings=dict(s=dict(source=str(path))), views=[view])
    original = build(req)
    view.update(x_label="x (mm)", y_label="N₀ (cells cm⁻³)")
    panel = build(req)
    assert panel["sources"] == original["sources"]
    assert figure.token(panel)["scientific_hash"] == figure.token(original)["scientific_hash"]
    for title in ("Other (cells cm⁻³)", "N₀ (mm)", "N₀ ×10⁶ (cells cm⁻³)"):
        view.update(y_label=title)
        with pytest.raises(ValueError, match="Axis"):
            build(req)
    path.write_text("Thickness position (mm),Stress (MPa)\n1,1\n2,2\n")
    for title in ("Modulus (MPa)", "Stress (GPa)"):
        view.update(y_label=title)
        with pytest.raises(ValueError, match="Axis"):
            build(req)
