"""Distribution ink must be millimetre-based and never leak into measurements."""

from copy import deepcopy
from itertools import combinations
import json
from math import dist

import pytest
from sciplot_core.current import figure, project, public_data, service, workbook
from sciplot_core.plot_grammar.mark_geometry import coordinates, fraction
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.study import mcp, manuscript_ledger
from test_category_comparisons import request, joint, box
from test_paper_ink import build, render


def native_positions(ir, layer, mark):
    data = coordinates(ir, layer)
    x, y, w, h = ir["layout"]["panels"][0]["plot_mm"]
    sx, sy = ir["scales"]
    positions = [
        (x + w * fraction(a, sx), y + h * fraction(b, sy))
        for a, b in zip(data["x"], data["y"], strict=True)
    ]
    style = mark["style"]
    diameter = (2 * style["marker_size_pt"] + style["marker_line_width_pt"]) * 25.4 / 72 + 0.15
    for a, b in combinations(positions, 2):
        assert dist(a, b) >= diameter - 1e-8
    assert any(
        n["settings"].get("xData") == data["x"]
        for n in drawing_plan(ir)
        if n.get("mark_id") == mark["id"]
    )
    return data


@pytest.mark.parametrize("mode", ["beeswarm", "beeswarm_right", "none"])
def test_actual_dodge(tmp_path, mode):
    values = [5, 5, 5.025, 5, 8, 2]
    req = request(
        tmp_path,
        "Sample,Stress (MPa)\n" + "".join(f"A,{v}\n" for v in values) + "B,4\nB,4\n",
        marks="point",
        point_dodge=mode,
        y=1,
    )
    fig = build(req)
    frozen = deepcopy(fig["datasets"])
    ir = figure.compile_plot(fig)
    layer = ir["views"][0]["layers"][0]
    data = coordinates(ir, layer)
    assert data["y"] == values + [4, 4]
    x = data["x"]
    if mode == "none":
        assert x == [1] * 6 + [2, 2]
    else:
        assert data == native_positions(ir, layer, layer["marks"][0])
        assert min(x[:6]) < 1 < max(x[:6]) if mode == "beeswarm" else min(x[:6]) >= 1
        assert x[0] == x[4] == x[5] == 1
    assert data == coordinates(figure.compile_plot(fig), layer)
    assert fig["datasets"] == frozen and next(iter(frozen.values()))["columns"]["x"]["values"] == [
        1
    ] * 6 + [2, 2]
    assert [row[0] for row in list(public_data.sheet(fig).rows())[-6:]] == values
    render(fig, tmp_path)


def test_dense_determinism():
    from sciplot_core.plot_layout.beeswarm import offsets

    got = offsets([6] * 41, 2.0, 10.0)
    assert got[0] == 0 and min(got) == pytest.approx(-10) and max(got) == pytest.approx(10)
    assert sorted(got) == pytest.approx([i / 2 for i in range(-20, 21)])
    assert got == offsets([6] * 41, 2.0, 10.0)
    assert offsets([0.0, 1.2, 4.0], 2.0, 10.0, right=True) == pytest.approx([0, 1.6, 0])


@pytest.mark.parametrize("where", ["view", "projection"])
def test_joint_dodge(tmp_path, where):
    req = joint(tmp_path)
    v = req["views"][0]
    (v if where == "view" else v["projection"])["point_dodge"] = "beeswarm"
    fig = build(req)
    ir = figure.compile_plot(fig)
    for layer in ir["views"][0]["layers"]:
        if layer.get("specimens"):
            assert layer["point_dodge"] == "beeswarm"
            native_positions(ir, layer, layer["marks"][0])
    assert all(f["n"] == 3 for f in manuscript_ledger.panel_facts(fig))
    render(fig, tmp_path)


