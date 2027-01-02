"""Resolved mark ink and sparse preference ownership through the Study entry points."""

from xml.etree import ElementTree

import pymupdf
import pytest

from sciplot_core.current import figure, project, publication, service
from sciplot_core.study import Study, handle, preferences, source_data
from test_view_graph import render

pytestmark = pytest.mark.usefixtures("study_home")


@pytest.fixture
def study(tmp_path):
    handle(tmp_path, dict(op="init"))
    (tmp_path / "prepared/curves.csv").write_text(
        "Time (s),Signal (V),Other (V)\n0,2,4\n1,3,5\n2,4,6\n"
    )
    return tmp_path


def curves(*, styled):
    bindings = {
        sample: dict(table="signals", x=0, y=i, sample_id=sample, y_quantity="Signal")
        for i, sample in enumerate(("A", "B"), 1)
    }
    marks = [dict(type="line"), dict(type="point")]
    if styled:
        marks[0]["style"] = dict(line_width_pt=1.25)
        marks[1]["style"] = dict(marker_diameter_pt=4.5, marker_line_width_pt=0.5)
    layers = [
        dict(binding_id="A", id="trace", marks=marks),
        dict(binding_id="B", marks="point_line"),
    ]
    return dict(
        name="Curves",
        bindings=bindings,
        views=[dict(id="main", rule_id="ordinary_xy", layers=layers, legend=True)],
    )


def create(root, *, styled):
    samples = dict(
        A=dict(color="#335599", marker="circle"), B=dict(color="#bb4411", marker="square")
    )
    paper = dict(tables=dict(signals=dict(source="prepared/curves.csv")), samples=samples)
    return handle(
        root,
        dict(
            op="study_propose", kind="create", figures=[curves(styled=styled)], paper_config=paper
        ),
    )


def read(root, draft):
    path = Study(root).proposals / draft["proposal_id"] / "candidate.sciplot"
    return project.read(path)[0]


def accept(root, draft):
    handle(root, dict(op="accept", proposal_id=draft["proposal_id"]))
    return Study(root).document()[0]


def ink(fig):
    layers = figure.compile_plot(fig)["views"][0]["layers"]
    return {layer["sample_id"]: {m["type"]: m["style"] for m in layer["marks"]} for layer in layers}


def facts(fig):
    return (
        figure.token(fig)["scientific_hash"],
        list(source_data.rows(fig)),
        fig["bindings"],
        fig["sources"],
        fig["datasets"],
    )


def test_explicit_layer_already_wins_at_creation(study):
    doc = project.new()
    preferences.proposal(
        doc, dict(level="paper", set=dict(line_width_pt=1.6, marker_diameter_pt=5.2))
    )
    req = curves(styled=True)
    for raw in req["bindings"].values():
        raw.pop("table")
        raw["source"] = str(study / "prepared/curves.csv")
    [fig], _, _ = service.assemble(doc, {}, [req], author=preferences.creation(doc, {}))
    marks = ink(fig)
    assert [marks[k]["line"]["line_width_pt"] for k in "AB"] == [1.25, 1.6]
    for sample, diameter in [("A", 4.5), ("B", 5.2)]:
        p = marks[sample]["point"]
        assert 2 * p["marker_size_pt"] + p["marker_line_width_pt"] == pytest.approx(diameter)


def test_create_adjust_same_ink_and_legend(study):
    initial = create(study, styled=False)
    plain = read(study, initial)["figures"][0]
    target = "layer:main:trace"
    patch = {
        target + ".line_width_pt": 1.25,
        target + ".marker_diameter_pt": 4.5,
        target + ".marker_line_width_pt": 0.5,
    }
    changed = handle(
        study,
        dict(
            op="study_propose",
            kind="adjust",
            panel="Curves",
            proposal_id=initial["proposal_id"],
            patch=patch,
        ),
    )
    revised = read(study, changed)["figures"][0]
    direct = read(study, create(study, styled=True))["figures"][0]
    assert facts(plain) == facts(direct) == facts(revised)
    assert direct["declaration"]["preference_origin"] == revised["declaration"]["preference_origin"]
    assert ink(direct) == ink(revised)
    thinner = handle(
        study,
        dict(
            op="study_propose",
            kind="adjust",
            panel="Curves",
            proposal_id=changed["proposal_id"],
            patch={target + ".marker_line_width_pt": 0.25},
        ),
    )
    point = ink(read(study, thinner)["figures"][0])["A"]["point"]
    assert 2 * point["marker_size_pt"] + point["marker_line_width_pt"] == 4.5
    with publication.worker() as engine:
        report, svg, pdf = render(direct, engine)
        assert report["publication_qa"] == report["scientific_audit"] == "passed"
        assert render(revised, engine)[1:] == (svg, pdf)
    (legend,) = [
        g
        for g in ElementTree.fromstring(svg).iter()
        if g.get("data-target", "").startswith("guide:")
    ]
    assert [i.text for i in legend.findall(".//{*}text")] == ["A", "B"]
    assert any(
        i.get("stroke-width") == "1.25" and i.get("stroke") == "#335599" for i in legend.iter()
    )
    assert any(
        i.get("stroke-width") == "0.5" and i.get("stroke") == "#335599" for i in legend.iter()
    )


