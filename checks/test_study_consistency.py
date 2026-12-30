"""Test saved sample identities, cross-panel review and physical markers in synthetic Studies."""

import pytest

from sciplot_core.current import color_review, figure, themes
from sciplot_core.plot_grammar.marker_selection import marker_occurrence
from sciplot_core.rendering_contract.registry import contract_binding, contract_value
from sciplot_core.study import Study
from test_scale_groups import accept, op, scales
from test_paper_ink import build

pytestmark = pytest.mark.usefixtures("study_home")


def curves(root, name, ids, *, cross=True, n=23, rule="tensile_curve", **kw):
    path = root / f"{name}.csv"
    values = [
        lambda t: 2 + 6 * t,
        lambda t: 6 - 3 * t if cross else 9 + t,
        lambda t: 13 + t,
        lambda t: 16 + t,
    ]
    path.write_text(
        (
            "Strain (%)," + ",".join(["Tensile stress (MPa)"] * len(ids))
            if rule == "tensile_curve"
            else "Time (s)," + ",".join(["Force (N)"] * len(ids))
        )
        + "\n"
        + "".join(
            f"{i}," + ",".join(str(f(i / (n - 1))) for f in values[: len(ids)]) + "\n"
            for i in range(n)
        )
    )
    source = "prepared/" + path.name if root.name == "prepared" else str(path)
    return dict(
        name=name,
        rule_id=rule,
        series=[
            dict(source=source, x=0, y=i, sample_id=s, label="Trace " + s.strip())
            for i, s in enumerate(ids, 1)
        ],
        **kw,
    )


def explicit(panel, sid, color):
    rows = panel.pop("series")
    panel.update(
        samples={sid: dict(color=color)},
        bindings={f"b{i}": e for i, e in enumerate(rows)},
        views=[
            dict(
                id="main",
                rule_id=panel.pop("rule_id"),
                bindings=[f"b{i}" for i in range(len(rows))],
            )
        ],
    )
    return panel


def make(root, *panels, **kw):
    return op(root, "propose", kind="create", figures=list(panels), **kw)


def warnings(reply, code):
    return [
        r for items in reply.get("soft_warnings", {}).values() for r in items if r["code"] == code
    ]


def test_sample_identity_is_candidate_local_and_survives_reordering(tmp_path):
    op(tmp_path, "init")
    p = tmp_path / "prepared"
    a = curves(p, "North", ["Z", "Cold mix"], marks="point_line")
    b = curves(p, "South", [" Cold  mix ", "A"], marks="point_line")
    pending = make(tmp_path, a, b)
    assert not Study(tmp_path).file.exists()
    first = accept(tmp_path, pending)
    old = first["figures"]
    new = curves(p, "West", ["A", "Z", "Cold\u00a0mix", "B"], marks="point_line")
    next_doc = accept(tmp_path, make(tmp_path, new))
    assert next_doc["figures"][:2] == old
    palette = next_doc["paper"]["samples"]
    sequence = ["Z", "Cold mix", "A", "B"]
    assert set(palette) == set(sequence)
    binding = old[0]["spec"]["rendering_contract"]
    for i, k in enumerate(sequence):
        assert palette[k]["color"].lower() == contract_value("palette.colors", binding)[i].lower()
        assert palette[k]["marker"] == contract_value("marker.sequence", binding)[i]
    for fig in next_doc["figures"]:
        for layer in figure.compile_plot(fig)["views"][0]["layers"]:
            profile = palette[layer["sample_id"]]
            line, point = layer["marks"]
            assert layer["label"].startswith("Trace ")
            assert (
                line["style"]["line_color"]
                == point["style"]["marker_color"]
                == profile["color"].lower()
            )
            assert point["style"]["marker"] == profile["marker"]


