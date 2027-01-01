"""Categorical projections must retain the external record and semantic x addresses."""

import pytest
from sciplot_core.current import figure, public_data, service, project
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_grammar.mark_geometry import coordinates, mark_data_geometry
from test_paper_ink import render, build


def request(root, data, **options):
    table = root / "measurements.csv"
    table.write_text(data)
    return dict(
        name="Fig1a", rule_id="categorical", source=str(table), panel_size="120x75", x=0, **options
    )


def marks(fig, kind):
    ir = figure.compile_plot(fig)
    return [
        (layer, mark, coordinates(ir, layer))
        for layer in ir["views"][0]["layers"]
        for mark in layer["marks"]
        if mark["type"] == kind and layer.get("visible", True)
    ]


def test_grouped_view_rejects_misplaced_axes_and_bracket_fields(tmp_path):
    req = request(
        tmp_path, "Sample,Cold (MPa),Hot (MPa)\nA,4,7\nB,3,8\n", y=[1, 2], y_label="Strength (MPa)"
    )
    for patch, terms in [
        (dict(y_limits=[0, 13]), ("Unsupported fields: y_limits", "limits", '"y"')),
        (dict(tick_direction="in"), ("Unsupported fields: tick_direction", "axis_layout")),
        (dict(decorations=[dict(kind="bracket")]), ("type", "bracket", "x1", "x2")),
        (dict(decorations=[dict(type="bracket", start="A", end="B")]), ("x1", "x2", "text")),
    ]:
        with pytest.raises((ValueError, KeyError)) as caught:
            build(dict(req, **patch))
        assert all(term in str(caught.value) for term in terms), str(caught.value)
    req.update(
        limits={"y": [0, 13]},
        axis_layout={"x": {"tick_direction": "in"}},
        decorations=[dict(type="bracket", x1=["A", "Cold"], x2=["A", "Hot"], y=10, text="*")],
    )
    assert figure.compile_plot(build(req))["views"][0]["decorations"]


@pytest.mark.parametrize("wide", [True, False])
def test_cluster_and_named_bracket(tmp_path, wide):
    req = request(
        tmp_path, "Sample,Cold (MPa),Hot (MPa)\nA,4,7\nB,3,8\n", y=[1, 2] if wide else None
    )
    if not wide:
        req.pop("y")
        req.update(series=[dict(label="Cold", y=1), dict(label="Hot", y=2)], marks="grouped_bars")
    req.update(
        y_label="Strength (MPa)",
        limits={"y": [0, 13]},
        decorations=[dict(type="bracket", x1=["A", "Cold"], x2="A:Hot", y=10, text="*")],
    )
    [fig], _, _ = service.assemble(project.new(), {}, [req])
    ir = figure.compile_plot(fig)
    view = ir["views"][0]
    assert view["axes"][0]["tick_labels"] == ["A", "B"]
    bars = marks(fig, "bar")
    assert [data["x"][0] for _, _, data in bars] == pytest.approx([0.81, 1.19])
    assert [bar["width_data"] for _, bar, _ in bars] == pytest.approx([0.136, 0.136])
    assert [view["decorations"][0][k] for k in ("x1", "x2")] == pytest.approx([0.81, 1.19])
    assert all(ds["columns"]["x"]["values"] == [1, 2] for ds in fig["datasets"].values())
    assert list(public_data.sheet(fig).rows())[-2:] == [["A", 4, 7], ["B", 3, 8]]
    svg = render(fig, tmp_path)
    assert {"Cold", "Hot"} <= {"".join(n.itertext()) for n in svg.findall(".//{*}text")}


