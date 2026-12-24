"""Public, data-driven multi-view composition and joint evidence regressions."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from sciplot_core.current import figure, project, publication, service
from sciplot_core.study import source_data


def synthetic(root):
    root = Path(root)
    root.mkdir(exist_ok=True)
    files = {
        "curve": "Time (s),Signal (V),Other (V)\n0,62,68\n1,71,77\n2,67,73\n3,60,65\n5,56,61\n8,53,58\n10,51,56\n",
        "sensor": "Time (s),Signal (V)\n0,1\n1,4\n2,3\n3,6\n4,5\n",
        "wide": "Sample,Mean (MPa),SD (MPa),n\nA,4,1,3\nB,7,2,3\n",
        "raw": "Sample,ID,Value (MPa)\nA,A1,3\nA,A2,4\nA,A3,5\nB,B1,5\nB,B2,7\nB,B3,9\n",
    }
    for key, data in files.items():
        (root / (key + ".csv")).write_text(data)

    def src(key):
        return str(root / (key + ".csv"))

    bindings = dict(
        a=dict(source=src("curve"), x=0, y=1, sample_id="A", specimen_id="A1"),
        b=dict(source=src("curve"), x=0, y=2, y_quantity="Signal", sample_id="B", specimen_id="B1"),
        sensor=dict(source=src("sensor"), x=0, y=1, sample_id="A", specimen_id="A2"),
        stats=dict(
            quantity="Strength",
            unit="MPa",
            order=["A", "B"],
            summary=dict(source=src("wide"), sample_id=0, mean=1, sd=2, n=3),
            replicates=dict(source=src("raw"), sample_id=0, specimen_id=1, value=2),
        ),
    )
    samples = dict(
        A=dict(legend_label="Control", category_label="Alpha", color="#345CA4"),
        B=dict(legend_label="Treated", category_label="Beta", color="#BD3841"),
    )
    main = dict(
        id="main",
        rule_id="ordinary_xy",
        bindings=["a", "b"],
        marks="line",
        limits=dict(x=[-0.5, 10.5], y=[0, 100]),
        ticks=dict(x=[0, 2, 4, 6, 8, 10], y=[0, 20, 40, 60, 80, 100]),
    )
    left = dict(
        parent_view="main",
        anchor="bottom-left",
        size_mm=[48, 26],
        margins_mm=[8, 2, 3, 6],
        padding_mm=2.5,
    )
    clean = dict(x=dict(label_visible=False), y=dict(label_visible=False))
    sensor = dict(
        id="probe",
        rule_id="ordinary_xy",
        bindings=["sensor"],
        placement=left,
        axis_layout=clean,
        limits=dict(x=[-0.5, 4.5], y=[0, 7]),
        ticks=dict(x=[0, 2, 4], y=[0, 3, 6]),
    )
    stats = dict(
        id="bar",
        rule_id="categorical",
        bindings=["stats"],
        projection=dict(error_color="#222222"),
        limits=dict(y=[0, 10]),
        ticks=dict(y=[0, 5, 10]),
        placement=dict(left, anchor="bottom-right", margins_mm=[13, 2, 2, 2]),
        axis_layout=dict(
            x=dict(ticks_visible=False, tick_labels_visible=False, label_visible=False)
        ),
        container=dict(
            background="transparent",
            frame_sides=dict(top=False, right=False, bottom=True, left=True),
        ),
    )
    zoom = dict(
        id="zoom",
        zoom=dict(view="main", x=[0, 3], y=[55, 80]),
        placement=left,
        axis_layout=clean,
        ticks=dict(x=[0, 1, 2, 3], y=[55, 65, 75]),
    )
    second = dict(main, id="lower")

    def case(*views, size="150x85", **options):
        keys = {k for v in views for k in v.get("bindings", [])}
        return deepcopy(
            dict(
                name="Fig1a",
                panel_size=size,
                samples=samples,
                bindings={k: v for k, v in bindings.items() if k in keys},
                views=list(views),
                shared_legend=dict(anchor_view="main", location="top-right", order=["A", "B"]),
                **options,
            )
        )

    return {
        "double": case(main, sensor, stats),
        "zoom": case(main, zoom, stats),
        "stack": case(
            main,
            second,
            dict(stats, placement=dict(stats["placement"], parent_view="lower")),
            size="125x170",
            stack=dict(share="x", weights=[1, 1]),
        ),
        "break": case(
            dict(main, axis_break=dict(axis="x", range=[3.5, 4.5])),
            dict(second, placement=dict(row=0, column=1)),
            size="180x75",
            share_scales=[dict(axis="y", views=["main", "lower"])],
        ),
        "column": case(main, size="89x55"),
        "wide": case(main, size="150x55"),
        "hidden": case(main, stats),
        "shown": case(main, dict(stats, projection=dict(points=True, error_color="#222222"))),
    }


def make(req):
    doc = project.new()
    [fig], _, _ = service.assemble(doc, {}, [req])
    return doc, fig


def render(fig, renderer):
    with TemporaryDirectory() as tmp:
        report = publication.render(fig, Path(tmp), False, renderer, svg=True, watch={})
        return (
            report,
            (Path(tmp) / "figure.svg").read_bytes(),
            (Path(tmp) / "figure.pdf").read_bytes(),
        )


@pytest.mark.parametrize(
    "name", ["double", "zoom", "stack", "break", "column", "wide", "hidden", "shown"]
)
def test_matrix(name, tmp_path, monkeypatch):
    from sciplot_core.plot_backends import managed

    monkeypatch.setattr(managed, "_CACHE", managed._RenderCache())
    req = synthetic(tmp_path)[name]
    doc, fig = make(req)
    ir = figure.compile_plot(fig)
    assert len(ir["views"]) == len(req["views"]) + (name == "break")
    assert len({v["id"] for v in ir["views"]}) == len(ir["views"])
    assert len({layer["id"] for v in ir["views"] for layer in v["layers"]}) == sum(
        len(v["layers"]) for v in ir["views"]
    )
    before = list(source_data.rows(fig))
    from sciplot_core.current import submission, observations
    from openpyxl import load_workbook

    out = tmp_path / "Source Data.xlsx"
    source_data.write(out, source_data.sheets({fig["name"]: fig}, {fig["name"]: "Fig 1a"}))
    book = load_workbook(out)
    assert list(book.active.values) == list(map(tuple, before))
    book.close()

    assert before == list(submission.block(fig)) == list(observations.graph_rows(fig))
    multi = "stats" in req["bindings"]
    assert len(before) == 9 + multi
    assert before[int(multi)][:4] == ["Control", None, "Treated", None]
    assert before[int(multi) + 1][:4] == ["Time (s)", "Signal (V)"] * 2
    assert before[int(multi) + 2][:4] == [0, 62, 0, 68]
    if multi:
        assert before[0][0] == "Main: Signal (V) vs Time (s)"
        assert before[0][-2] == "Inset: Strength (MPa)"
        assert before[2][-2:] == ["Control", "Treated"]
        assert [r[-2:] for r in before[3:6]] == [[3, 5], [4, 7], [5, 9]]
        assert all(r[-3] is None for r in before)
        assert all(r[-2:] == [None, None] for r in before[6:])
    if name == "double":
        assert before[0][5] == "Inset: Signal (V) vs Time (s)"
        assert before[7][5:7] == [4, 5]
    assert (
        sum(isinstance(v, (int, float)) for r in before for v in r)
        == 28 + 10 * ("sensor" in req["bindings"]) + 6 * multi
    )
    assert (
        len(list(observations.trace_graph_rows(fig)))
        == 1 + 14 + 5 * ("sensor" in req["bindings"]) + 6 * multi
    )
    with publication.worker() as worker:
        report, svg, pdf = render(fig, worker)
    assert report["publication_qa"] == report["scientific_audit"] == "passed"
    measurement = report["measurement"]
    assert measurement["ir_hash"] == ir["ir_hash"]
    assert measurement["labels"] and all(t["width_mm"] > 0 for t in measurement["labels"])
    assert all(pair["deficit_mm"] == 0 for pair in measurement["pairs"])
    if len(ir["views"]) > 1:
        assert measurement["minimum_mm"] >= 1.5
        assert b"view-main--" in svg
    target = tmp_path / "Paper.sciplot"
    project.save(target, doc)
    for path in tmp_path.glob("*.csv"):
        path.rename(path.with_suffix(".offline"))
    saved, _ = project.read(target)
    (reopened,) = saved["figures"]
    assert figure.compile_plot(reopened) == ir
    assert figure.token(reopened) == figure.token(fig)
    assert list(source_data.rows(reopened)) == before
    with publication.worker() as worker:
        monkeypatch.setattr(managed, "_CACHE", managed._RenderCache())
        assert render(reopened, worker) == (report, svg, pdf)
        assert not worker.cache_hits


def test_projection(tmp_path):
    cases = synthetic(tmp_path)
    _, a = make(cases["hidden"])
    _, b = make(cases["shown"])
    assert figure.token(a)["scientific_hash"] == figure.token(b)["scientific_hash"]
    assert figure.token(a)["presentation_hash"] != figure.token(b)["presentation_hash"]
    assert list(source_data.rows(a)) == list(source_data.rows(b))
    from sciplot_core.current.observations import trace_graph_rows

    assert "A1" not in str(list(source_data.rows(a)))
    assert [r[2] for r in list(trace_graph_rows(a))[-6:]] == ["A1", "A2", "A3", "B1", "B2", "B3"]


def test_rebind(tmp_path):
    doc, fig = make(synthetic(tmp_path)["zoom"])
    path = tmp_path / "curve.csv"
    path.write_text(path.read_text().replace("0,62", "0,63"))
    service.replace_measurements(fig, doc, dict(bindings={"a": dict(source=str(path))}), {})
    figure.fit(fig)
    ir = figure.compile_plot(fig)
    assert [
        ir["datasets"][layer["dataset_id"]]["columns"]["y"]["values"][0]
        for v in ir["views"]
        for layer in v["layers"]
        if layer["binding_id"] == "a"
    ] == [63, 63]


@pytest.mark.parametrize(
    "change,reason",
    [
        ("order", "order"),
        ("unit", "units"),
        ("missing", "matching summary"),
        ("duplicate", "distinct specimen"),
        ("count", "distinct specimen"),
        ("rounded", "precision"),
        ("color", "distinguishable"),
        ("legend", "order"),
    ],
)
def test_rejected(tmp_path, change, reason):
    req = synthetic(tmp_path)["hidden"]
    wide = tmp_path / "wide.csv"
    raw = tmp_path / "raw.csv"
    if change == "order":
        req["bindings"]["stats"]["order"].reverse()
    if change == "unit":
        raw.write_text(raw.read_text().replace("MPa", "GPa"))
    if change == "missing":
        wide.write_text(wide.read_text().replace("B,7,2,3\n", ""))
    if change == "duplicate":
        raw.write_text(raw.read_text().replace("A2", "A1"))
    if change == "count":
        wide.write_text(wide.read_text().replace("A,4,1,3", "A,4,1,4"))
    if change == "rounded":
        wide.write_text(wide.read_text().replace("B,7,2,3", "B,7,2.000001,3"))
    if change == "color":
        req["samples"]["A"]["color"] = req["samples"]["B"]["color"]
    if change == "legend":
        req["shared_legend"]["order"].reverse()
    with pytest.raises(ValueError, match=reason):
        make(req)


@pytest.mark.usefixtures("study_home")
def test_study_graph(tmp_path):
    from sciplot_core.study import Study, handle

    handle(tmp_path, dict(op="init"))
    req = synthetic(tmp_path / "prepared")["zoom"]
    for key in ("a", "b"):
        req["bindings"][key]["source"] = "prepared/curve.csv"
    stats = req["bindings"]["stats"]
    stats["summary"]["source"] = "prepared/wide.csv"
    stats["replicates"]["source"] = "prepared/raw.csv"
    req["views"][0]["layers"] = [dict(binding_id=k) for k in req["views"][0].pop("bindings")]
    created = handle(tmp_path, dict(op="propose", kind="create", figures=[req]))
    handle(tmp_path, dict(op="accept", proposal_id=created["proposal_id"]))
    study = Study(tmp_path)
    before = study.document()[0]["figures"][0]
    handle(
        tmp_path,
        dict(
            op="context",
            selected_panel="Fig1a",
            add_pin=dict(x=0.2, y=0.75, text="Recheck", target="view-zoom--series-A"),
        ),
    )
    path = tmp_path / "prepared/curve.csv"
    path.write_text(path.read_text().replace("0,62", "0,63"))
    result = handle(tmp_path, dict(op="rebuild"))
    assert result["status"] == "pending"
    handle(tmp_path, dict(op="accept", proposal_id=result["proposal_id"]))
    after = study.document()[0]["figures"][0]
    assert after["revision"] == before["revision"] + 1
    assert after["datasets"]["a"]["columns"]["y"]["values"][0] == 63
    assert (
        handle(tmp_path, dict(op="context"))["context"]["panel_pins"]["Fig1a"][0]["target"]
        == "view-zoom--series-A"
    )
    assert list(source_data.rows(after))[3] == [0, 63, 0, 68, None, 3, 5]


def test_isolated_projections(tmp_path):
    req = synthetic(tmp_path)["hidden"]
    stats = req["bindings"]["stats"]
    stats["boxes"] = {
        sid: dict(
            whisker_low=mu - s,
            q1=mu - s / 2,
            median=mu,
            q3=mu + s / 2,
            whisker_high=mu + s,
            mean=mu,
        )
        for sid, mu, s in [("A", 4, 1), ("B", 7, 2)]
    }
    hashes = set()
    with publication.worker() as worker:
        for kind, expected in [
            ("bar", "bar"),
            ("errorbar", "errorbar"),
            ("points", "point"),
            ("box", "boxplot"),
        ]:
            view = req["views"][-1]
            view["projection"] = {k: k == kind for k in ("bar", "errorbar", "box", "points")}
            _, fig = make(req)
            child = next(v for v in figure.compile_plot(fig)["views"] if v["id"] == "view:bar")
            assert {
                m["type"]
                for layer in child["layers"]
                if layer.get("visible", True)
                for m in layer["marks"]
            } == {expected}
            hashes.add(figure.token(fig)["scientific_hash"])
            assert render(fig, worker)[0]["publication_qa"] == "passed"
    assert len(hashes) == 1


def test_named_membership_and_zoom_window(tmp_path):
    req = synthetic(tmp_path)["zoom"]
    _, fig = make(req)
    broken = deepcopy(fig)
    broken["sources"].reverse()
    assert figure.compile_plot(broken)["views"] == figure.compile_plot(fig)["views"]
    broken["spec"]["views"][-1]["layers"][0]["binding_id"] = "other"
    with pytest.raises(ValueError, match="binding"):
        figure.compile_plot(broken)
    req["views"][1]["zoom"]["x"] = [-1, 5]
    with pytest.raises(ValueError, match="Zoom limits"):
        make(req)


def test_broken_parent_and_shared_scale(tmp_path):
    req = synthetic(tmp_path)["break"]
    req["panel_size"] = "230x85"
    child = synthetic(tmp_path)["zoom"]["views"][1]
    child["placement"].update(size_mm=[35, 23], anchor="bottom-right")
    req["views"].append(child)
    _, fig = make(req)
    ir = figure.compile_plot(fig)
    panel = next(p for p in ir["layout"]["panels"] if p["view_id"] == "view:zoom")
    assert panel["parent_view"] == "view:main:segment:1"
    assert (
        len(
            {
                layer["y_scale"]
                for v in ir["views"]
                if v["id"] != "view:zoom"
                for layer in v["layers"]
            }
        )
        == 1
    )
    with publication.worker() as worker:
        assert render(fig, worker)[0]["publication_qa"] == "passed"
    child["placement"]["size_mm"] = [61, 23]
    with pytest.raises(ValueError, match="crosses a break"):
        make(req)


def test_explicit_binding_and_bar_key(tmp_path):
    req = synthetic(tmp_path)["hidden"]
    req["bindings"] = {"stats": req["bindings"]["stats"]}
    stats = req["views"].pop()
    stats.pop("placement")
    stats.update(id="main", limits=dict(y=[0, 20]))
    req["views"] = [stats]
    _, fig = make(req)
    with publication.worker() as worker:
        assert render(fig, worker)[0]["publication_qa"] == "passed"


def test_joint_replacement_rechecks_boxes(tmp_path):
    req = synthetic(tmp_path)["hidden"]
    req["views"][-1]["projection"] = dict(bar=False, errorbar=False, box=True)
    stats = req["bindings"]["stats"]
    stats["boxes"] = {
        sid: dict(
            whisker_low=mu - s,
            q1=mu - s / 2,
            median=mu,
            q3=mu + s / 2,
            whisker_high=mu + s,
            mean=mu,
        )
        for sid, mu, s in [("A", 4, 1), ("B", 7, 2)]
    }
    doc, fig = make(req)
    original = figure.token(fig)
    raw = tmp_path / "raw.csv"
    wide = tmp_path / "wide.csv"
    raw.write_text(
        raw.read_text().replace("A1,3", "A1,4").replace("A2,4", "A2,5").replace("A3,5", "A3,6")
    )
    wide.write_text(wide.read_text().replace("A,4,1", "A,5,1"))
    patch = dict(summary=dict(source=str(wide)), replicates=dict(source=str(raw)))

    def replace_sources(**options):
        service.replace_measurements(fig, doc, dict(bindings=dict(stats=options)), {})

    with pytest.raises(ValueError, match="together"):
        replace_sources(summary=patch["summary"])
    with pytest.raises(ValueError, match="updated external boxes"):
        replace_sources(**patch)
    with pytest.raises(ValueError, match="External box"):
        replace_sources(**patch, boxes=stats["boxes"])
    assert figure.token(fig) == original
    boxes = deepcopy(stats["boxes"])
    boxes["A"] = {k: v + 1 for k, v in boxes["A"].items()}
    replace_sources(**patch, boxes=boxes)
    figure.fit(fig)
    child = next(v for v in figure.compile_plot(fig)["views"] if v["id"] == "view:bar")
    assert [
        m["summary"]["mean"]
        for layer in child["layers"]
        for m in layer["marks"]
        if m["type"] == "boxplot"
    ] == [5, 7]
    assert figure.token(fig)["scientific_hash"] != original["scientific_hash"]