def test_drift_is_advisory_and_reports_original_ink(tmp_path):
    op(tmp_path, "init")
    p = tmp_path / "prepared"
    doc = accept(tmp_path, make(tmp_path, curves(p, "Left", ["Z", "A"])))
    old = figure.compile_plot(doc["figures"][0])["views"][0]["layers"][1]["marks"][0]["style"][
        "line_color"
    ]
    new = explicit(curves(p, "Right", ["A"]), "A", "#1F9272")
    pre = op(tmp_path, "preflight", kind="create", figures=[new])
    pending = make(tmp_path, new)
    assert pre["status"] == "ready"
    for result in (pre, pending):
        [warning] = warnings(result, "cross_panel_sample_color_drift")
        assert warning["panels"] == ["Left", "Right"] and warning["sample_id"] == "A"
        assert warning["colors"] == [old.lower(), "#1f9272"]
    latest = accept(tmp_path, pending)
    assert latest["figures"][-1]["sample_contract"]["A"]["color"] == "#1f9272"
    assert warning in op(tmp_path, "manuscript_ledger")["cross_panel_consistency"]


@pytest.mark.parametrize(
    "ids,upper,expected", [(["B"], 24.1, True), (["B"], 24, False), (["A"], 45, False)]
)
def test_comparable_upper_limits(tmp_path, ids, upper, expected):
    op(tmp_path, "init")
    p = tmp_path / "prepared"

    def broad(name, ids, maximum):
        panel = curves(p, name, ids, limits=dict(y=[0, maximum]))
        (p / f"{name}.csv").write_text("Strain (%),Tensile stress (MPa)\n0,2\n1,8\n2,14\n")
        return panel

    a = broad("North", ["A"], 16)
    accept(tmp_path, make(tmp_path, a))
    b = broad("South", ids, upper)
    review = op(tmp_path, "preflight", kind="create", figures=[b])
    proposal = make(tmp_path, b)
    code = "cross_panel_scale_mismatch"
    for result in (review, proposal):
        assert bool(warnings(result, code)) == expected
    accept(tmp_path, proposal)
    checks = op(tmp_path, "manuscript_ledger")["cross_panel_consistency"]
    assert any(item["code"] == code for item in checks) == expected
    if expected:
        [hint] = warnings(proposal, code)
        assert hint["panels"] == ["North", "South"] and hint["upper_limits"] == [16, upper]
        assert hint["unit"] == "MPa" and "scale_groups" in hint["message"]
        accept(
            tmp_path,
            op(tmp_path, "propose", kind="revise", paper=scales("North", "South", limits=[0, 30])),
        )
        assert not any(
            item["code"] == code
            for item in op(tmp_path, "manuscript_ledger")["cross_panel_consistency"]
        )


CONTINUOUS = {
    "tensile_curve": ("Strain (%)", "Tensile stress (MPa)"),
    "flexural_curve": ("Strain (%)", "Flexural stress (MPa)"),
    "compression_curve": ("Strain (%)", "Compressive stress (MPa)"),
    "dsc_curve": ("Temperature (°C)", "Heat flow (W/g)"),
    "xrd_pattern": ("Diffraction angle (°)", "Intensity (a.u.)"),
    "ftir_spectrum": ("Wavenumber (cm⁻¹)", "Transmittance (%)"),
    "gpc_sec_chromatogram": ("Time (s)", "Intensity (a.u.)"),
    "rheology_stress_relaxation": ("Time (s)", "Relaxation modulus (Pa)"),
}
SCANS = {
    "rheology_frequency_sweep": ("Angular frequency (rad/s)", "G′ (Pa)"),
    "rheology_temperature_sweep": ("Temperature (°C)", "G′ (Pa)"),
    "dma_frequency_sweep": ("Angular frequency (rad/s)", "E′ (MPa)"),
    "dma_temperature_sweep": ("Temperature (°C)", "E′ (MPa)"),
}


def crossing(root, rule, count, n=211, **options):
    sample_ids = [f"M{i}" for i in range(count)]
    x, y = (CONTINUOUS | SCANS)[rule]
    p = root / "crossing.csv"
    p.write_text(
        ",".join([x] + [y] * count)
        + "\n"
        + "".join(
            str(i + 1)
            + ","
            + ",".join(str(15 + (k - count / 2) * (2 * i / (n - 1) - 1)) for k in range(count))
            + "\n"
            for i in range(n)
        )
    )
    return dict(
        name="Paths",
        rule_id=rule,
        legend=False,
        series=[
            dict(source=str(p), x=0, y=i, sample_id=s, label=s) for i, s in enumerate(sample_ids, 1)
        ],
        **options,
    )