def test_local_ink_survives_preferences_recolor_refresh_and_clone(study):
    doc = accept(study, create(study, styled=True))
    base = doc["figures"][0]
    new = accept(
        study,
        handle(
            study,
            dict(
                op="study_propose", kind="revise", profiles=[dict(sample_id="A", color="#454545")]
            ),
        ),
    )["figures"][0]
    assert facts(base) == facts(new) and ink(new)["A"]["line"]["line_color"] == "#454545"
    # A scoped highlight is distinct from the shared sample profile.
    patch = {"layer:main:trace": dict(line_color="#515151", marker_color="#515151")}
    new = accept(
        study, handle(study, dict(op="study_propose", kind="adjust", panel="Curves", patch=patch))
    )["figures"][0]
    assert facts(base) == facts(new) and ink(new)["A"]["line"]["line_color"] == "#515151"
    table = study / "prepared/curves.csv"
    table.write_text(table.read_text().replace("1,3,5", "1,3.5,5"))
    fresh = accept(
        study,
        handle(study, dict(op="study_propose", kind="revise", refresh=[dict(table="signals")])),
    )["figures"][0]
    assert facts(fresh)[0] != facts(base)[0]
    assert fresh["datasets"]["A"]["columns"]["y"]["values"] == [2, 3.5, 4]
    assert ink(fresh) == ink(new)
    clone = dict(
        name="Copy", clone_from=dict(panel="Curves"), bindings=curves(styled=False)["bindings"]
    )
    cloned = accept(study, handle(study, dict(op="study_propose", kind="create", figures=[clone])))
    original, copy = cloned["figures"]
    assert original == fresh
    assert ink(copy) == ink(fresh) and list(source_data.rows(copy)) == list(source_data.rows(fresh))
    # The source has a custom layer ID, while the recipe binds to the slot again.
    assert "layer:main:trace" in original["declaration"]["preference_origin"]
    assert copy["declaration"]["preference_origin"]["layer:main:A"]["line_width_pt"] == "panel"
    pref = dict(
        level="paper",
        set={"line_width_pt": 1.6, "marker_diameter_pt": 5.2},
        apply_to=["Curves", "Copy"],
    )
    draft = handle(study, dict(op="study_propose", kind="preference", preference=pref))
    updated = read(study, draft)
    assert Study(study).document()[0] == cloned
    for previous, fig in zip(cloned["figures"], updated["figures"], strict=True):
        assert facts(previous) == facts(fig)
        path = Study(study).proposals / draft["proposal_id"] / "figures" / fig["name"]
        (legend,) = [
            g
            for g in ElementTree.parse(path.with_suffix(".svg")).iter()
            if g.get("data-target", "").startswith("guide:")
        ]
        with pymupdf.open(path.with_suffix(".pdf")) as pdf:
            outlines = pdf[0].get_drawings()
        for sample, width, diameter in [("A", 1.25, 4.5), ("B", 1.6, 5.2)]:
            marks = ink(fig)[sample]
            assert marks["line"]["line_width_pt"] == width
            color = marks["line"]["line_color"]
            assert any(
                i.get("stroke") == color and float(i.get("stroke-width", 0)) == width
                for i in legend.iter()
            )
            assert any(
                item.get("fill")
                and "#%02x%02x%02x" % tuple(round(ch * 255) for ch in item["fill"]) == color
                and item["rect"].width > 8
                and abs(item["rect"].height - width) < 0.001
                for item in outlines
            )
            point = marks["point"]
            assert 2 * point["marker_size_pt"] + point["marker_line_width_pt"] == pytest.approx(
                diameter
            )