def distribution(root, density=True):
    p = root / "specimens.csv"
    p.write_text(
        "Sample,Specimen,Force (N)\n"
        + "".join(
            f"{s},{s}{i},{v}\n"
            for s, avg in (("A", 4), ("B", 7))
            for i, v in enumerate([avg - 1, avg, avg, avg + 1])
        )
    )
    raw = dict(
        quantity="Force",
        unit="N",
        boxes={"A": box(4), "B": box(7)},
        replicates=dict(source=str(p), sample_id=0, specimen_id=1, value=2),
    )
    if density:
        kde = root / "prepared_density.csv"
        kde.write_text(
            "Sample,Force (N),Density\n"
            + "".join(
                f"{s},{v},{d}\n"
                for s, avg in (("A", 4), ("B", 7))
                for v, d in [(avg - 2, 0), (avg - 1, 2), (avg, 5), (avg + 1, 1), (avg + 2, 0)]
            )
        )
        raw["density"] = dict(
            source=str(kde),
            sample_id=0,
            value=1,
            density=2,
            derived=dict(inputs=["force"], method="kde", params=dict(bandwidth=0.5)),
        )
    return dict(
        name="Fig1a",
        panel_size="120x75",
        bindings=dict(force=raw),
        views=[
            dict(
                id="main",
                rule_id="raincloud_distribution" if density else "half_box_beeswarm",
                bindings=["force"],
            )
        ],
    )


@pytest.mark.parametrize("density", [False, True])
def test_cloud_purity_and_replay(tmp_path, density):
    req = distribution(tmp_path, density)
    doc = project.new()
    [fig], _, _ = service.assemble(doc, {}, [req])
    ir = figure.compile_plot(fig)
    layers = ir["views"][0]["layers"]
    clouds = [layer for layer in layers if any(m["type"] == "polygon" for m in layer["marks"])]
    assert bool(clouds) == density
    for layer in clouds:
        assert layer["marks"][0]["style"]["fill_opacity"] <= 0.45
        xs = coordinates(ir, layer)["x"]
        assert all(0 < round(x) - x <= 0.48 for x in xs if x is not None)
    points = 0
    for layer in layers:
        for mark in layer["marks"]:
            if mark["type"] == "point" and layer.get("visible", True):
                data = native_positions(ir, layer, mark)
                assert all(0 < x - round(x) < 0.49 for x in data["x"])
                points += len(data["x"])
    assert points == 8
    facts = list(manuscript_ledger.panel_facts(fig))
    assert sorted((f["sample_id"], f["n"], f["min"], f["max"]) for f in facts) == [
        ("A", 4, 3, 5),
        ("B", 4, 6, 8),
    ]
    sheets = {"Fig1a": public_data.sheet(fig)}
    assert list(sheets["Fig1a"].rows())[-4:] == [[3, 6], [4, 7], [4, 7], [5, 8]]
    path = tmp_path / "Source Data.xlsx"
    workbook.write(path, sheets)
    assert workbook.verify(path, sheets)
    target = tmp_path / "Paper.sciplot"
    project.save(target, doc, None)
    for p in tmp_path.glob("*.csv"):
        p.unlink()
    replay, _ = project.read(target)
    assert figure.compile_plot(replay["figures"][0]) == ir
    render(fig, tmp_path)


@pytest.mark.parametrize(
    "error",
    ["negative", "changed", "missing", "duplicate", "opacity", "unsorted", "unit", "invalid_box"],
)
def test_density_evidence_required(tmp_path, error):
    req = distribution(tmp_path)
    raw = req["bindings"]["force"]
    p = tmp_path / "prepared_density.csv"
    if error == "negative":
        p.write_text(p.read_text().replace("A,4,5", "A,4,-5"))
    elif error == "changed":
        raw["density"]["derived"]["inputs"] = ["absent"]
    elif error == "missing":
        raw["density"].pop("derived")
    elif error == "duplicate":
        p = tmp_path / "specimens.csv"
        p.write_text(p.read_text().replace("A,A1", "A,A0"))
    elif error == "opacity":
        req["views"][0].update(
            rule_id="categorical", raincloud=dict(enabled=True, fill_opacity=0.7)
        )
    elif error == "unsorted":
        p.write_text(p.read_text().replace("A,4,5", "A,2,5"))
    elif error == "unit":
        p.write_text(p.read_text().replace("Force (N)", "Force (MPa)"))
    else:
        raw["boxes"]["B"]["q1"] = 3
    with pytest.raises(
        ValueError, match="density|Density|inputs|derived|evidence|opacity|specimen|box|unit"
    ):
        build(req)


