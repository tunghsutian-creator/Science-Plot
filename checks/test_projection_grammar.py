"""Measured roles and display choices must survive a round trip independently."""

from copy import deepcopy
from statistics import mean, stdev

import pytest

from sciplot_core.current import figure, project, service, view_graph
from sciplot_core.plot_grammar.mark_geometry import data_coordinates, mark_data_geometry
from sciplot_core.study import manuscript_ledger, recipes, source_data, statistical_report


def assemble(req, paper=None):
    doc = project.new()
    [panel], _, _ = service.assemble(doc, dict(paper=paper or {}), [req])
    figure.compile_plot(panel)
    return doc, panel


def clone_view(panel):
    recipe = recipes.extract(panel)
    return recipes.prepare_view(recipe["views"][0], recipe, {})


@pytest.mark.parametrize("reverse", [False, True])
def test_curve_and_one_warning_share_identity_but_not_marks(tmp_path, reverse):
    full = tmp_path / "curve.csv"
    warn = tmp_path / "warning.csv"
    full.write_text("Time (s),Stress (MPa)\n1,3\n2,4\n3,5\n")
    warn.write_text("Time (s),Stress (MPa)\n4,6\n")
    layers = [
        dict(binding_id="main", marks=["line", "point"]),
        dict(binding_id="warning", marks="point"),
    ]
    if reverse:
        layers.reverse()
    bindings = dict(
        main=dict(source=str(full), x=0, y=1, sample_id="E0", label="E0"),
        warning=dict(source=str(warn), x=0, y=1, sample_id="E0", label="E0 WMa"),
    )
    req = dict(
        name="Fig2b",
        bindings=bindings,
        views=[dict(id="main", rule_id="ordinary_xy", layers=layers)],
    )
    _, panel = assemble(req)
    for item in (panel, assemble(dict(req, views=[clone_view(panel)]))[1]):
        assert {s["sample_id"] for s in item["sources"]} == {"E0"}
        assert {
            layer["binding_id"]: {m["type"] for m in layer["marks"]}
            for layer in item["spec"]["views"][0]["layers"]
        } == dict(main={"line", "point"}, warning={"point"})
        assert item["datasets"]["warning"]["columns"]["y"]["values"] == [6]
    bindings["warning"].update(label="E0")
    with pytest.raises(ValueError, match="distinct"):
        assemble(req)
    bindings["warning"].update(sample_id="E1")
    bindings["main"].update(label="E1")
    with pytest.raises(ValueError, match="borrowing|label"):
        assemble(req)


def test_window_clips_ink_only_and_checks_intersections_and_log(tmp_path):
    path = tmp_path / "full.csv"
    path.write_text("Time (s),Stress (MPa),Status\n0.01,1,open\n1,4,ok\n100,5,last\n")
    req = dict(
        name="Fig3f",
        rule_id="ordinary_xy",
        source=str(path),
        x=0,
        y=1,
        marks="line",
        x_scale="log",
        clip_to_limits=True,
        limits=dict(x=[0.02, 0.5]),
    )
    _, panel = assemble(req)  # A segment crosses the frame. Neither endpoint is inside.
    ds = next(iter(panel["datasets"].values()))
    assert ds["provenance"]["sources"][0]["rows"] == [1, 2, 3]
    assert list(source_data.rows(panel))[-3:] == [[0.01, 1, "open"], [1, 4, "ok"], [100, 5, "last"]]
    view = clone_view(panel)
    assert view["limits"]["x"] == [0.02, 0.5] and view["clip_to_limits"]
    for override in (
        dict(limits={}),
        dict(limits=dict(x=[0, 1])),
        dict(limits=dict(x=[110, 120])),
        dict(marks="point"),
        dict(clip_to_limits=1),
    ):
        with pytest.raises(ValueError):
            assemble(dict(req, **override))


def test_axis_display_admits_bound_description_and_rejects_other_physics(tmp_path):
    path = tmp_path / "signal.csv"
    path.write_text("Strain (%),Tensile stress (MPa)\n0,0\n1,2\n2,4\n")
    req = dict(
        name="Fig1c",
        rule_id="tensile_curve",
        source=str(path),
        x=0,
        y=1,
        x_label="Engineering strain, ε (%)",
        y_label="Engineering stress, σ (MPa)",
    )
    _, panel = assemble(req)
    assert [s["quantity"] for s in panel["spec"]["scales"]] == ["strain", "tensile"]
    for override in (
        dict(x_label="Strain, Temperature (%)"),
        dict(y_label="Specific tensile stress (MPa)"),
        dict(y_label="Tensile stress, strain (MPa)"),
        dict(y_label="Engineering stress (GPa)"),
    ):
        with pytest.raises(ValueError):
            assemble(dict(req, **override))
    path.write_text("Angular frequency (rad/s),Storage modulus (Pa)\n1,2\n2,3\n4,7\n")
    sweep = dict(name="Fig2c", rule_id="rheology_frequency_sweep", source=str(path), x=0, y=1)
    assemble(dict(sweep, y_label="Storage modulus, G′ (Pa)"))
    for text in ("Storage modulus, G″", "Loss modulus, G′", "Normalized storage modulus"):
        with pytest.raises(ValueError):
            assemble(dict(sweep, y_label=text + " (Pa)"))