@pytest.mark.parametrize("kind", ["grouped_bars", "grouped_boxes", "grouped_points"])
def test_records(tmp_path, kind):
    rows = "Sample,Condition,Stress (MPa)\nA,Air,3\nB,Air,5\nA,Water,4\nB,Water,7\n"
    opts = {}
    if kind == "grouped_boxes":
        rows += "A,Air,5\nB,Air,7\nA,Water,6\nB,Water,9\n"
        opts["boxes"] = {
            s: {c: box(v) for c, v in zip(("Air", "Water"), vals, strict=True)}
            for s, vals in zip(("A", "B"), [(4, 5), (6, 8)], strict=True)
        }
    req = request(tmp_path, rows, condition=1, y=2, marks=kind, **opts)
    fig = build(req)
    assert (
        len(
            marks(
                fig,
                {"grouped_bars": "bar", "grouped_boxes": "boxplot", "grouped_points": "point"}[
                    kind
                ],
            )
        )
        == 4
    )
    assert figure.compile_plot(fig)["views"][0]["axes"][0]["tick_labels"] == ["A", "B"]
    render(fig, tmp_path)


def box(v):
    return dict(mean=v, whisker_low=v - 1, q1=v - 0.5, median=v, q3=v + 0.5, whisker_high=v + 1)


def joint(root):
    a = root / "means.csv"
    b = root / "raw.csv"
    groups = [("A", "Air", 4), ("A", "Water", 5), ("B", "Water", 8), ("B", "Air", 6)]
    a.write_text(
        "Sample,Condition,Mean (MPa),SD (MPa),n\n"
        + "".join(f"{s},{c},{v},1,3\n" for s, c, v in groups)
    )
    b.write_text(
        "Sample,Condition,Specimen,Value (MPa)\n"
        + "".join(f"{s},{c},{s}{i},{v + i}\n" for s, c, v in groups for i in (-1, 0, 1))
    )
    return dict(
        name="Fig1a",
        panel_size="120x75",
        bindings=dict(
            a=dict(
                quantity="Strength",
                unit="MPa",
                order=["A", "B"],
                summary=dict(source=str(a), sample_id=0, condition=1, mean=2, sd=3, n=4),
                replicates=dict(source=str(b), sample_id=0, condition=1, specimen_id=2, value=3),
            )
        ),
        views=[
            dict(
                id="main",
                rule_id="categorical",
                marks="grouped_bars",
                bindings=["a"],
                projection=dict(points=True),
            )
        ],
    )


def test_joint_binding_addresses_and_conditions(tmp_path):
    req = joint(tmp_path)
    [fig], _, _ = service.assemble(
        project.new(), dict(paper=dict(palette=["#164880", "#BC5046"])), [req]
    )
    assert len(fig["statistics"]) == 4
    bars = marks(fig, "bar")
    assert [d["x"][0] for _, _, d in bars] == pytest.approx([0.81, 1.19, 2.19, 1.81])
    assert len({layer["id"] for layer, _, _ in bars}) == 4
    assert len({mark["style"]["fill_color"] for _, mark, _ in bars}) == 4
    assert [layer["condition_tint"] for layer, _, _ in bars] == pytest.approx(
        [0.72, 0.16, 0.16, 0.72]
    )
    assert [m["style"]["border_color"] for _, m, _ in bars] == ["#164880"] * 2 + ["#bc5046"] * 2
    render(fig, tmp_path)
    raw = tmp_path / "raw.csv"
    raw.write_text(raw.read_text().replace("A,Air,A0,4", "A,Water,A0,4"))
    with pytest.raises(ValueError, match="distinct|match"):
        build(req)


