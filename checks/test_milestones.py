"""Submission seals are independent of routine undo and supply exact revision facts."""

import json
import os
import subprocess
from hashlib import sha256
from math import sqrt
from pathlib import Path

import pytest

from sciplot_core.current import project
from sciplot_core.study import Study
from test_derivation import accept, op, setup
from test_manuscript_ledger import ledger, snap

pytestmark = pytest.mark.usefixtures("study_home")


def milestone(root, action="create", key="R0", **kw):
    return op(root, "milestone", action=action, milestone_id=key, **kw)


def rpc(root, name, **args):
    params = dict(name="sciplot_" + name, arguments=dict(paper=str(root), **args))
    payload = json.dumps(dict(jsonrpc="2.0", id=1, method="tools/call", params=params))
    result = json.loads(
        subprocess.check_output(
            [os.environ.get("SCIPLOT_TEST_COMMAND", "skill/scripts/sciplot"), "mcp"],
            input=payload + "\n",
            text=True,
        )
    )["result"]
    assert not result["isError"], result
    return result["structuredContent"]


def test_seal_survives_21_edits_gc_and_rename(tmp_path):
    figures, *_ = setup(tmp_path)
    generation = accept(tmp_path, kind="create", figures=figures[:1])
    study = Study(tmp_path)
    original = study.file.read_bytes()
    report = rpc(
        tmp_path,
        "study_milestone",
        action="create",
        milestone_id="R0",
        title="First submission",
        note="Reviewed",
    )
    assert report["generation"] == generation
    folder = study.meta / "milestones/R0"
    assert all(f.stat().st_mode & 0o222 == 0 for f in folder.iterdir())
    before = snap(folder)
    for key in ("R0", "r0", "../R0", "R.0", ""):
        with pytest.raises(ValueError):
            milestone(tmp_path, key=key)
    with pytest.raises(ValueError):
        milestone(tmp_path, action="delete")
    name = "Trace"
    for i in range(21):
        target = f"P{i}"
        accept(tmp_path, kind="rename", renames={name: target})
        name = target
    op(tmp_path, "gc")
    assert len(op(tmp_path, "history")["history"]) == 15
    assert len(list((study.meta / "history").glob("*.sciplot"))) == 15
    assert snap(folder) == before
    assert (folder / "Paper.sciplot").read_bytes() == original
    home = Path.home()
    old = snap(tmp_path), snap(home)
    info = rpc(tmp_path, "study_milestone", action="inspect", milestone_id="R0")
    assert info["title"] == "First submission" and info["note"] == "Reviewed"
    assert rpc(tmp_path, "study_milestone", action="list")["milestones"][0]["milestone_id"] == "R0"
    diff = rpc(tmp_path, "manuscript_ledger", since_milestone="R0")["milestone_diff"]
    assert diff["figure_renumbering"][0]["after_name"] == name and not diff["numeric_shifts"]
    assert old == (snap(tmp_path), snap(home))


def test_seal_requires_current_evidence_and_exact_links(tmp_path):
    figures, manifest, *_ = setup(tmp_path)
    with pytest.raises(ValueError):
        milestone(tmp_path)
    accept(tmp_path, kind="create", figures=figures)
    with pytest.raises(project.Conflict):
        milestone(tmp_path, base_grid_hash="stale")
    for file in (
        manifest,
        tmp_path / "figures/Bars.svg",
        tmp_path / "figures/Trace.pdf",
        tmp_path / "prepared/trace.csv",
    ):
        raw = file.read_bytes()
        file.write_bytes(raw + b" ")
        with pytest.raises(ValueError):
            milestone(tmp_path)
        file.write_bytes(raw)
    assert not (tmp_path / ".sciplot/milestones/R0").exists()
    op(tmp_path, "export")
    state, _, doc, _ = Study(tmp_path).snapshot()
    seal = milestone(tmp_path)
    assert seal["submission_hash"] == state["submission_hash"]
    assert seal["grid"] == state["grid"]
    assert (
        seal["derivations"]["prepared/summary.derivation.json"]
        == sha256(manifest.read_bytes()).hexdigest()
    )
    assert (
        seal["tables"]["prepared/trace.csv"]
        == sha256((tmp_path / "prepared/trace.csv").read_bytes()).hexdigest()
    )
    for fig in doc["figures"]:
        item = seal["panels"][fig["plot_id"]]
        assert item["name"] == fig["name"] and item["figure_number"].startswith("Fig. ")
        for ext in ("pdf", "svg"):
            assert item[ext + "_sha256"] == state["renders"][fig["name"]][ext + "_sha256"]
    with pytest.raises(ValueError, match="since_"):
        ledger(tmp_path, since_generation=seal["generation"], since_milestone="R0")
    path = tmp_path / ".sciplot/milestones/R0/milestone.json"
    path.chmod(0o600)
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(project.Conflict):
        ledger(tmp_path, since_milestone="R0")