@pytest.mark.parametrize("rule", CONTINUOUS)
@pytest.mark.parametrize("count", range(3, 9))
def test_crossing_traces_keep_domain_lines(tmp_path, rule, count):
    req = crossing(tmp_path, rule, count)
    fig = build(req)
    ir = figure.compile_plot(fig)
    layers = ir["views"][0]["layers"]
    assert len(layers) == count
    for layer in layers:
        [line] = layer["marks"]
        assert line["type"] == "line" and line["style"]["line_style"] == "solid"
        assert len(ir["datasets"][layer["dataset_id"]]["columns"]["x"]["values"]) == 211


@pytest.mark.parametrize("rule", SCANS)
@pytest.mark.parametrize("n", [23, 211])
def test_scans_keep_sparse_physical_points(tmp_path, rule, n):
    ir = figure.compile_plot(build(crossing(tmp_path, rule, 3, n=n)))
    view = ir["views"][0]
    selected = marker_occurrence(ir, view, footprint=lambda m: 3.8 * 25.4 / 144)
    for layer, shape in zip(view["layers"], ["circle", "square", "triangle"], strict=True):
        line, point = layer["marks"]
        style = point["style"]
        assert style["marker_density"] == "physical"
        assert style["marker"] == shape and line["style"]["line_color"] == style["marker_color"]
        assert 2 * style["marker_size_pt"] + style["marker_line_width_pt"] == pytest.approx(3.8)
        indices = selected.indices(point["id"])
        assert indices[0] == 0 and indices[-1] == n - 1 and 3 <= len(indices) <= 13
        assert len(ir["datasets"][layer["dataset_id"]]["columns"]["x"]["values"]) == n


def test_author_choice_wins_over_domain_and_ink(tmp_path):
    line = build(crossing(tmp_path, "dma_temperature_sweep", 3, marks="line"))
    for layer in line["spec"]["views"][0]["layers"]:
        assert [m["type"] for m in layer["marks"]] == ["line"]
    explicit = build(crossing(tmp_path, "tensile_curve", 3, marks="point_line", marker_every=4))
    for layer in explicit["spec"]["views"][0]["layers"]:
        line, point = layer["marks"]
        assert point["style"]["marker_thin_factor"] == 4
        assert point["style"].get("marker_density") != "physical"


def test_advice_does_not_change_nonintersecting_lines(tmp_path):
    fig = build(curves(tmp_path, "Paths", ["K", "M", "Z"], cross=False))
    review = color_review.review(fig, {})["soft_warnings"]
    assert any(w["code"] == "grayscale_indistinguishable_series" for w in review)
    assert all(
        [m["type"] for m in layer["marks"]] == ["line"]
        for layer in fig["spec"]["views"][0]["layers"]
    )


@pytest.mark.parametrize("case", ["explicit", "line_only", "two", "legacy", "separated"])
def test_no_unconditional_point_layer(tmp_path, monkeypatch, case):
    options = {"explicit": {"marks": "line"}, "line_only": {"line_only": True}}.get(case, {})
    if case == "legacy":
        monkeypatch.setattr(themes, "active", lambda *_: contract_binding("sciplot-house-style-v4"))
    req = curves(
        tmp_path,
        "Lines",
        ["K", "M"] if case == "two" else ["K", "M", "Z"],
        cross=case != "separated",
        **options,
    )
    if case == "separated":
        req = explicit(req, "M", "#777777")
        req["samples"].update(K=dict(color="#111111"), Z=dict(color="#BBBBBB"))
    assert all(
        [m["type"] for m in layer["marks"]] == ["line"]
        for layer in build(req)["spec"]["views"][0]["layers"]
    )