@pytest.mark.parametrize("horizontal", [True, False])
@pytest.mark.parametrize(
    "kind", ["span_bar", "dumbbell", "lollipop", "stack", "grouped_bars", "bar"]
)
def test_native_comparisons(tmp_path, horizontal, kind):
    opts = {"orientation": "horizontal_bars"} if horizontal else {}
    if kind == "dumbbell":
        opts.update(marks=kind, before=1, after=2, arrow=True, delta_labels="auto")
    elif kind == "span_bar":
        opts.update(marks=kind, low=1, high=2, endpoint_labels="auto")
    elif kind == "stack":
        opts.update(y=[1, 2], stack_bars=dict(enabled=True, ribbons=True))
    elif kind == "grouped_bars":
        opts.update(y=[1, 2], marks=kind)
    elif kind == "bar":
        opts.update(marks="bar", y=1, low=3, high=4)
    else:
        opts.update(marks=kind, y=2, base=1)
    req = request(
        tmp_path,
        "Sample,First (V),Final (V),Low (V),High (V)\nAlpha,3,8,2,5\nBeta,4,7,3,6\n",
        **opts,
    )
    fig = build(req)
    ir = figure.compile_plot(fig)
    assert ir["views"][0]["axes"][int(horizontal)]["tick_labels"] == ["Alpha", "Beta"]
    if kind in ("span_bar", "dumbbell"):
        assert list(public_data.sheet(fig).rows())[-2:] == [["Alpha", 3, 8], ["Beta", 4, 7]]
    if kind == "span_bar":
        _, mark, data = marks(fig, "bar")[0]
        first = mark_data_geometry(data, mark)[0]
        assert {pt[int(not horizontal)] for pt in first.points} == {3, 8}
    if kind == "bar":
        shafts = [
            n["settings"] for n in drawing_plan(ir) if n["type"] == "line" and n.get("mark_id")
        ]
        key = "xPos" if horizontal else "yPos"
        assert any(s.get(key) == [2] and s.get(key + "2") == [5] for s in shafts)
    svg = render(fig, tmp_path)
    texts = {"".join(n.itertext()) for n in svg.findall(".//{*}text")}
    if kind == "dumbbell":
        assert {"First", "Final", "+5", "+3"} <= texts
    if kind == "span_bar":
        assert {"3", "4", "7", "8"} <= texts


def test_reversed_only_for_paired_values(tmp_path):
    req = request(
        tmp_path, "Sample,Before (V),After (V)\nA,4,2\nB,3,5\n", marks="span_bar", low=1, high=2
    )
    with pytest.raises(ValueError, match="low|increasing"):
        build(req)
    req.pop("marks")
    req["rule_id"] = "paired_dumbbell"
    assert list(public_data.sheet(build(req)).rows())[-2:] == [["A", 4, 2], ["B", 3, 5]]


@pytest.mark.parametrize("mark", ["span_bar", "bar"])
def test_composite_energy_levels(tmp_path, mark):
    req = request(
        tmp_path,
        "Material,HOMO (eV),LUMO (eV),Ref (eV)\nA,-5.3,-3.5,-4.2\nB,-5.1,-3.6,-4.4\n",
        layers=[dict(type=mark, low=1, high=2, endpoint_labels="auto"), dict(type="scatter", y=3)],
    )
    req.update(rule_id="composite_plot", y_label="Energy (eV)")
    fig = build(req)
    assert list(public_data.sheet(fig).rows())[-2:] == [
        ["A", -5.3, -3.5, -4.2],
        ["B", -5.1, -3.6, -4.4],
    ]
    svg = render(fig, tmp_path)
    assert len(svg.findall('.//{*}g[@data-kind="endpoints"]')) > 0


def test_named_and_records(tmp_path):
    req = request(tmp_path, "Material,Temp,Voltage (V)\nX,Cold,3\nY,Cold,4\nY,Hot,6\nX,Hot,5\n")
    req.pop("x")
    req.update(marks="grouped_bars", records=dict(sample_id=0, condition=1, value=2))
    assert list(public_data.sheet(build(req)).rows())[-2:] == [["X", 3, 5], ["Y", 4, 6]]
    src = req["source"]
    (tmp_path / "measurements.csv").write_text("Material,Cold (V),Hot (V)\nX,3,5\nY,4,6\n")
    fig = build(
        dict(
            name="Fig1b",
            bindings={key: dict(source=src, x=0, y=i) for i, key in enumerate(["cold", "hot"], 1)},
            views=[dict(id="main", rule_id="categorical", bindings=["cold", "hot"])],
        )
    )
    assert list(public_data.sheet(fig).rows())[-2:] == [["X", 3, 5], ["Y", 4, 6]]


