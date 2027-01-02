"""One scientific selection and one display through the existing Study vocabulary."""

from copy import deepcopy

import pytest
from sciplot_core.current import figure, project, publication
from sciplot_core.study import handle, Study
from test_view_graph import make, render

pytestmark = pytest.mark.usefixtures("study_home")


@pytest.fixture
def source(tmp_path):
    Study(tmp_path).init("Input equivalence")
    path = tmp_path / "prepared/data.csv"
    path.write_text("Time (s),Signal (V),Other (V)\n0,0,2\n1,3,4\n2,4,7\n")
    return path


def named(src, marks, **entry):
    return dict(
        name="Curve",
        bindings={"source:0": dict(source=src)},
        views=[
            dict(
                id="main",
                rule_id="ordinary_xy",
                layers=[dict(binding_id="source:0", marks=marks, **entry)],
            )
        ],
    )


def test_same_measurement_and_artwork(source):
    src = str(source)
    direct = dict(name="Curve", rule_id="ordinary_xy", source=src, x=0, y=1, marks="point_line")
    long = named(src, [{"type": "line"}, {"type": "point"}], mappings=dict(x=0, y=1))
    other = deepcopy(long)
    other["bindings"]["source:0"].update(x=0, y=1)
    other["views"][0]["layers"][0]["marks"] = ["line", "point"]
    series = dict(
        name="Curve",
        rule_id="ordinary_xy",
        source=src,
        series=[dict(mappings=dict(x=0, y=1))],
        marks=["line", "point"],
    )
    with publication.worker() as engine:
        result = []
        for req in (direct, long, other, series):
            before = deepcopy(req)
            doc, fig = make(req)
            assert before == req
            assert project.unpack(project.pack(doc)[0])[0] == doc
            token = figure.token(fig)
            report, svg, pdf = render(fig, engine)
            assert report["scientific_audit"] == "passed"
            result.append(
                (token["scientific_hash"], token["presentation_hash"], fig["revision"], svg, pdf)
            )
        assert result.count(result[0]) == len(result)


def test_mapping_is_not_inherited_from_a_sibling(source):
    req = named(str(source), "line", mappings=dict(x=0, y=1))
    req["views"].append(
        dict(id="second", rule_id="ordinary_xy", bindings=["source:0"], marks="point")
    )
    with pytest.raises(ValueError, match="shared columns"):
        make(req)
    req["bindings"]["source:0"].update(x=0, y=1)
    _, fig = make(req)
    assert [[m["type"] for m in v["layers"][0]["marks"]] for v in fig["spec"]["views"]] == [
        ["line"],
        ["point"],
    ]
    req["views"][0]["layers"][0]["mappings"]["x"] = False
    with pytest.raises(ValueError, match="Conflicting x"):
        make(req)


def test_geometry_keeps_its_own_rule_and_columns(source):
    req = named(str(source), ["line", "point"], mappings=dict(x=0, y=1))
    req["views"][0]["rule_id"] = "geometry"
    _, a = make(req)
    req["views"][0]["layers"] = [dict(binding_id="source:0", marks="point_line")]
    req["bindings"]["source:0"].update(x=0, y=1)
    _, b = make(req)
    assert a["bindings"] == b["bindings"] and a["sources"] == b["sources"]
    assert a["spec"] == b["spec"]


@pytest.mark.parametrize("op", ["preflight", "study_preflight", "study_propose"])
def test_conflict_in_wrapper_is_not_silently_lost(tmp_path, source, op):
    row = named("prepared/data.csv", "line", mappings=dict(x=0, y=1))
    req = dict(op=op, kind="create", request=dict(figures=[row]), figures=[dict(row, name="Other")])
    if op == "study_propose":
        with pytest.raises(ValueError) as caught:
            handle(tmp_path, req)
        issues = caught.value.issues
        assert caught.value.state == "unchanged"
    else:
        result = handle(tmp_path, req)
        assert result["status"] == "blocked"
        issues = result["issues"]
    assert [(i["path"], i["related_path"]) for i in issues] == [("figures", "request.figures")]
    assert not list(Study(tmp_path).proposals.iterdir())


def test_batch_preserves_both_submitted_selector_paths(tmp_path, source):
    row = named("prepared/data.csv", "line", mappings=dict(x=1, y=2))
    row["bindings"]["source:0"].update(x=0, y=1)
    steps = [dict(kind="create", figures=[row]), dict(kind="remove", panels=["Curve"])]
    req = dict(kind="batch", request=dict(steps=steps))
    result = handle(tmp_path, dict(op="study_preflight", **req))
    assert result["skipped_steps"] == [2]
    with pytest.raises(ValueError) as caught:
        handle(tmp_path, dict(op="study_propose", **req))
    prefix = "request.steps[0].figures[0]."
    for issues in (result["issues"], caught.value.issues):
        assert [(i["path"], i["related_path"]) for i in issues] == [
            (
                prefix + "views[0].layers[0].mappings." + axis,
                prefix + 'bindings["source:0"].' + axis,
            )
            for axis in "xy"
        ]
    assert not list(Study(tmp_path).proposals.iterdir())


def test_pending_and_batch_adjust_use_the_same_layer_input(tmp_path, source):
    row = named("prepared/data.csv", "line", mappings=dict(x=0, y=1))
    draft = handle(tmp_path, dict(op="study_propose", kind="create", figures=[row]))
    ops = [
        dict(
            op="add_binding",
            id="new",
            binding=dict(source="prepared/data.csv", x=0, y=1, label="Extra"),
        ),
        dict(
            op="add_layer",
            target="view:main",
            layer=dict(
                binding_id="new",
                marks=[dict(type="line", style=dict(line_width_pt=1.25)), dict(type="point")],
                mappings={"x": 0, "y": 2},
            ),
        ),
    ]
    args = dict(kind="adjust", panel="Curve", ops=ops)
    key = draft["proposal_id"]
    result = handle(tmp_path, dict(op="study_preflight", proposal_id=key, **args))
    issue = result["issues"][0]
    assert (issue["path"], issue["related_path"]) == ("ops[1].layer.mappings.y", "ops[0].binding.y")
    ops[1]["layer"]["mappings"]["y"] = 1
    batch = dict(
        kind="batch",
        steps=[args, dict(kind="adjust", edits={"Curve": {"layer:main:new.label": "Probe"}})],
        proposal_id=key,
    )
    assert handle(tmp_path, dict(op="study_preflight", measure=True, **batch))["status"] == "ready"
    updated = handle(tmp_path, dict(op="study_propose", **batch))
    assert updated["supersedes"] == key
    doc, _ = project.read(Study(tmp_path).proposals / updated["proposal_id"] / "candidate.sciplot")
    layer = doc["figures"][0]["spec"]["views"][0]["layers"][-1]
    assert [m["type"] for m in layer["marks"]] == ["line", "point"]
    assert layer["label"] == "Probe"
    assert layer["marks"][0]["style"]["line_width_pt"] == 1.25
    origins = doc["figures"][0]["declaration"]["preference_origin"]
    assert origins[layer["id"]]["line_width_pt"] == "panel"