def test_records_reuse_explicit_sample_and_rebuild(tmp_path):
    op(tmp_path, "init")
    raw = tmp_path / "prepared"
    original = curves(raw, "Base", ["X", "Blend A"], marks="point_line")
    accepted = accept(tmp_path, make(tmp_path, original))
    path = raw / "freq.csv"
    text = "Sample,Angular frequency (rad/s),G' (Pa)\n" + "".join(
        f"  Blend\u00a0 A ,{k},{k * 5}\n" for k in range(1, 10)
    )
    path.write_text(text)
    table = dict(source="prepared/freq.csv", layout="records")
    req = dict(name="Sweep", table="r", rule_id="rheology_frequency_sweep", x="omega", y="G' (Pa)")
    latest = accept(tmp_path, make(tmp_path, req, paper_config={"tables": {"r": table}}))
    assert latest["paper"]["samples"] == accepted["paper"]["samples"]
    assert path.read_text() == text
    [layer] = figure.compile_plot(latest["figures"][1])["views"][0]["layers"]
    assert layer["sample_id"] == "Blend A"
    assert layer["marks"][1]["style"]["marker"] == "square"
    path.write_text(text.replace(",9,45", ",9,48"))
    rebuilt = accept(tmp_path, op(tmp_path, "rebuild"))
    assert rebuilt["paper"]["samples"] == latest["paper"]["samples"]
    assert rebuilt["figures"][0] == accepted["figures"][0]


@pytest.mark.parametrize("points", [True, False])
def test_statistical_projection_follows_curves(tmp_path, points):
    from test_adaptive_statistics import independent

    op(tmp_path, "init")
    raw = tmp_path / "prepared"
    a = curves(raw, "Base", ["B", "A"])
    stats = independent(raw, dict(points=points))
    for role in ("summary", "replicates"):
        ref = stats["bindings"]["stats"][role]
        ref["source"] = "prepared/" + ref["source"].split("/")[-1]
    pending = make(tmp_path, a, stats)
    assert not warnings(pending, "cross_panel_sample_color_drift")
    doc = accept(tmp_path, pending)
    chart = figure.compile_plot(doc["figures"][1])
    for layer in chart["views"][0]["layers"]:
        profile = doc["paper"]["samples"][layer["sample_id"]]
        for mark in layer["marks"]:
            if mark["type"] == "point":
                assert layer["visible"] is points
            name = {"point": "marker_color", "bar": "border_color", "errorbar": "line_color"}[
                mark["type"]
            ]
            assert mark["style"][name] == profile["color"].lower()


def test_do_not_promote_display_name_or_legacy(tmp_path, monkeypatch):
    op(tmp_path, "init")
    raw = tmp_path / "prepared"
    a = curves(raw, "Raw", ["K"])
    del a["series"][0]["sample_id"]
    doc = accept(tmp_path, make(tmp_path, a))
    assert not doc.get("paper", {}).get("samples")
    legacy = tmp_path / "other"
    op(legacy, "init")
    monkeypatch.setattr(themes, "active", lambda *_: contract_binding("sciplot-house-style-v4"))
    old = accept(legacy, make(legacy, curves(legacy / "prepared", "Old", ["K", "M", "Z"])))
    assert not old.get("paper", {}).get("samples")
    assert all(
        [m["type"] for m in row["marks"]] == ["line"]
        for row in old["figures"][0]["spec"]["views"][0]["layers"]
    )


@pytest.mark.parametrize("gap", [False, True])
def test_uneven_grid_log_crossing_respects_explicit_line(tmp_path, gap):
    ids = ["A", "B", "C"]
    req = curves(
        tmp_path,
        "Log",
        ids,
        rule="ordinary_xy",
        x_scale="log",
        marks="line",
        samples={
            k: dict(color=c) for k, c in zip(ids, ["#111111", "#777777", "#bbbbbb"], strict=True)
        },
    )
    for row, key, values in zip(
        req["series"],
        ids,
        [[(1, 2), (7, 3), (20, 7)], [(1, 5), (4, 5), (18, 5)], [(1, 11), (20, 11)]],
        strict=True,
    ):
        path = tmp_path / (key + ".csv")
        path.write_text(
            "Strain (%),Tensile stress (MPa),Status\n"
            + "".join(f"{x},{y},{'fault' if x == 7 and gap else 'ok'}\n" for x, y in values)
        )
        row.update(source=str(path), y=1)
    view = build(req)["spec"]["views"][0]
    for layer in view["layers"]:
        assert [m["type"] for m in layer["marks"]] == ["line"]