@pytest.mark.parametrize("kind", ["paired_dumbbell", "span_bar", "grouped_bars"])
def test_study_comparison(tmp_path, kind):
    from sciplot_core.study import Study, handle, manuscript_ledger
    from sciplot_core.current import workbook

    study = Study(tmp_path)
    study.init("Window")
    req = request(tmp_path / "prepared", "Sample,First (V),Final (V)\nAlpha,3,8\nBeta,4,7\n")
    opts = dict(y=[1, 2]) if kind == "grouped_bars" else dict(low=1, high=2)
    req.update(rule_id=kind, source="prepared/measurements.csv", **opts)
    proposal = handle(tmp_path, dict(op="propose", kind="create", figures=[req]))
    handle(tmp_path, dict(op="accept", proposal_id=proposal["proposal_id"]))
    fig = study.document()[0]["figures"][0]
    assert manuscript_ledger.panel_facts(fig)
    sheets = {"Fig1a": public_data.sheet(fig)}
    path = tmp_path / "Source Data.xlsx"
    workbook.write(path, sheets)
    assert workbook.verify(path, sheets)
    assert list(sheets["Fig1a"].rows())[-2:] == [["Alpha", 3, 8], ["Beta", 4, 7]]


def test_unchanged_pair_and_signed_change(tmp_path):
    req = request(
        tmp_path,
        "Category,Before (V),After (V)\nA,4,4\nB,3,1\n",
        marks="dumbbell",
        low=1,
        high=2,
        arrow=True,
        delta_labels="auto",
    )
    svg = render(build(req), tmp_path)
    assert {"+0", "-2"} <= {"".join(n.itertext()) for n in svg.findall(".//{*}text")}


def test_statistical_group_labels(tmp_path):
    fig = build(joint(tmp_path))
    assert list(public_data.sheet(fig).rows())[1] == [
        "A (Air)",
        "A (Water)",
        "B (Water)",
        "B (Air)",
    ]


def test_registered_records(tmp_path):
    req = request(
        tmp_path,
        "Sample,Condition,Stress (MPa)\nA,Air,3\nB,Air,5\nA,Water,4\nB,Water,7\n",
        marks="grouped_bars",
        y=2,
        table="data",
    )
    req.pop("x")
    config = dict(
        samples={"A": {}, "B": {}},
        palette="nature_npg",
        tables=dict(data=dict(layout="records", source=req.pop("source"))),
    )
    [fig], _, _ = service.assemble(project.new(), dict(paper=config), [req])
    assert list(public_data.sheet(fig).rows())[-2:] == [["A", 3, 4], ["B", 5, 7]]


def bracket_and_key(root, group, *, upper=None):
    req = request(
        root,
        "Sample,Dry (MPa),Damp (MPa),Wet (MPa)\nEast,5,7,8\nMid,5,8,9\nWest,4,6,9\n",
        series=[dict(label=label, y=i) for i, label in enumerate(("Dry", "Damp", "Wet"), 1)],
        marks="grouped_bars",
        y_label="Strength (MPa)",
        legend=True,
        legend_location="top-right",
        decorations=[
            dict(type="bracket", x1=[group, "Dry"], x2=[group, "Wet"], y=13, text="p < 0.01")
        ],
    )
    req["panel_size"] = "60x55"
    if upper is not None:
        req["limits"] = {"y": [0, upper]}
    return service.assemble(project.new(), {}, [req])[0][0]