def test_ordered_groups_sort_only_projected_channels_and_rebind(tmp_path):
    path = tmp_path / "response.csv"
    path.write_text(
        "Sample,Condition,Speed (mm/s),Low (mm/s),High (mm/s)\n"
        "A,Dry,1,0,2\nB,Dry,2,1,3\nC,Dry,3,2,4\n"
        "C,Wet,30,29,31\nA,Wet,10,9,11\nB,Wet,20,19,21\n"
    )
    req = dict(
        name="Fig3d",
        rule_id="categorical",
        source=str(path),
        x=0,
        condition=1,
        y=2,
        low=3,
        high=4,
        marks="point_line",
    )
    doc, panel = assemble(req, dict(samples={k: {} for k in "ABC"}, conditions=["Dry", "Wet"]))
    for last in [30, 30.5]:
        if last != 30:
            path.write_text(path.read_text().replace("Wet,30,", "Wet,30.5,"))
            view_graph.rebind(
                panel,
                doc,
                dict(bindings=dict(records=dict(source=str(path)))),
                {},
                incremental=True,
            )
        ds = panel["datasets"]["records:c1"]
        assert ds["provenance"]["sources"][0]["rows"] == [4, 5, 6]
        assert ds["columns"]["y"]["values"] == [last, 10, 20]
        assert panel["sources"][1]["category_ids"] == {s: s for s in "ABC"}
        facts = list(manuscript_ledger.panel_facts(panel))
        assert {(r["sample_id"], r["condition"]): r["mean"] for r in facts} == {
            ("A", "Dry"): 1,
            ("B", "Dry"): 2,
            ("C", "Dry"): 3,
            ("A", "Wet"): 10,
            ("B", "Wet"): 20,
            ("C", "Wet"): last,
        }
        ir = figure.compile_plot(panel)
        xy = data_coordinates(ir["datasets"], ir["views"][0]["layers"][1])
        assert xy["x"] == pytest.approx([1.19, 2.19, 3.19])
        assert (
            xy["y"] == [10, 20, last]
            and xy["y_low"] == [9, 19, 29]
            and xy["y_high"] == [11, 21, 31]
        )
        assert list(source_data.rows(panel))[-1][-3:] == [last, 29, 31]
    path.write_text(path.read_text().replace("A,Wet", "C,Wet"))
    with pytest.raises(ValueError, match="matching categories"):
        assemble(req)


SAMPLES = ["E0", "E2", "E3", "E4"]
CONDITIONS = ["33%", "50%"]


def repeats(path, *, missing=()):
    cells = {
        (s, c): [20 + 10 * i + 3 * j + k for k in range(5)]
        for i, s in enumerate(SAMPLES)
        for j, c in enumerate(CONDITIONS)
        if (s, c) not in missing
    }
    # Each ID can recur across different groups. Condition order in the file is reversed.
    rows = [
        f"{s},{c},r{k},{values[k]}" for k in range(5) for (s, c), values in reversed(cells.items())
    ]
    path.write_text("Sample,Condition,Specimen,Value (MPa)\n" + "\n".join(rows) + "\n")
    return cells


def statistics(path):
    return dict(
        name="Fig5d",
        panel_size="90x55",
        quantity="Tensile strength",
        replicates=dict(source=str(path), specimen_id="Specimen"),
        order=SAMPLES,
        marks="grouped_points",
        connect=True,
        projection=dict(points=True, errorbar=True),
    )


def projected(panel):
    ir = figure.compile_plot(panel)
    return [
        [
            data_coordinates(ir["datasets"], layer)
            for layer in v["layers"]
            if layer["role"] == "guide"
        ]
        for v in ir["views"]
    ]