@pytest.mark.parametrize("linked_first", [False, True])
def test_mixed_binding_order(tmp_path, linked_first):
    op(tmp_path, "init")
    raw = tmp_path / "prepared"
    direct = curves(raw, "Direct", ["North", "West"])
    (raw / "freq.csv").write_text(
        "Sample,Angular frequency (rad/s),G' (Pa)\n"
        + "".join(
            f"{s},{k},{k * 5 + i}\n" for i, s in enumerate(["West", "South"]) for k in range(1, 10)
        )
    )
    linked = dict(
        name="Linked", table="r", rule_id="rheology_frequency_sweep", x="omega", y="G' (Pa)"
    )
    panels = [linked, direct] if linked_first else [direct, linked]
    chosen = ["West", "South", "North"] if linked_first else ["North", "West", "South"]
    table = dict(source="prepared/freq.csv", layout="records")
    doc = accept(tmp_path, make(tmp_path, *panels, paper_config={"tables": {"r": table}}))
    binding = doc["figures"][0]["spec"]["rendering_contract"]
    assert [doc["paper"]["samples"][s]["color"] for s in chosen] == contract_value(
        "palette.colors", binding
    )[:3]


def test_summary_and_specimen_spaces_keep_one_identity(tmp_path):
    op(tmp_path, "init")
    raw = tmp_path / "prepared"
    direct = curves(raw, "Direct", ["North", "Cold mix"])
    (raw / "summary.csv").write_text("Sample,Mean (MPa),SD (MPa),n\nCold  mix,4,1,3\n")
    (raw / "values.csv").write_text(
        "Sample,Specimen,Value (MPa)\n" + "".join(f"Cold mix,R{i},{i}\n" for i in [3, 4, 5])
    )
    stats = dict(
        quantity="Strength",
        unit="MPa",
        order=["Cold mix"],
        summary=dict(source="prepared/summary.csv", sample_id=0, mean=1, sd=2, n=3),
        replicates=dict(source="prepared/values.csv", sample_id=0, specimen_id=1, value=2),
    )
    bars = dict(
        name="Bars",
        bindings=dict(stats=stats),
        views=[
            dict(id="main", rule_id="categorical", bindings=["stats"], projection=dict(points=True))
        ],
    )
    doc = accept(tmp_path, make(tmp_path, direct, bars))
    assert len(doc["paper"]["samples"]) == 2
    assert {src["sample_id"] for src in doc["figures"][1]["sources"]} == {"Cold mix"}
    assert "Cold  mix" in (raw / "summary.csv").read_text()


def test_explicit_marker_stays_local_and_precedes_default(tmp_path):
    op(tmp_path, "init")
    raw = tmp_path / "prepared"
    panel = curves(raw, "Specific", ["K"], rule="ordinary_xy", marker="triangle")
    other = curves(raw, "Default", ["K"], rule="ordinary_xy")
    doc = accept(tmp_path, make(tmp_path, panel, other))
    assert doc["paper"]["samples"]["K"]["marker"] == "circle"
    assert [
        figure.compile_plot(f)["views"][0]["layers"][0]["marks"][1]["style"]["marker"]
        for f in doc["figures"]
    ] == ["triangle", "circle"]


