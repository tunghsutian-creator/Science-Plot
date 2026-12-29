"""Pending revisions keep the paper untouched and track annotations by plot identity."""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from sciplot_core.current import figure, project
from sciplot_core.study import Study, proposals, previews
from test_adaptive_statistics import independent
from test_candidate_review import pin, queue
from test_entrypoint_parity import stdio
from test_study_paths import TABLE
from test_workbench_3_0 import op, seed

pytestmark = pytest.mark.usefixtures("study_home")


def initial(root, count=4):
    Study(root).init()
    stats = independent(root / "prepared")
    for role in ("summary", "replicates"):
        source = stats["bindings"]["stats"][role]
        source["source"] = "prepared/" + Path(source["source"]).name
    stats["views"][0].pop("projection")
    (root / "prepared/test.csv").write_text(TABLE)
    (root / "prepared/new.csv").write_text(TABLE.replace("2,7", "2,12"))
    rows = [stats] + [
        dict(
            name=f"F{i}",
            rule_id="tensile_curve",
            source="prepared/test.csv",
            x=0,
            y=1,
            sample_id="A",
            label="A",
        )
        for i in range(1, count)
    ]
    draft = op(root, "propose", kind="create", figures=rows)
    boxes = deepcopy(stats)
    boxes["views"][0]["projection"] = dict(bar=False, errorbar=False, box=True)
    boxes["bindings"]["stats"]["quantity"] = "Tensile strength"
    return draft, boxes


def marks(fig):
    return {
        m["type"]
        for layer in figure.compile_plot(fig)["views"][0]["layers"]
        if layer.get("visible", True)
        for m in layer["marks"]
    }


def artwork(study, key, name):
    folder = study.proposals / key
    return [
        (folder / p).stat().st_ino
        for p in (f"figures/{name}.pdf", f"figures/{name}.svg", f"after/{name}.png")
    ]


def private(study, key):
    record = proposals.pending(study, key)
    assert not study.file.exists() and not list((study.root / "figures").iterdir())
    assert not any(g.get("plate") for g in record["grid"])
    return previews.panels(proposals.candidate_document(study, record)[0])


def test_revision_chain(tmp_path):
    root = tmp_path
    draft, boxes = initial(root)
    store = Study(root)
    key = draft["proposal_id"]
    assert "bar" in marks(private(store, key)["Stats"])
    for name in ("Stats", "Stats", "F1", "F2", "F3"):
        pin(root, key, name, text=name)
    keep = artwork(store, key, "F3")
    original = [p["id"] for r in queue(root) for p in r["pins"]]
    changes = [
        dict(kind="replace", figures=[boxes], resolve_pins=[original[0]]),
        dict(
            kind="revise",
            steps=[
                dict(
                    panel="F1",
                    prepared=dict(source="prepared/new.csv", x=0, y=1, sample_id="A", label="A"),
                )
            ],
            resolve_pins=[],
        ),
        dict(kind="rename", renames={"F1": "Changed"}),
        dict(kind="remove", panels=["F2"]),
        dict(kind="adjust", panel="Changed", patch={"panel.size": "90x55"}, resolve_pins=[]),
    ]
    for change in changes:
        req = dict(change, proposal_id=key)
        before = {p: p.read_bytes() for p in store.meta.rglob("*") if p.is_file()}
        check = stdio(root, [("study_preflight", dict(req, measure=True))])[0]["structuredContent"]
        assert check["status"] == "ready", str(check["issues"])
        assert before == {p: p.read_bytes() for p in store.meta.rglob("*") if p.is_file()}
        result = stdio(root, [("study_propose", req)])[0]["structuredContent"]
        assert result["supersedes"] == key and result["status"] == "pending"
        assert not (store.proposals / key).exists()
        key = result["proposal_id"]
        assert artwork(store, key, "F3") == keep
        panels = private(store, key)
        assert marks(panels["Stats"]) == {"boxplot", "point"}
    assert list(panels) == ["Stats", "Changed", "F3"]
    assert panels["Changed"]["sources"][0]["file"] == "new.csv"
    assert 12 in next(iter(panels["Changed"]["datasets"].values()))["columns"]["y"]["values"]
    assert "Tensile strength" in str(panels["Stats"]["spec"]["scales"])
    assert [(row["panel"], row["pins"][0]["id"]) for row in queue(root)] == [
        ("Stats", original[1]),
        ("Changed", original[2]),
        ("F3", original[4]),
    ]
    assert all(row["proposal_id"] == key for row in queue(root))
    archive = json.loads((store.meta / "history/resolved-candidates.json").read_bytes())
    assert archive[0]["panel_pins"]["F2"][0]["id"] == original[3]
    assert archive[1]["panel_pins"]["Stats"][0]["id"] == original[0]
    assert not list((store.proposals / key).rglob("F2.*"))
    # Simulate an explicit reviewer decision only after checking the entire pending chain.
    op(root, "accept", proposal_id=key)
    assert previews.panels(store.document()[0]) == panels
    assert not op(root, "brief")["drift"]