def test_diff_matches_plot_id_and_checks_control_only_shifts(tmp_path):
    figures, *_ = setup(tmp_path)
    accept(tmp_path, kind="create", figures=figures)

    def place(names):
        accept(
            tmp_path,
            kind="compose",
            group="Fig1",
            cells=[dict(kind="panel", row=0, col=3 * i, panel=n) for i, n in enumerate(names)],
        )

    place(["Trace", "Bars"])
    milestone(tmp_path)
    assert ledger(tmp_path, since_milestone="R0")["milestone_diff"]["unchanged_count"] == 2
    place(["Bars", "Trace"])
    accept(tmp_path, kind="rename", renames={"Bars": "Strength"})
    revised = figures[1]
    revised["name"] = "Strength"
    binding = revised["bindings"]["stats"]
    binding["summary"]["source"] = "prepared/revised.csv"
    binding["replicates"]["source"] = "prepared/new.csv"
    (tmp_path / "prepared/revised.csv").write_text(
        "Sample,Mean (MPa),SD (MPa),n\nA,5,2,3\nB,7,2,3\n"
    )
    (tmp_path / "prepared/new.csv").write_text(
        "Sample,Specimen,Value (MPa)\nA,A1,3\nA,A2,5\nA,A3,7\nB,B1,5\nB,B2,7\nB,B3,9\n"
    )
    accept(tmp_path, kind="replace", figures=[revised])
    report = ledger(tmp_path, since_milestone="R0", baseline_sample="A")
    diff = report["milestone_diff"]
    move = next(x for x in diff["figure_renumbering"] if x["after_name"] == "Strength")
    assert (move["before"], move["after"]) == ("Fig. 1b", "Fig. 1a")
    shifts = {r["sample_id"]: r for r in diff["numeric_shifts"]}
    a, b = shifts["A"], shifts["B"]
    assert a["before"]["mean"] == 4 and a["after"]["mean"] == 5
    assert a["before"]["sd"] == 1 and a["after"]["sd"] == 2
    assert a["after"]["sem"] == pytest.approx(2 / sqrt(3)) and a["after"]["n"] == 3
    assert a["before"]["max"] == 5 and a["after"]["max"] == 7
    assert b["before"]["pct_change"] == 75 and b["after"]["pct_change"] == 40
    assert rpc(tmp_path, "manuscript_ledger", since_milestone="R0", baseline_sample="A") == report


def test_sample_and_figure_presence_and_labels(tmp_path):
    op(tmp_path, "init")

    def bars(name, labels):
        path = "prepared/" + name + ".csv"
        (tmp_path / path).write_text(
            "Sample,Strength (MPa)\n"
            + "".join(f"{label},{i + 1}.5\n" for i, label in enumerate(labels))
        )
        return dict(
            name=name,
            source=path,
            x=0,
            y=1,
            rule_id="categorical",
            panel_size="90x55",
            category_ids=labels,
        )

    accept(tmp_path, kind="create", figures=[bars("Old", {"A": "A", "B": "B"})])
    milestone(tmp_path)
    accept(tmp_path, kind="create", figures=[bars("New", {"Alpha": "A", "C": "C"})])
    accept(tmp_path, kind="remove", panels=["Old"])
    diff = ledger(tmp_path, since_milestone="R0")["milestone_diff"]
    assert {r["change"] for r in diff["figure_renumbering"]} == {"added", "removed"}
    assert {r["sample_id"]: r["change"] for r in diff["sample_diff"]} == {
        "A": "renamed",
        "B": "removed",
        "C": "added",
    }


def test_seal_is_one_transaction_and_resists_detached_snapshot(tmp_path, monkeypatch):
    figures, *_ = setup(tmp_path)
    accept(tmp_path, kind="create", figures=figures[:1])
    study = Study(tmp_path)
    dest = study.meta / "milestones/R0"
    old = study.state.read_bytes()
    replace = os.replace

    def interrupt(source, target):
        if target == study.state and dest.exists():
            raise OSError("simulated publication failure")
        return replace(source, target)

    with monkeypatch.context() as m:
        m.setattr(os, "replace", interrupt)
        with pytest.raises(OSError, match="simulated"):
            milestone(tmp_path)
    assert not dest.exists() and study.state.read_bytes() == old
    milestone(tmp_path)
    assert (dest / "Paper.sciplot").stat().st_ino != study.file.stat().st_ino
    assert not dest.stat().st_mode & 0o222
    milestone(tmp_path, key="R1-Major")
    copy = dest / "Paper.sciplot"
    copy.chmod(0o600)
    copy.write_bytes(b"truncated")
    with pytest.raises(project.Conflict):
        milestone(tmp_path, "inspect")
    assert milestone(tmp_path, "inspect", "R1-Major")["generation"] == study.document()[1]