@pytest.mark.parametrize(
    "group, upper, blocked",
    [("West", 15, True), ("Mid", 15, True), ("East", 15, False), ("West", 35, False)],
)
def test_grouped_key_has_to_clear_bracket_in_its_own_column(tmp_path, group, upper, blocked):
    from sciplot_core.current import publication

    fig = bracket_and_key(tmp_path, group, upper=upper)
    ir = figure.compile_plot(fig)
    with publication.worker() as worker:
        qa = worker.measure(ir)
    issues = [
        x for x in qa["hard"] if x["code"] == "response_clearance" and "bracket" in x["semantic_id"]
    ]
    assert bool(issues) is blocked
    assert (qa["status"] == "failed") is blocked
    assert ir["scales"][1]["domain"] == [0, upper]
    if group == "Mid":
        # No legend text touches the comparison. Only the swatch is in the way.
        from sciplot_core.plot_layout.publication import _rectangle_gap

        measured = qa["measurement"]["labels"]
        [text] = [t["bounds_mm"] for t in measured if t["text"] == "p < 0.01"]
        assert (
            min(_rectangle_gap(text, t["bounds_mm"]) for t in measured if t["role"] == "legend")
            > 1.5
        )
        assert min(_rectangle_gap(text, e["symbol_mm"]) for e in ir["guides"][0]["entries"]) < 1.5


def test_auto_headroom_keeps_key_and_comparison_readable(tmp_path):
    from sciplot_core.current import publication, clearance
    from sciplot_core.plot_layout.publication import _rectangle_gap

    fig = bracket_and_key(tmp_path, "West")
    ir = figure.compile_plot(fig)
    with publication.worker() as worker:
        qa = worker.measure(ir)
        assert qa["hard"]
        assert clearance.repair(fig, worker, ir, qa["hard"])
        revised = figure.compile_plot(fig)
        qa = worker.measure(revised)
    assert not qa["hard"]
    assert revised["scales"][1]["domain"][1] > ir["scales"][1]["domain"][1]
    assert revised["guides"][0]["location"] == "top-right"
    [text] = [t["bounds_mm"] for t in qa["measurement"]["labels"] if t["text"] == "p < 0.01"]
    for entry in revised["guides"][0]["entries"]:
        assert _rectangle_gap(text, entry["symbol_mm"]) >= 1.5


@pytest.mark.parametrize("kind", ["grouped_bars", "grouped_boxes", "grouped_points"])
@pytest.mark.parametrize("declared", [True, False])
def test_condition_lightness_and_sample_outlines(tmp_path, kind, declared):
    rows = "Sample,Condition,Stress (MPa)\nA,Air,3\nB,Air,5\nA,Water,4\nB,Water,7\n"
    options = {}
    if kind == "grouped_boxes":
        rows += "A,Air,5\nB,Air,7\nA,Water,6\nB,Water,9\n"
        options["boxes"] = {
            "A": {"Air": box(4), "Water": box(5)},
            "B": {"Air": box(6), "Water": box(8)},
        }
    req = request(tmp_path, rows, condition=1, y=2, marks=kind, **options)
    doc = project.new()
    config = dict(paper=dict(samples={"A": {}, "B": {}})) if declared else {}
    [fig], _, _ = service.assemble(doc, config, [req])
    form = {"grouped_bars": "bar", "grouped_boxes": "boxplot", "grouped_points": "point"}[kind]
    profiles = doc["paper"]["samples"]
    colors = {}
    for layer, mark, _ in marks(fig, form):
        sid = layer["sample_id"]
        style = mark["style"]
        assert (
            style.get("border_color", style.get("marker_color")) == profiles[sid]["color"].lower()
        )
        colors[sid, layer["condition_name"]] = style.get(
            "fill_color", style.get("marker_fill_color")
        )
    assert len(colors) == len(set(colors.values())) == 4
    for sid in profiles:
        assert int(colors[sid, "Air"][1:], 16) > int(colors[sid, "Water"][1:], 16)
    if kind != "grouped_boxes":
        assert list(public_data.sheet(fig).rows())[-2:] == [["A", 3, 4], ["B", 5, 7]]
    root = render(fig, tmp_path)
    assert {"Air", "Water"} <= {"".join(n.itertext()) for n in root.findall(".//{*}text")}


