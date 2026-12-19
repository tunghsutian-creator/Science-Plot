"""Interactions are pinned to explicit trials and measured visual objects."""

import json
from pathlib import Path

import pytest

from sciplot_core.current.dialogue import handle
from sciplot_core.current.session import Session
from sciplot_core.current import project

DATA = Path(__file__).parent / "data"


def test_native_band_in_existing_document(tmp_path):
    """Lower-level interval figures preserve the explicit band representation."""
    from sciplot_core.current.figure import build, fit

    table = tmp_path / "interval.csv"
    table.write_text(
        "Strain,Tensile stress,Low,High\n0,0,0,0.2\n1,2,1,3\n2,3,2.3,4\n3,1,0.5,1.3\n"
    )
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
    ref = handle(path, dict(op="open", panel="Interval"))["ref"]
    reply = handle(
        path,
        dict(
            op="try",
            ref=ref,
            watch={"s1": [1, 2]},
            out=str(tmp_path / "trial"),
            variants={"A": {}, "B": {"y.max": 3.5}},
        ),
    )
    assert reply["options"]["A"]["marks"]["s1.band"] == ["visible", "visible"]
    assert reply["options"]["B"]["marks"]["s1.band"] == ["visible", "partial"]
    assert ["partial_band", "s1", 1] in reply["options"]["B"]["warnings"]


def make(folder, case):
    fig = next(
        c["figure"]
        for c in json.loads((DATA / "cases.json").read_bytes())
        if c["id"] == case
    )
    fig["source"] = str(DATA / "prepared" / fig["source"])
    study = folder / "P.sciplot"
    session = Session(study)
    reply = session.request(dict(op="create", figures=[fig]))
    return study, session, reply["ref"]


def test_trial_without_targets_still_finds_clipped_interval(tmp_path):
    _, s, ref = make(tmp_path, "tensile_strength")
    trial = s.request(
        dict(
            op="try",
            ref=ref,
            out=str(tmp_path / "cut"),
            variants={"A": {}, "B": {"y.max": 30}},
        )
    )
    assert trial["options"]["A"] == {}
    assert trial["options"]["B"]["warnings"] == [
        ["partial_bar", "s1", 1],
        ["partial_errorbar", "s1", 2],
    ]


def test_errorbar_and_branch_handles(tmp_path):
    study, s, ref = make(tmp_path, "tensile_strength")
    before = study.read_bytes()
    watch = {"s1": [2, 4]}
    values = s.request(dict(op="get", ref=ref, watch=watch))
    assert values["channels"]["s1"] == dict(y_low=[26, 28], y_high=[32, 34])
    trial = s.request(
        dict(
            op="try",
            ref=ref,
            out=str(tmp_path / "first"),
            variants={"A": {}, "B": {"y.max": 30}},
            watch=watch,
        )
    )
    assert trial["options"]["B"]["marks"] == {
        "s1.bar": ["visible", "partial"],
        "s1.errorbar": ["partial", "partial"],
    }
    pick = dict(proof=trial["proof"], pick="B")
    focus = s.request(dict(op="detail", **pick, target="s1.errorbar"))
    assert list(focus) == ["rows"] and all(
        r["ink"] == "visible" and r["status"] == "partial" for r in focus["rows"]
    )
    with pytest.raises(ValueError):
        s.request(dict(op="detail", **pick, target="s1.line"))
    with pytest.raises(ValueError):
        s.request(dict(op="detail", **pick, dir=str(tmp_path / "first")))
    with pytest.raises(ValueError):
        Session(study).request(dict(op="detail", **pick))
    fields = {
        "s1.cap": 8,
        "s1.error_width": 1.5,
        "s1.error_color": "#002255",
        "s1.bar_opacity": 0.5,
        "s1.bar_border": 0.2,
    }
    newer = s.request(
        dict(
            op="refine",
            proof=trial["proof"],
            pick="A",
            out=str(tmp_path / "second"),
            variants={"B": fields},
        )
    )
    assert newer["options"]["B"]["marks"]["s1.errorbar"] == ["visible", "visible"]
    assert (
        s.request(
            dict(
                op="view",
                proof=trial["proof"],
                pick=["A", "B"],
                box="s1.errorbar",
                width=480,
                out=str(tmp_path / "zoom"),
            )
        )["width"]
        == 480
    )
    assert s.request(dict(op="detail", **pick, target="s1.errorbar")) == focus
    saved = s.request(
        dict(op="commit", proof=newer["proof"], pick="B", out=str(tmp_path / "saved"))
    )
    assert (
        s.request(dict(op="get", ref=saved["ref"], fields=list(fields)))["fields"]
        == fields
    )
    assert (
        s.request(dict(op="get", ref=ref, fields=["s1.cap"]))["fields"]["s1.cap"] != 8
    )
    assert study.read_bytes() == before
    assert (tmp_path / "saved/figure.pdf").read_bytes() == (
        tmp_path / "second/B.pdf"
    ).read_bytes()
    study.write_bytes((tmp_path / "saved/Paper.sciplot").read_bytes())
    with pytest.raises(project.Conflict):
        s.request(dict(op="get", ref=ref, watch=watch))
    with pytest.raises(project.Conflict):
        s.request(dict(op="commit", **pick, out=str(tmp_path / "stale")))
    assert not (tmp_path / "stale").exists()


def test_grid_independent_of_duplicate_x(tmp_path):
    p, s, ref = make(tmp_path, "heatmap")
    with pytest.raises(ValueError, match="repeated"):
        s.request(dict(op="get", ref=ref, watch={"s1": [0]}))
    watch = {"s1": [{"i": 0}, {"i": 5}]}
    assert s.request(dict(op="get", ref=ref, watch=watch))["channels"]["s1"]["z"] == [
        29.5,
        4.5,
    ]
    fresh = handle(p, dict(op="open", panel=s.request({"op": "open"})["panels"][0]))
    with pytest.raises(ValueError):
        s.request(dict(op="get", ref=fresh["ref"], watch=watch))
    r = s.request(
        dict(
            op="try",
            ref=ref,
            out=str(tmp_path / "test"),
            variants={"A": {}},
            watch=watch,
        )
    )
    assert r["options"]["A"]["marks"]["s1.scalar_grid"] == ["visible", "visible"]


def test_category_and_points_are_separate(tmp_path):
    _, s, ref = make(tmp_path, "impact_metric")
    watch = {"s1": [{"i": 0}, {"i": 5}]}
    output = s.request(
        dict(
            op="try",
            ref=ref,
            out=str(tmp_path / "test"),
            variants={"A": {"y.max": 2.5}},
            watch=watch,
        )
    )
    r = output["options"]["A"]
    assert r["points"]["s1"] == ["drawn", "clipped"]
    assert r["marks"]["s1.boxplot"] == ["partial", "clipped"]