def test_sample_sd_and_measured_ids_survive_rebinding_and_one_mean_path_per_condition(tmp_path):
    path = tmp_path / "measurements.csv"
    cells = repeats(path)
    doc, panel = assemble(statistics(path), dict(conditions=CONDITIONS))
    assert len(panel["datasets"]) == len(panel["sources"]) == 16
    assert all(ds["provenance"]["sources"] for ds in panel["datasets"].values())
    assert {src["statistic_role"] for src in panel["sources"]} == {"summary", "replicates"}
    assert clone_view(panel)["connect"]
    assert len(panel["statistics"]) == 8
    facts = list(manuscript_ledger.panel_facts(panel))
    assert len(facts) == 8 and sum(x["n"] for x in facts) == 40
    report = statistical_report.compile_summary({"Fig5d": panel}, {"Fig5d": "Fig 5d"}).decode()
    assert "n = 5 per group (8 groups)" in report and "Mean ± SD (ddof=1)" in report
    for refresh in (False, True):
        if refresh:
            header, *rows = path.read_text().splitlines()
            path.write_text(
                header
                + "\n"
                + "\n".join(reversed(rows)).replace("E0,33%,r0,20", "E0,33%,r0,25")
                + "\n"
            )
            cells["E0", "33%"][0] = 25
            view_graph.rebind(
                panel,
                doc,
                dict(bindings=dict(observations=dict(replicates=dict(source=str(path))))),
                {},
                incremental=True,
            )
            figure.fit(panel)
        ir = figure.compile_plot(panel)
        [paths] = projected(panel)
        assert len(paths) == 2
        for j, c in enumerate(CONDITIONS):
            line = next(p for p in paths if (p["x"][0] < 1) == (j == 0))
            assert line["x"] == pytest.approx([i + 1 + [-0.19, 0.19][j] for i in range(4)])
            assert line["y"] == [mean(cells[s, c]) for s in SAMPLES]
        for key, record in panel["statistics"].items():
            s, c = record["sample_id"], record["condition"]
            ys = cells[s, c]
            assert dict(zip(record["specimens"], record["values"], strict=True)) == {
                f"r{i}": v for i, v in enumerate(ys)
            }
            layer = next(
                item for item in ir["views"][0]["layers"] if item["dataset_id"] == key + ":summary"
            )
            assert "point_dodge" not in layer
            data = data_coordinates(ir["datasets"], layer)
            point, error = layer["marks"]
            assert point["style"]["marker_color"] == error["style"]["line_color"]
            [stem] = mark_data_geometry(data, error)
            for (x, y), sign in zip(stem.points, [-1, 1], strict=True):
                assert x == pytest.approx(SAMPLES.index(s) + 1 + [-0.19, 0.19][CONDITIONS.index(c)])
                assert y == pytest.approx(mean(ys) + sign * stdev(ys))
    before = deepcopy(panel)
    path.write_text(path.read_text().replace("E0,33%", "E0,80%"))
    with pytest.raises(ValueError, match="group keys"):
        view_graph.rebind(
            panel,
            doc,
            dict(bindings=dict(observations=dict(replicates=dict(source=str(path))))),
            {},
            incremental=True,
        )
    assert panel == before


def test_missing_and_hidden_cells_do_not_join_across_slots_or_views(tmp_path):
    path = tmp_path / "measurements.csv"
    repeats(path, missing={("E2", "50%")})
    req = statistics(path)
    raw = {k: req[k] for k in ("quantity", "replicates", "order")}
    views = [
        dict(
            id=name,
            rule_id="categorical",
            bindings=["stats"],
            marks="grouped_points",
            connect=True,
            projection=dict(points=points, errorbar=True),
        )
        for name, points in [("all", True), ("means", False)]
    ]
    _, panel = assemble(
        dict(name="Fig5d", panel_size="120x112.5", bindings=dict(stats=raw), views=views),
        dict(conditions=CONDITIONS),
    )
    for lines in projected(panel):
        assert sorted([p["y"] for p in lines]) == [[22, 32, 42, 52], [45, 55]]
    assert not clone_view(panel)["projection"]["bar"]
    for layer in panel["spec"]["views"][1]["layers"]:
        if layer.get("connected") and layer["sample_id"] == "E3":
            layer["visible"] = False
    first, second = projected(panel)
    assert len(first) == 2 and [p["y"] for p in second] == [[22, 32]]


def test_connect_cannot_invent_stats_or_redefine_the_projection(tmp_path):
    path = tmp_path / "measurements.csv"
    repeats(path)
    req = statistics(path)
    for changes in (
        dict(projection=dict(connect=True)),
        dict(marks="grouped_boxes"),
        dict(connect="yes"),
        dict(marks="line"),
        dict(n=4),
        dict(connect="paired"),
        dict(connect="median"),
    ):
        with pytest.raises(ValueError):
            assemble(dict(req, **changes))
    path.write_text(path.read_text().replace("E0,33%,r1", "E0,33%,r0"))
    with pytest.raises(ValueError, match="specimen"):
        assemble(req)