@pytest.mark.parametrize("by_condition", [False, True])
def test_statistics_share_sample_profile_or_choose_local_palette(tmp_path, by_condition):
    req = joint(tmp_path)
    if by_condition:
        req["views"][0]["color_by"] = "condition"
    doc = project.new()
    profiles = {"A": dict(color="#526f85"), "B": dict(color="#af642b")}
    [fig], _, _ = service.assemble(doc, dict(paper=dict(samples=profiles)), [req])
    colors = {}
    for form, channel in [("bar", "border_color"), ("point", "marker_color")]:
        for layer, mark, _ in marks(fig, form):
            sid = layer["sample_id"]
            color = mark["style"][channel]
            key = layer["condition_name"] if by_condition else sid
            assert colors.setdefault(key, color) == color
            if not by_condition:
                assert color == profiles[sid]["color"]
    assert len(set(colors.values())) == 2
    if by_condition:
        assert set(colors.values()).isdisjoint(p["color"] for p in profiles.values())


def test_replacing_grouped_records_keeps_material_binding(tmp_path):
    from sciplot_core.current import view_graph

    rows = "Sample,Condition,Stress (MPa)\nA,Air,3\nB,Air,5\nA,Water,4\nB,Water,7\n"
    req = request(tmp_path, rows, condition=1, y=2, marks="grouped_bars")
    doc = project.new()
    [fig], _, _ = service.assemble(doc, dict(paper=dict(samples={"A": {}, "B": {}})), [req])
    replacement = tmp_path / "new.csv"
    replacement.write_text(rows.replace("B,Water,7", "B,Water,9"))
    view_graph.rebind(
        fig,
        doc,
        dict(bindings={"records": dict(source=str(replacement), x=0, y=2, condition=1)}),
        {},
    )
    figure.fit(fig)
    assert list(public_data.sheet(fig).rows())[-2:] == [["A", 3, 4], ["B", 5, 9]]
    assert len(marks(fig, "bar")) == 4


def condition_example(root, names):
    source = root / "paired.csv"
    source.write_text("Strain (%),Tensile stress (MPa)\n0,0\n1,5\n2,7\n")
    return dict(
        name="Lines",
        rule_id="tensile_curve",
        series=[
            dict(source=str(source), x=0, y=1, sample_id="A", condition=c, specimen_id="8")
            for c in names
        ],
    )


def test_grouped_ranges_inherit_marker_ink_on_reopen_and_recolor(tmp_path):
    from sciplot_core.current import themes

    req = request(
        tmp_path,
        "Sample,Condition,Strength (MPa),Low (MPa),High (MPa)\n"
        "A,Dry,3,2,4\nA,Wet,4,2,4.1\nB,Dry,5,4,7\nB,Wet,3,2,6\n",
        condition=1,
        y=2,
        low=3,
        high=4,
        marks="grouped_points",
    )
    doc = project.new()
    service.assemble(doc, dict(paper=dict(samples={"A": {}, "B": {}})), [req])
    for switch in (False, True):
        if switch:
            themes.switch_palette(doc, "nature_npg", [])
        replay, _ = project.unpack(project.pack(doc)[0])
        [fig] = replay["figures"]
        intervals = marks(fig, "errorbar")
        assert len(intervals) == 4
        for layer, error, _ in intervals:
            point = next(m for m in layer["marks"] if m["type"] == "point")
            base = fig["sample_contract"][layer["sample_id"]]["color"]
            assert error["style"]["line_color"] == point["style"]["marker_color"] == base