ARCHETYPES = "grouped_bars span_bar dumbbell lollipop raincloud step_area_zoom bubble_4d parametric_curves tradeoff_cross quiver_field ashby operando_vertical stacked_ribbons scatter_3d waterfall_3d surface_3d energy_pathway orientation_rose matrix_plot joint_plot facet_grid mirror_plot alluvial_flow parallel_coordinates".split()


def test_catalog_index_and_templates(tmp_path):
    overview = mcp.rules({})
    assert overview["archetypes"] == ARCHETYPES
    assert len(json.dumps(overview)) < 650
    for name in ARCHETYPES:
        result = mcp.call(
            tmp_path, None, dict(name="sciplot_rules_catalog", arguments=dict(archetype=name))
        )
        assert not result["isError"], result
        item = json.loads(result["content"][0]["text"])
        assert item["archetype"] == name and item["columns"] and item["switches"]
        assert 5 <= len(item["template"].splitlines()) <= 10
        assert json.loads(item["template"])["name"]


@pytest.mark.parametrize(
    ("word", "target"),
    [
        ("raincloud", "raincloud"),
        ("dumbbell", "dumbbell"),
        ("energy level", "span_bar"),
        ("bubble", "bubble_4d"),
        ("grouped", "grouped_bars"),
        ("pareto", "tradeoff_cross"),
    ],
)
def test_catalog_synonyms(word, target):
    assert mcp.rules(dict(query=word))["archetype"] == target


def test_summary_and_raw_views(tmp_path):
    req = distribution(tmp_path, True)
    p = tmp_path / "summary.csv"
    p.write_text("Sample,Mean (N),SD (N),n\nA,4,0.816496580927726,4\nB,7,0.816496580927726,4\n")
    req["bindings"]["force"]["summary"] = dict(source=str(p), sample_id=0, mean=1, sd=2, n=3)
    req["views"][0].update(rule_id="categorical", raincloud=dict(enabled=True))
    fig = build(req)
    assert len(fig["statistics"]) == 2
    assert all(f["n"] == 4 for f in manuscript_ledger.panel_facts(fig))
    assert list(public_data.sheet(fig).rows())[-4:] == [[3, 6], [4, 7], [4, 7], [5, 8]]
    render(fig, tmp_path)


def test_cloud_study_and_ledger(tmp_path):
    from sciplot_core.study import Study, handle, statistical_report

    study = Study(tmp_path)
    study.init("Distribution")
    req = distribution(tmp_path / "prepared")
    for key in ("replicates", "density"):
        opts = req["bindings"]["force"][key]
        opts["source"] = opts["source"].removeprefix(str(tmp_path) + "/")
    for summary in req["bindings"]["force"]["boxes"].values():
        del summary["mean"]
    proposal = handle(tmp_path, dict(op="propose", kind="create", figures=[req]))
    handle(tmp_path, dict(op="accept", proposal_id=proposal["proposal_id"]))
    fig = study.document()[0]["figures"][0]
    assert len(fig["datasets"]["force_density"]["columns"]["density"]["values"]) == 10
    assert len(fig["datasets"]["force"]["columns"]["x"]["values"]) == 8
    derived = fig["bindings"]["force_density"]["input"]["derived"]
    assert set(derived["input_hashes"]) == {"force"} and derived["result_hash"]
    report = statistical_report.compile_summary({"Fig1a": fig}, {"Fig1a": "Fig 1a"}).decode()
    assert "IQR" in report and "4" in report and "Density" not in report
    assert {f["sample_id"] for f in manuscript_ledger.panel_facts(fig)} == {"A", "B"}