def test_conflicting_pen_spellings_and_unsupported_marks(study):
    req = dict(
        name="XY", source="prepared/curves.csv", x=0, y=1, rule_id="ordinary_xy", marks="point_line"
    )
    for patch, path in [
        (dict(line_width_pt=False), "line_width_pt"),
        (dict(line_width_pt=-1), "line_width_pt"),
        (dict(marker_line_width_pt=-0.1), "marker_line_width_pt"),
        (dict(marker_diameter_pt=0.2), "marker_diameter_pt"),
        (dict(axes={"x": {"major_tick_width_pt": 1}}), "axes.x.major_tick_width_pt"),
        (dict(marks="line", marker_diameter_pt=5), "marker_diameter_pt"),
        (
            dict(marks=[dict(type="point", style=dict(line_width_pt=1.2))]),
            "marks[0].style.line_width_pt",
        ),
    ]:
        result = handle(
            study, dict(op="study_preflight", kind="create", figures=[dict(req, **patch)])
        )
        assert result["status"] == "blocked" and result["issues"][0]["path"] == "figures[0]." + path
    draft = create(study, styled=False)
    address = "layer:main:trace"
    for patch, paths in [
        (
            {address: {"marker_size_pt": 2, "marker_diameter_pt": 4}},
            (
                'patch["layer:main:trace"].marker_diameter_pt',
                'patch["layer:main:trace"].marker_size_pt',
            ),
        ),
        (
            {address + ".line_width_pt": 1.4, address + ".line.width_pt": 1.6},
            ('patch["layer:main:trace.line.width_pt"]', 'patch["layer:main:trace.line_width_pt"]'),
        ),
    ]:
        result = handle(
            study,
            dict(
                op="study_preflight",
                kind="adjust",
                proposal_id=draft["proposal_id"],
                panel="Curves",
                patch=patch,
            ),
        )
        [issue] = result["issues"]
        assert (issue["path"], issue["related_path"]) == paths
    assert ink(read(study, draft)["figures"][0])["A"]["line"]["line_width_pt"] == 1


def test_reused_binding_does_not_discard_mark_style(study):
    req = dict(
        name="XY", source="prepared/curves.csv", x=0, y=1, rule_id="ordinary_xy", marks="point_line"
    )
    draft = handle(study, dict(op="study_propose", kind="create", figures=[req]))
    style = dict(line_width_pt=-1)
    layer = dict(
        id="second",
        binding_id="source:0",
        set=dict(label="Other"),
        marks=[dict(type="line", style=style), dict(type="point")],
    )
    op = dict(op="add_layer", target="view:main", layer=layer)
    args = dict(kind="adjust", panel="XY", proposal_id=draft["proposal_id"], ops=[op])
    blocked = handle(study, dict(op="study_preflight", **args))
    assert blocked["issues"][0]["path"] == "ops[0].layer.marks[0].style.line_width_pt"
    style["line_width_pt"] = 1.25
    layer["set"]["line_width_pt"] = 1.6
    [issue] = handle(study, dict(op="study_preflight", **args))["issues"]
    assert (issue["path"], issue["related_path"]) == (
        "ops[0].layer.set.line_width_pt",
        "ops[0].layer.marks[0].style.line_width_pt",
    )
    layer["set"].pop("line_width_pt")
    adjusted = handle(study, dict(op="study_propose", **args))
    fig = read(study, adjusted)["figures"][0]
    previous, extra = fig["spec"]["views"][0]["layers"]
    assert "line_width_pt" not in previous["marks"][0]["style"]
    assert extra["marks"][0]["style"]["line_width_pt"] == 1.25
    assert fig["declaration"]["preference_origin"][extra["id"]]["line_width_pt"] == "panel"


def widths(fig):
    return {
        layer["id"]: next(
            m["style"]["line_width_pt"] for m in layer["marks"] if m["type"] == "line"
        )
        for view in figure.compile_plot(fig)["views"]
        for layer in view["layers"]
    }