def test_batch_swaps_names_and_archives_removed_notes(tmp_path):
    draft, boxes = initial(tmp_path)
    key = draft["proposal_id"]
    for name in ("F1", "F2", "Stats", "F3"):
        pin(tmp_path, key, name, text=name, note=name)
    step = dict(
        kind="batch",
        proposal_id=key,
        resolve_pins=[],
        steps=[
            dict(kind="rename", renames={"F1": "F2", "F2": "F1"}),
            dict(kind="replace", figures=[boxes]),
            dict(kind="adjust", panel="F2", patch={"panel.size": "90x55"}),
            dict(
                kind="revise",
                panel="F1",
                prepared=dict(source="prepared/new.csv", x=0, y=1, sample_id="A", label="A"),
            ),
            dict(kind="remove", panels=["F3"]),
        ],
    )
    check = op(tmp_path, "preflight", **step, measure=True)
    assert check["status"] == "ready", str(check["issues"])
    new = op(tmp_path, "propose", **step)
    store = Study(tmp_path)
    figures = private(store, new["proposal_id"])
    assert list(figures) == ["Stats", "F2", "F1"]
    assert {row["panel"]: row["pins"][0]["text"] for row in queue(tmp_path)} == {
        "Stats": "Stats",
        "F1": "F2",
        "F2": "F1",
    }
    assert new["panels"]["F2"]["after_size"] == "90x55"
    assert figures["F1"]["sources"][0]["file"] == "new.csv"
    archive = json.loads((store.meta / "history/resolved-candidates.json").read_bytes())[0]
    assert archive["panel_notes"]["F3"] == "F3" and list(archive["panel_pins"]) == ["F3"]
    op(tmp_path, "accept", proposal_id=new["proposal_id"])
    assert not op(tmp_path, "brief")["drift"]


def test_named_refresh_during_first_review(tmp_path):
    draft = seed(tmp_path)
    key = draft["proposal_id"]
    path = tmp_path / "prepared/curves.csv"
    rows = path.read_text().splitlines()
    line = rows[-1].split(",")
    line[-1] = str(float(line[-1]) + 1)
    path.write_text("\n".join(rows[:-1] + [",".join(line)]) + "\n")
    req = dict(kind="revise", proposal_id=key, refresh=[dict(table="curves")])
    report = op(tmp_path, "preflight", **req)
    assert report["status"] == "ready", str(report["issues"])
    result = op(tmp_path, "propose", **req)
    assert result["tables"]["curves"] != draft["tables"]["curves"]
    private(Study(tmp_path), result["proposal_id"])
    path.write_text(path.read_text() + "\n")
    with pytest.raises(project.Conflict):
        op(tmp_path, "accept", proposal_id=result["proposal_id"])