def test_same_specimen_in_two_conditions_is_order_independent(tmp_path):
    from sciplot_core.current import observations

    colors = {}
    for conditions in (["2 h", "10 h"], ["10 h", "2 h"]):
        req = condition_example(tmp_path, conditions)
        doc = project.new()
        [fig], _, _ = service.assemble(doc, {}, [req])
        assert set(fig["sample_contract"]) == {"A"}
        assert list(public_data.sheet(fig).rows())[0][::2] == [f"A {c} #8" for c in conditions]
        trace = list(observations.trace_graph_rows(fig))[1:]
        assert [row[2:4] for row in trace] == [["8", c] for c in conditions for _ in range(3)]
        for (layer, mark, _), src in zip(marks(fig, "line"), fig["sources"], strict=True):
            c = observations.sample_fields(src)["Condition"]
            assert src["specimen_id"] == "8" and c in layer["label"] and "8" in layer["label"]
            assert mark["style"]["line_style"] == "solid"
            color = mark["style"]["line_color"]
            assert colors.setdefault(c, color) == color
    assert colors["2 h"] != colors["10 h"]


def test_paper_condition_order_across_marks_subsets_and_recolor(tmp_path):
    from sciplot_core.current import themes
    from sciplot_core.rendering_contract.projection import tint
    from sciplot_core.study import consistency, preflight

    order = ["Wet", "Dry"]
    path = tmp_path / "measurements.csv"
    path.write_text(
        "Sample,Condition,Specimen,Value (MPa)\n"
        "A,Dry,1,4\nA,Dry,2,6\nA,Dry,3,8\nA,Wet,1,3\nA,Wet,2,4\nA,Wet,3,5\n"
    )
    line = condition_example(tmp_path, order)
    dots = dict(condition_example(tmp_path, order[::-1]), name="Dots", marks="point")
    for item in dots["series"]:
        item.pop("specimen_id")
    stats = dict(quantity="Strength", replicates=dict(source=str(path)))
    doc = project.new()
    service.assemble(
        doc,
        dict(paper=dict(conditions=order)),
        [
            line,
            dots,
            dict(stats, name="Bars", marks="grouped_bars"),
            dict(stats, name="Boxes", marks="grouped_boxes"),
        ],
    )
    doc, _ = project.unpack(project.pack(doc)[0])
    service.assemble(doc, {}, [dict(condition_example(tmp_path, ["Wet"]), name="Subset")])
    for switch in (False, True):
        if switch:
            themes.switch_palette(doc, "nature_npg", [])
        replay, _ = project.unpack(project.pack(doc)[0])
        assert replay["paper"]["conditions"] == order
        base = replay["paper"]["samples"]["A"]["color"]
        assert not preflight.conflicts(replay, replay["paper"]["samples"])
        assert len({ink for _, _, ink, *_ in consistency.observations(replay)}) == 1
        for fig, kind, channel in zip(
            replay["figures"],
            ["line", "point", "bar", "boxplot", "line"],
            ["line_color", "marker_fill_color", "fill_color", "fill_color", "line_color"],
            strict=True,
        ):
            sources = {s["dataset_id"]: s for s in fig["sources"]}
            colors = {
                sources[layer["dataset_id"]]["condition"]: mark["style"][channel]
                for layer, mark, _ in marks(fig, kind)
            }
            pale, dark = (0.42, 0.0) if kind == "line" else (0.72, 0.16)
            expected = {"Wet": tint(base, pale), "Dry": tint(base, dark)}
            assert colors == ({"Wet": expected["Wet"]} if fig["name"] == "Subset" else expected)
            if kind in ("line", "point") and fig["name"] != "Subset":
                ir = figure.compile_plot(fig)
                assert {e["marks"][0]["style"][channel] for e in ir["guides"][0]["entries"]} == set(
                    expected.values()
                )


@pytest.mark.parametrize("bad", ["Wet", [], ["Wet", "Wet"], [" "], [1], ["Dry", "Other"]])
def test_condition_order_rejects_invalid_or_undeclared_names(tmp_path, bad):
    with pytest.raises(ValueError, match="paper.conditions"):
        service.assemble(
            project.new(), dict(paper=dict(conditions=bad)), [condition_example(tmp_path, ["Wet"])]
        )