def test_equal_width_is_an_edit_across_review_reorder_and_import(study):
    from test_preferences_recipes import pref, propose, review
    from test_study_workbench import running, request
    import json

    a, b = "layer:main:trace", "layer:main:B"
    with running(study) as server:
        review(server, propose(study, level="paper", set={"line_width_pt": 1.25}))
        initial = accept(study, create(study, styled=False))["figures"][0]
        assert widths(initial) == {a: 1.25, b: 1.25}
        old_files = [(study / f"figures/Curves.{ext}").read_bytes() for ext in ("pdf", "svg")]
        draft = handle(
            study,
            dict(
                op="study_propose",
                kind="adjust",
                panel="Curves",
                patch={a + ".line_width_pt": 1.25},
            ),
        )
        [delta] = draft["invariance_report"]["Curves"]["modified"]
        assert delta == dict(
            target=a, property="preference_origin.line_width_pt", before="paper", after="panel"
        )
        pinned = accept(study, draft)["figures"][0]
        assert old_files == [
            (study / f"figures/Curves.{ext}").read_bytes() for ext in ("pdf", "svg")
        ]
        with request(server, "state") as response:
            assert json.load(response)["preferences"] == pref(study)
        origins = pref(study)["origins"]["Curves"]
        assert origins["main"]["line_width_pt"] == "paper"
        assert origins[a]["line_width_pt"] == "panel" and "line_width_pt" not in origins[b]
        moved = accept(
            study,
            handle(
                study,
                dict(
                    op="study_propose",
                    kind="adjust",
                    panel="Curves",
                    patch={a + ".z_order": 2, b + ".z_order": 8},
                ),
            ),
        )["figures"][0]
        review(
            server, propose(study, level="paper", set={"line_width_pt": 1.6}, apply_to=["Curves"])
        )
        after = Study(study).document()[0]["figures"][0]
        assert widths(after) == {a: 1.25, b: 1.6}
        assert facts(initial) == facts(pinned) == facts(moved) == facts(after)
        # Reset is level-wide. It cannot erase accepted per-layer choices.
        review(server, propose(study, level="paper", action="reset"))
        assert not pref(study)["paper"]["defaults"]
        assert Study(study).document()[0]["figures"][0] == after
    dest = study.parent / (study.name + "-import")
    handle(dest, dict(op="init"))
    job = dict(source_paper=str(study), panels={"Curves": "Imported"}, sample_map={"A": "New"})
    result = accept(dest, handle(dest, dict(op="study_propose", kind="import", imports=[job])))
    imported = result["figures"][0]
    assert imported["declaration"]["preference_origin"] == origins
    assert imported["datasets"] == after["datasets"] and widths(imported) == widths(after)
    draft = propose(dest, level="paper", set={"line_width_pt": 1.75}, apply_to=["Imported"])
    assert widths(read(dest, draft)["figures"][0]) == {a: 1.25, b: 1.75}


@pytest.mark.parametrize("at_creation", [False, True])
def test_zoom_copies_local_exceptions_once(study, at_creation):
    from test_preferences_recipes import propose

    req = curves(styled=True)
    req["panel_size"] = "150x85"
    req["views"][0]["limits"] = dict(x=[0, 2], y=[0, 15])
    view = dict(
        id="detail",
        zoom=dict(view="main", x=[0.5, 1.6], y=[2, 5]),
        placement=dict(parent_view="main", box=[0.05, 0.05, 0.39, 0.42]),
    )
    if at_creation:
        req["views"].append(view)
    result = accept(
        study,
        handle(
            study,
            dict(
                op="study_propose",
                kind="create",
                figures=[req],
                paper_config=dict(tables=dict(signals=dict(source="prepared/curves.csv"))),
            ),
        ),
    )
    if not at_creation:
        result = accept(
            study,
            handle(
                study,
                dict(
                    op="study_propose",
                    kind="adjust",
                    panel="Curves",
                    ops=[dict(op="add_view", view=view)],
                ),
            ),
        )
    child = "layer:detail:A" if at_creation else "layer:detail:trace"
    assert widths(result["figures"][0])[child] == 1.25
    result = accept(
        study,
        handle(
            study,
            dict(
                op="study_propose",
                kind="adjust",
                panel="Curves",
                patch={"layer:main:trace.line_width_pt": 1.4},
            ),
        ),
    )
    draft = propose(study, level="paper", set={"line_width_pt": 1.6}, apply_to=["Curves"])
    updated = read(study, draft)["figures"][0]
    assert facts(updated) == facts(result["figures"][0])
    assert widths(updated) == {
        "layer:main:trace": 1.4,
        "layer:main:B": 1.6,
        child: 1.25,
        "layer:detail:B": 1.6,
    }