def test_cloud_distinguishes_density_from_replicates(tmp_path):
    req = distribution(tmp_path)
    req["bindings"]["kde"] = req["bindings"]["force"].pop("density")
    view = req["views"][0]
    view["bindings"].append("kde")
    with pytest.raises(ValueError, match="one categorical replicate binding") as caught:
        build(req)
    assert "density" in str(caught.value) and "bindings" in str(caught.value)
    view.update(bindings=["force"], density="kde")
    fig = build(req)
    assert fig["bindings"]["kde"]["input"]["derived"]["inputs"] == ["force"]
    assert sorted(f["n"] for f in manuscript_ledger.panel_facts(fig)) == [4, 4]


def test_cloud_single_request(tmp_path):
    req = distribution(tmp_path)
    raw = req["bindings"]["force"]
    raw["density"]["derived"]["inputs"] = ["observations"]
    fig = build(dict(name="Fig1a", rule_id="categorical", raincloud=dict(enabled=True), **raw))
    assert list(public_data.sheet(fig).rows())[-4:] == [[3, 6], [4, 7], [4, 7], [5, 8]]
    render(fig, tmp_path)


def test_step_recipe(tmp_path):
    req = json.loads(mcp.rules({"archetype": "step_area_zoom"})["template"])
    p = tmp_path / "data.csv"
    p.write_text("Time (s),Output (V)\n0,2\n1,3\n2,4\n3,2\n4,7\n5,3\n6,2\n7,3\n8,2\n")
    req["bindings"]["signal"]["source"] = str(p)
    render(build(req), tmp_path)


def test_density_rebind_is_atomic(tmp_path):
    from sciplot_core.current.geometry import StatisticsPending

    req = distribution(tmp_path)
    doc = project.new()
    [fig], _, _ = service.assemble(doc, {}, [req])
    raw = req["bindings"]["force"]
    p = tmp_path / "specimens.csv"
    p.write_text(p.read_text().replace("A,A0,3", "A,A0,2").replace("A,A3,5", "A,A3,6"))
    update = dict(force=dict(replicates=dict(source=str(p)), boxes=deepcopy(raw["boxes"])))
    update["force"]["boxes"]["A"].update(whisker_low=2, whisker_high=6)
    before = deepcopy(fig)
    with pytest.raises(StatisticsPending):
        service.replace_measurements(fig, doc, dict(bindings=update), {})
    assert fig == before
    density = tmp_path / "prepared_density.csv"
    density.write_text(density.read_text().replace("A,4,5", "A,4,2.5"))
    update["force_density"] = raw["density"]
    service.replace_measurements(fig, doc, dict(bindings=update), {})
    figure.fit(fig)
    assert list(public_data.sheet(fig).rows())[-4:] == [[2, 6], [4, 7], [4, 7], [6, 8]]
    assert next(manuscript_ledger.panel_facts(fig))["box"]["whisker_low"] == 2
    render(fig, tmp_path)


def test_no_relabelled_box_evidence(tmp_path):
    from sciplot_core.current.view_graph import validate_graph

    fig = build(distribution(tmp_path, False))
    box_mark = next(
        m
        for layer in fig["spec"]["views"][0]["layers"]
        for m in layer["marks"]
        if m["type"] == "boxplot"
    )
    box_mark["summary"] = dict(box_mark["summary"], q1=3.8)
    with pytest.raises(ValueError, match="box|Box"):
        validate_graph(fig)


def test_transposed_joint_replication_preserves_response(tmp_path):
    req = joint(tmp_path)
    req["views"][0]["orientation"] = "horizontal_bars"
    fig = build(req)
    ir = figure.compile_plot(fig)
    for layer in ir["views"][0]["layers"]:
        if layer.get("specimens"):
            displayed = coordinates(ir, layer)
            raw = fig["datasets"][layer["dataset_id"]]["columns"]["y"]["values"]
            assert displayed["x"] == raw
    render(fig, tmp_path)
