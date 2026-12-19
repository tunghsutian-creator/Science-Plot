"""Failure-only diagnostics must preserve the ordinary editor's semantics."""

import pytest

from sciplot_core.current import project, service
from sciplot_core.current.dialogue import _alternative
from sciplot_core.current.edit_review import review
from sciplot_core.current.scene import Scene


@pytest.fixture
def scene(tmp_path):
    path = tmp_path / "two.sciplot"
    src = tmp_path / "two.csv"
    src.write_text("omega (rad/s),G′ (Pa),G″ (Pa)\n1,5,2\n10,8,4\n100,7,5\n")
    service.create(
        dict(
            project_file=path,
            source=str(src),
            name="F",
            rule_id="rheology_frequency_sweep",
            x=0,
            series=[dict(y=1, label="A"), dict(y=2, label="B")],
        )
    )
    return Scene(path, panel="F")


def test_recover_independent_fields_without_refitting_or_mutating(scene, monkeypatch):
    def unexpected(*args):
        pytest.fail("Diagnostics must not fit")

    monkeypatch.setattr(service, "fit", unexpected)
    edits = {
        "x.label": "f (Hz)",
        "y.label": "G′ (Pa)",
        "z.label": "q",
        "s1.unknown": 2,
        "s1.bar": "#123456",
        "x.ticks": [3, 1],
        "*.size": -2,
        "legend.columns": 0,
        "s2.line": "blue",
    }
    before = project.digest([scene.doc, edits])
    issues = {row["field"]: row for row in review(scene, edits)}
    assert set(issues) == set(edits)
    assert issues["x.label"]["expected"] == "ω (rad s⁻¹)"
    assert issues["y.label"]["expected"] == "G′, G″ (Pa)"
    assert all(row["code"] and row["message"] for row in issues.values())
    assert project.digest([scene.doc, edits]) == before


@pytest.mark.parametrize("keys", [("*.size", "s2.size"), ("s1.size", "*.size")])
def test_conflicting_wildcard_and_unrelated_error(scene, keys):
    first, second = keys
    edits = {first: 2, "s4.label": "bad", second: 3}
    with pytest.raises(ValueError) as original:
        scene.intent([{first: 2, second: 3}])
    unknown, repeated = review(scene, edits)
    assert unknown["field"] == "s4.label"
    assert repeated["field"] == second and repeated["message"] == str(original.value)


def test_mixed_valid_and_invalid_and_deliberate_crop(scene):
    good = {"x.max": 10, "*.size": 2, "s1.every": "auto", "legend.columns": 2}
    _alternative(scene, [good])
    assert review(scene, good) == []
    (issue,) = review(scene, dict(good, **{"s2.width": 0}))
    assert issue["field"] == "s2.width"
    # Domain conflicts require a complete fit. Return no substitute field diagnosis.
    bad = {"x.max": 0.1}
    with pytest.raises(ValueError):
        _alternative(scene, [bad])
    assert review(scene, bad) == []


def test_unlock_before_single_endpoint_and_preserve_conflicts(tmp_path, monkeypatch):
    src = tmp_path / "phase.csv"
    src.write_text("omega (rad/s),phase (°)\n1,10\n10,80\n")
    path = tmp_path / "phase.sciplot"
    service.create(
        dict(
            project_file=path,
            source=str(src),
            x=0,
            y=1,
            name="F",
            rule_id="rheology_frequency_sweep",
            phase_range_deg=[0, 90],
        )
    )
    scene = Scene(path, panel="F")
    valid = {"y.phase_range_deg": "auto", "y.max": 85}
    _alternative(scene, [valid])
    assert review(scene, valid) == []

    def conflict(*args):
        raise project.Conflict("stale")

    monkeypatch.setattr(service, "edit_target", conflict)
    with pytest.raises(project.Conflict):
        review(scene, valid)