def test_external_summary_connects_only_supplied_means_and_cannot_show_observations(tmp_path):
    path = tmp_path / "reported.csv"
    path.write_text(
        "Sample,Condition,n,Mean (MPa),SD (MPa)\n"
        "A,Dry,3,11,1\nB,Dry,4,15,2\nA,Wet,3,12,1\nB,Wet,4,18,3\n"
    )
    req = dict(
        name="Summary",
        quantity="Tensile strength",
        summary=dict(source=str(path), sample_id=0, condition=1, n=2, mean=3, sd=4),
        marks="grouped_points",
        connect=True,
    )
    _, panel = assemble(req)
    assert all(r["summary_only"] and not r["values"] for r in panel["statistics"].values())
    assert [p["y"] for p in projected(panel)[0]] == [[11, 15], [12, 18]]
    assert clone_view(panel)["projection"]["points"] is False
    assert len(panel["datasets"]) == 4
    assert list(source_data.rows(panel))[-1] == ["B", "Wet", 4, 18, 3, 15, 21]
    with pytest.raises(ValueError, match="no measured points"):
        assemble(dict(req, projection=dict(points=True)))


@pytest.mark.parametrize("kind", ["point", "bar"])
def test_single_values_keep_missing_slots_in_guides_and_workbook(tmp_path, kind):
    path = tmp_path / "values.csv"
    path.write_text(
        "Sample,Condition,Pressure (MPa)\nA,Dry,2\nB,Dry,3\nC,Dry,4\nD,Dry,5\n"
        "A,Wet,2\nD,Wet,8\nC,Wet,7\n"
    )
    req = dict(
        name="Series",
        source=str(path),
        rule_id="categorical",
        x=0,
        y=2,
        condition=1,
        marks=kind,
        connect=True,
    )
    cfg = dict(conditions=["Dry", "Wet"])
    doc, panel = assemble(req, cfg)
    assert not panel["statistics"]
    assert all(f["n"] is None for f in manuscript_ledger.panel_facts(panel))
    assert len(panel["datasets"]) == 7
    assert all(
        [m["type"] for m in layer["marks"]] == [kind]
        for layer in panel["spec"]["views"][0]["layers"]
    )
    assert [p["y"] for p in projected(panel)[0]] == [[2, 3, 4, 5], [7, 8]]
    assert list(source_data.rows(panel))[-4:] == [
        ["A", 2, 2],
        ["B", 3, None],
        ["C", 4, 7],
        ["D", 5, 8],
    ]
    assert clone_view(panel)["connect"] and clone_view(panel)["marks"] == kind
    path.write_text(path.read_text().replace("D,Wet,8", "D,Wet,9"))
    view_graph.rebind(
        panel, doc, dict(bindings=dict(records=dict(source=str(path)))), {}, incremental=True
    )
    figure.fit(panel)
    assert projected(panel)[0][-1]["y"] == [7, 9]
    path.write_text(path.read_text() + "A,Wet,2\n")
    with pytest.raises(ValueError, match="one value"):
        assemble(req, cfg)


@pytest.mark.parametrize(
    "kind,center",
    [
        ("grouped_bars", True),
        ("grouped_points", True),
        ("grouped_boxes", "mean"),
        ("grouped_boxes", "median"),
    ],
)
def test_center_guides_use_evidence_without_new_observations(tmp_path, kind, center):
    path = tmp_path / "measurements.csv"
    cells = repeats(path, missing={("E2", "50%")})
    # Make the median differ from the mean, including one extreme observation.
    path.write_text(path.read_text().replace("E0,33%,r4,24", "E0,33%,r4,100"))
    cells["E0", "33%"][-1] = 100
    req = dict(
        statistics(path),
        marks=kind,
        connect=center,
        projection=dict(points=True, bar=kind != "grouped_boxes"),
    )
    _, panel = assemble(req, dict(conditions=CONDITIONS))
    _, baseline = assemble(statistics(path), dict(conditions=CONDITIONS))
    assert figure.token(panel)["scientific_hash"] == figure.token(baseline)["scientific_hash"]
    assert list(source_data.rows(panel)) == list(source_data.rows(baseline))
    assert sum(f["n"] for f in manuscript_ledger.panel_facts(panel)) == 35
    assert clone_view(panel)["connect"] == center
    lines = projected(panel)[0]
    assert len(lines) == 2
    line = next(p for p in lines if len(p["x"]) == 4)
    assert line["x"] == pytest.approx([0.81, 1.81, 2.81, 3.81])
    assert line["y"] == [22 if center == "median" else mean(cells["E0", "33%"]), 32, 42, 52]
    assert next(p for p in lines if len(p["x"]) == 2)["y"] == [45, 55]
    if kind != "grouped_boxes":
        for layer in panel["spec"]["views"][0]["layers"]:
            if layer.get("connected"):
                assert {m["type"] for m in layer["marks"]} == {"bar", "errorbar"}