@pytest.mark.parametrize("rule", ["tensile_curve", "dma_temperature_sweep"])
def test_published_curves_keep_each_vertex_and_outline(tmp_path, rule):
    import pymupdf
    from test_paper_ink import render

    req = crossing(tmp_path, rule, 3)
    req["legend"] = True
    fig = build(req)
    svg = render(fig, tmp_path)
    with pymupdf.open(tmp_path / "figure.pdf") as doc:
        drawings = doc[0].get_drawings()
    for layer in figure.compile_plot(fig)["views"][0]["layers"]:
        group = next(g for g in svg.iter() if g.get("data-target") == layer["id"])
        line = group.find("{*}polyline")
        assert len(line.get("points").split()) == 211
        glyphs = group.findall("{*}path")
        if rule == "tensile_curve":
            assert not glyphs
        else:
            assert 4 <= len(glyphs) <= 12 and all(
                g.get("fill") == line.get("stroke") for g in glyphs
            )
        rgb = tuple(bytes.fromhex(line.get("stroke")[1:]))
        strokes = [
            d
            for d in drawings
            if d.get("color")
            and d["type"] in ("s", "fs")
            and tuple(round(v * 255) for v in d["color"]) == rgb
        ]
        assert len(strokes) == (len(glyphs) + 1 if glyphs else 0)  # includes legend markers
        assert all(d["rect"].width + d["width"] == pytest.approx(3.8, abs=0.02) for d in strokes)


def test_archived_and_new_shape_sequences():
    from sciplot_core.rendering_contract.palettes import bind_palette, for_new_panel

    archived = dict(
        contract_binding(),
        content_hash="2362d1d74fbb5991b0295d4130c08ea2b56fc8e159fd84dd25482c68ed3a52e9",
    )
    assert contract_value("marker.sequence", archived) == [
        "circle",
        "square",
        "diamond",
        "triangle",
    ]
    for contract in [
        for_new_panel(archived),
        bind_palette(archived, "refined_bright_8"),
        contract_binding(),
    ]:
        sequence = contract_value("marker.sequence", contract)
        assert sequence[:6] == [
            "circle",
            "square",
            "triangle",
            "diamond",
            "triangledown",
            "hexagon",
        ]
        assert sequence[-2:] == ["cross", "plus"]


def test_sample_order_and_aliases_are_advisory(tmp_path):
    op(tmp_path, "init")
    p = tmp_path / "prepared"
    figures = [
        curves(p, name, ids)
        for name, ids in (
            ("First", ["Control", "B", "C"]),
            ("Reverse", ["B", "Control"]),
            ("Subset", ["Control", "B"]),
            ("Batches", ["37E0", "55E0", "e0", "E0"]),
            ("Trials", ["Resin", "Resin7", "V-PA", "vpa"]),
            ("Origins", ["rPA"]),
        )
    ]
    result = op(tmp_path, "preflight", kind="create", figures=figures)
    assert result["status"] == "ready"
    [order] = warnings(result, "cross_panel_sample_order_drift")
    assert order["panels"] == ["First", "Reverse"]
    assert [set(w["sample_ids"]) for w in warnings(result, "suspected_sample_alias_split")] == [
        {"37E0", "55E0", "e0", "E0"},
        {"Resin", "Resin7"},
        {"V-PA", "vpa", "rPA"},
    ]


def test_specimens_follow_their_material_without_enrolling_stages(tmp_path):
    op(tmp_path, "init")
    p = tmp_path / "prepared"
    series = curves(p, "Traces", ["Resin", "Resin", "Other"])
    for item, number in zip(series["series"], ("#11", "#2", "#3"), strict=True):
        item.update(specimen_id=number, label=item["sample_id"] + " " + number)
    (p / "stages.csv").write_text("Stage,Time (s)\nFilling,12\nPacking,8\nSeparation,5\n")
    stage = dict(
        name="Stages",
        source="prepared/stages.csv",
        x=0,
        y=1,
        rule_id="categorical",
        marks="bar",
        x_label="Stage",
    )
    result = make(tmp_path, series, stage, curves(p, "Single", ["Resin"]))
    doc = accept(tmp_path, result)
    profiles = doc["paper"]["samples"]
    assert set(profiles) == {"Resin", "Other"}
    assert not warnings(result, "cross_panel_sample_color_drift")
    first, second, _ = figure.compile_plot(doc["figures"][0])["views"][0]["layers"]
    assert (
        first["marks"][0]["style"]["line_color"]
        != second["marks"][0]["style"]["line_color"]
        == profiles["Resin"]["color"].lower()
    )
    [layer] = figure.compile_plot(doc["figures"][1])["views"][0]["layers"]
    assert layer["marks"][0]["style"]["border_color"] == "#526f85"
