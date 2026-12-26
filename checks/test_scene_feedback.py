"""Interactions are pinned to explicit trials and measured visual objects."""

from tempfile import TemporaryDirectory
from pathlib import Path

import json

import pytest


from sciplot_core.current import project

DATA = Path(__file__).parent / "data"


def test_native_band_in_existing_document(tmp_path):
    """Lower-level interval figures preserve the explicit band representation."""
    from sciplot_core.current.figure import build, fit

    table = tmp_path / "interval.csv"
    table.write_text("Strain,Tensile stress,Low,High\n0,0,0,0.2\n1,2,1,3\n2,3,2.3,4\n3,1,0.5,1.3\n")
    doc = project.new()
    fig = build(
        dict(
            source=str(table),
            name="Interval",
            rule_id="tensile_curve",
            x=0,
            y=1,
            low=2,
            high=3,
        ),
        doc,
        {},
    )
    layer = fig["spec"]["views"][0]["layers"][0]
    layer["marks"][-1] = {
        "id": "mark:interval",
        "type": "band",
        "style": {"fill_opacity": 0.25},
    }
    fit(fig)
    doc["figures"].append(fig)
    path = tmp_path / "interval.sciplot"
    project.save(path, doc)
    panel = project.read(path)[0]["figures"][0]
    watch = [1, 2]
    assert observe(tmp_path, panel, watch)["marks"]["layer:main:signal.band"] == [
        "visible",
        "visible",
    ]
    clipped = observe(tmp_path, panel, watch, 3.5)
    assert clipped["marks"]["layer:main:signal.band"] == ["visible", "partial"]
    assert ["partial_band", "layer:main:signal", 1] in clipped["warnings"]


def make(folder, case):
    from sciplot_core.current.figure import build

    fig = next(
        c["figure"] for c in json.loads((DATA / "cases.json").read_bytes()) if c["id"] == case
    )
    fig["source"] = str(DATA / "prepared" / fig["source"])
    return build(fig, project.new(), {})


def observe(root, fig, watch=None, maximum=None):
    from sciplot_core.current import feedback, service, publication
    from sciplot_core.current.scene import Panel

    if maximum:
        service.edit_target(fig, dict(target_id="axis:main:y", property="maximum", value=maximum))
        service.fit(fig)
    scene = Panel(fig)
    indices, _ = scene.observe({"layer:main:signal": watch} if watch else {})
    with publication.worker() as worker, TemporaryDirectory(dir=root) as tmp:
        report = publication.render(fig, Path(tmp), False, worker, watch=indices)
    return {**feedback.facts(scene, report, indices), **scene.channels(indices)}


def test_trial_without_targets_still_finds_clipped_interval(tmp_path):
    fig = make(tmp_path, "tensile_strength")
    assert not observe(tmp_path, fig).get("warnings")
    assert observe(tmp_path, fig, maximum=30)["warnings"] == [
        ["partial_bar", "layer:main:signal", 1],
        ["partial_errorbar", "layer:main:signal", 2],
    ]


def test_errorbar_readback(tmp_path):
    result = observe(tmp_path, make(tmp_path, "tensile_strength"), [2, 4], 30)
    assert result["channels"]["layer:main:signal"] == dict(y_low=[26, 28], y_high=[32, 34])
    assert result["marks"] == {
        "layer:main:signal.bar": ["visible", "partial"],
        "layer:main:signal.errorbar": ["partial", "partial"],
    }


def test_grid_independent_of_duplicate_x(tmp_path):
    fig = make(tmp_path, "heatmap")
    with pytest.raises(ValueError, match="repeated"):
        observe(tmp_path, fig, [0])
    result = observe(tmp_path, fig, [{"i": 0}, {"i": 5}])
    assert result["channels"]["layer:main:signal"]["z"] == [29.5, 4.5]
    assert result["marks"]["layer:main:signal.scalar_grid"] == ["visible", "visible"]


def test_category_and_points_are_separate(tmp_path):
    r = observe(tmp_path, make(tmp_path, "impact_metric"), [{"i": 0}, {"i": 5}], 2.5)
    assert r["points"]["layer:main:signal"] == ["drawn", "clipped"]
    assert r["marks"]["layer:main:signal.boxplot"] == ["partial", "clipped"]