def test_structural_revision_of_adjustment_is_scoped(tmp_path):
    draft, _ = initial(tmp_path)
    op(tmp_path, "accept", proposal_id=draft["proposal_id"])
    store = Study(tmp_path)
    before = store.file.read_bytes()
    change = op(tmp_path, "propose", kind="adjust", panel="F1", patch={"panel.size": "90x55"})
    key = change["proposal_id"]
    pin(tmp_path, key, "F1")
    for step in [
        dict(kind="remove", panels=["F2"]),
        dict(kind="rename", renames={"Stats": "Other"}),
        dict(
            kind="batch",
            steps=[dict(kind="rename", renames={"F1": "B"}), dict(kind="remove", panels=["F3"])],
        ),
        dict(
            kind="batch",
            steps=[dict(kind="remove", panels=["F1"]), dict(kind="create", figures=[{}])],
        ),
    ]:
        with pytest.raises(ValueError):
            op(tmp_path, "propose", proposal_id=key, **step)
        assert queue(tmp_path)[0]["proposal_id"] == key
    new = op(tmp_path, "propose", proposal_id=key, kind="rename", renames={"F1": "Renamed"})
    assert store.file.read_bytes() == before and "edits" not in new
    assert queue(tmp_path)[0]["panel"] == "Renamed"
    op(tmp_path, "accept", proposal_id=new["proposal_id"])
    assert queue(tmp_path)[0]["panel"] == "Renamed"
    assert not (tmp_path / "figures/F1.pdf").exists()
    assert (tmp_path / "figures/Renamed.pdf").exists()


def test_changed_source_must_belong_to_the_revision(tmp_path):
    draft, boxes = initial(tmp_path)
    key = draft["proposal_id"]
    store = Study(tmp_path)
    pin(tmp_path, key, "Stats", note="awaiting replacement")
    before = queue(tmp_path)
    path = tmp_path / "prepared/test.csv"
    path.write_text(TABLE.replace("2,7", "2,21"))
    # An unrelated change cannot be excused by supplying a valid replacement for Stats.
    req = dict(kind="replace", figures=[boxes], proposal_id=key)
    assert op(tmp_path, "preflight", **req)["status"] == "blocked"
    with pytest.raises(project.Conflict, match="test.csv"):
        op(tmp_path, "propose", **req)
    assert queue(tmp_path) == before
    assert "bar" in marks(private(store, key)["Stats"])
    path.write_text(TABLE)
    for step in [
        dict(kind="create", figures=[boxes]),
        dict(
            kind="batch",
            steps=[
                dict(kind="remove", panels=["F1"]),
                dict(kind="remove", panels=["F2"], proposal_id=key),
            ],
        ),
        dict(kind="replace", figures=[boxes], base_generation="stale"),
    ]:
        with pytest.raises((ValueError, project.Conflict)):
            op(tmp_path, "propose", proposal_id=key, **step)
        assert queue(tmp_path) == before


def test_pending_replaced_data_cannot_be_renewed_as_an_adjustment(tmp_path):
    draft, _ = initial(tmp_path)
    op(tmp_path, "accept", proposal_id=draft["proposal_id"])
    proposal = op(tmp_path, "propose", kind="adjust", panel="F1", patch={"panel.size": "90x55"})
    revised = op(
        tmp_path,
        "propose",
        kind="revise",
        proposal_id=proposal["proposal_id"],
        panel="F1",
        prepared=dict(source="prepared/new.csv", x=0, y=1, sample_id="A", label="A"),
    )
    assert "edits" not in revised
    other = op(tmp_path, "propose", kind="adjust", panel="F2", patch={"panel.size": "120x55"})
    assert not op(tmp_path, "accept", proposal_id=other["proposal_id"])["renewed"]
    with pytest.raises(project.Conflict):
        op(tmp_path, "accept", proposal_id=revised["proposal_id"])