def test_copies_of_one_binding_reopen_as_independent_layers(study):
    from test_preferences_recipes import propose

    accept(study, create(study, styled=False))
    copy = dict(binding_id="A", id="twin", set=dict(label="Comparison", line_width_pt=1.42))
    original = accept(
        study,
        handle(
            study,
            dict(
                op="study_propose",
                kind="adjust",
                panel="Curves",
                ops=[dict(op="add_layer", target="view:main", layer=copy)],
            ),
        ),
    )["figures"][0]
    expected = {"layer:main:trace": 1, "layer:main:B": 1, "layer:main:twin": 1.42}
    assert widths(original) == expected
    for base, name in [("Curves", "Copy"), ("Copy", "Nested")]:
        clone = dict(
            name=name, clone_from=dict(panel=base), bindings=curves(styled=False)["bindings"]
        )
        result = accept(
            study, handle(study, dict(op="study_propose", kind="create", figures=[clone]))
        )
        assert result["figures"][0] == original
        assert widths(result["figures"][-1]) == expected
        assert result["figures"][-1]["datasets"] == original["datasets"]
    draft = propose(study, level="paper", set={"line_width_pt": 1.6}, apply_to=["Nested"])
    panels = read(study, draft)["figures"]
    assert panels[:2] == result["figures"][:2]
    assert widths(panels[-1]) == {
        "layer:main:trace": 1.6,
        "layer:main:B": 1.6,
        "layer:main:twin": 1.42,
    }


def test_local_width_preserves_measured_statistics_and_exported_ink(study):
    from math import dist
    from benchmarks.sciplot_bench.agent_cases import graph

    req = graph(study / "prepared", "pin")
    before = accept(study, handle(study, dict(op="study_propose", kind="create", figures=[req])))[
        "figures"
    ][0]
    raw = (study / "prepared/raw.csv").read_bytes()
    target = "layer:main:a"
    after = accept(
        study,
        handle(
            study,
            dict(
                op="study_propose",
                kind="adjust",
                panel="Fig1a",
                ops=[dict(target=target, set={"line_width_pt": 1.65})],
            ),
        ),
    )["figures"][0]
    assert facts(after) == facts(before)
    assert after["statistics"] == before["statistics"]
    assert sorted((r["mean"], r["sd"], r["n"]) for r in after["statistics"].values()) == [
        (4, 1, 3),
        (7, 2, 3),
    ]
    assert (study / "prepared/raw.csv").read_bytes() == raw
    svg = ElementTree.parse(study / "figures/Fig1a.svg")
    with pymupdf.open(study / "figures/Fig1a.pdf") as pdf:
        paths = pdf[0].get_drawings()
    for key, expected in (("a", 1.65), ("b", 1.0)):
        [line] = [
            node
            for group in svg.iter()
            if group.get("data-target") == "layer:main:" + key
            for node in group.findall(".//{*}polyline")
        ]
        assert float(line.get("stroke-width")) == expected
        color = line.get("stroke")
        [curve] = [
            r
            for r in paths
            if r["fill"]
            and r["rect"].width > 100
            and "#%02x%02x%02x" % tuple(round(c * 255) for c in r["fill"]) == color
        ]
        assert 2 * dist(*curve["items"][-1][1:]) == pytest.approx(expected, abs=0.001)


def test_reused_binding_clone_preserves_shared_legend_members(study):
    from benchmarks.sciplot_bench.agent_cases import graph

    req = graph(study / "prepared", "pair")
    accept(study, handle(study, dict(op="study_propose", kind="create", figures=[req])))
    copy = dict(binding_id="a", id="twin", set=dict(label="Twin", line_width_pt=1.4))
    step = dict(op="add_layer", target="view:main", layer=copy)
    accept(study, handle(study, dict(op="study_propose", kind="adjust", panel="Fig1a", ops=[step])))
    clone = dict(name="Copy", clone_from=dict(panel="Fig1a"), bindings=req["bindings"])
    original, result = accept(
        study, handle(study, dict(op="study_propose", kind="create", figures=[clone]))
    )["figures"]
    assert widths(original) == widths(result)
    assert result["spec"]["guides"][0]["members"] == original["spec"]["guides"][0]["members"]
