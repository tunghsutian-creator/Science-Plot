"""Study handoffs through the public handler, using temporary inputs and workspaces."""

from pathlib import Path

import pytest

from sciplot_core.study import INDEX, handle


@pytest.fixture
def study(tmp_path):
    source, folder = tmp_path / "source", tmp_path / "study"
    source.mkdir()
    for name in ("curve.csv", "other.csv", "sheet.csv"):
        (source / name).write_text("original")
    initial = handle(
        folder,
        dict(
            op="init",
            title="Relay",
            roots={"S": str(source)},
            topics={
                k: dict(summary=k, sources=[f"S/{k}.csv"]) for k in ("curve", "other")
            },
        ),
    )
    return source, folder, initial


def run(folder, op, snapshot=None, **fields):
    if snapshot is not None:
        fields["generation"] = snapshot["generation"]
    return handle(folder, dict(op=op, **fields))


def note(**changes):
    return (
        dict(key="unit", state="open", text="Use MPa?", reason="Check units") | changes
    )


def test_windows_pause_decide_and_complete(study):
    _, folder, initial = study
    first = run(folder, "begin", initial, topic="curve", goal="draw")
    root = Path(first["workdir"])
    assert root.is_absolute() and root.parent == folder / "工作区"
    (root / "model.py").write_text("raise RuntimeError()")
    (root / ".scratch").touch()
    other_window = run(folder, "resume")
    assert other_window["state"] == "draft" and other_window["workdir"] == str(root)
    assert other_window["unarchived"]["items"] == ["model.py"]
    with pytest.raises(ValueError, match="generation"):
        run(folder, "begin", initial, topic="other", goal="other task")
    with pytest.raises(ValueError, match="progress"):
        run(folder, "begin", other_window, topic="other", goal="other task")
    with pytest.raises(ValueError):
        run(folder, "finish", first, summary="missing next")
    assert run(folder, "history")["total"] == 0
    saved = run(
        folder, "finish", first, summary="prepared", next="plot", decisions=[note()]
    )
    assert saved["archived"] == saved["recorded"] == 1
    with pytest.raises(ValueError, match="generation"):
        run(folder, "finish", other_window, status="done", summary="stale")
    with pytest.raises(ValueError, match="generation"):
        run(folder, "decide", other_window, topic="curve", decisions=[note()])
    confirmed = note(state="confirmed", text="Use MPa", basis="labels checked")
    decision = run(folder, "decide", saved, topic="curve", decisions=[confirmed])
    assert decision["archived"] == 0
    state = run(folder, "resume")
    assert state["state"] == "paused" and state["goal"] == "draw"
    assert state["summary"] == "prepared" and state["next"] == "plot"
    assert state["decisions"] == [confirmed]
    assert state["files"]["items"] == ["处理方法/model.py"]
    copy = folder / state["folder"] / "处理方法/model.py"
    assert copy.read_bytes() == (root / "model.py").read_bytes()
    assert run(folder, "handoff", topic="curve")["latest"]["path"] == saved["receipt"]
    resumed = run(folder, "begin", state, topic="curve")
    second = Path(resumed["workdir"])
    assert second != root and not list(second.iterdir())
    assert run(folder, "resume")["goal"] == "draw"
    (second / "figure.pdf").write_bytes(b"plot")
    done = run(folder, "finish", resumed, status="done", summary="ready")
    result = run(folder, "resume")
    assert result["state"] == "done" and result["next"] == ""
    assert result["files"]["items"] == ["绘图/figure.pdf"]
    recent = run(folder, "history", topic="curve", limit=2)
    assert recent["total"] == 3 and recent["offset"] == 2
    assert [r["receipt"] for r in recent["items"]] == [
        done["receipt"],
        decision["receipt"],
    ]
    older = run(folder, "history", topic="curve", offset=recent["offset"])
    assert older["items"][0]["receipt"] == saved["receipt"]


def test_independent_decision_versions_and_retirement(study):
    _, folder, initial = study
    first = run(folder, "decide", initial, topic="curve", decisions=[note()])
    assert run(folder, "decisions", topic="other")["items"] == []
    invalid = ([note(state="confirmed")], [note(state="retired")], [note(), note()], [])
    for notes in invalid:
        with pytest.raises(ValueError):
            run(folder, "decide", first, topic="curve", decisions=notes)
    assert run(folder, "history")["total"] == 1
    retired = run(
        folder,
        "decide",
        first,
        topic="curve",
        decisions=[note(state="retired", basis="unit no longer used")],
    )
    assert run(folder, "decisions", topic="curve")["items"] == []
    versions = run(folder, "decisions", topic="curve", history=True)["items"]
    assert [v["state"] for v in versions] == ["retired", "open"]
    assert [v["receipt"] for v in versions] == [retired["receipt"], first["receipt"]]
    assert all(v["current_source"] for v in versions)


def test_local_evidence_review_does_not_reinstate_old_decisions(study):
    src, folder, initial = study
    confirmed = note(state="confirmed", basis="experiment log")
    a = run(folder, "decide", initial, topic="curve", decisions=[confirmed])
    b = run(folder, "decide", a, topic="other", decisions=[confirmed])
    active = run(folder, "begin", b, topic="curve", goal="draw")
    draft = Path(active["workdir"]) / "test.csv"
    draft.write_text("unverified")
    (src / "curve.csv").write_text("changed")
    stale = run(folder, "resume")
    assert stale["state"] == "review" and stale["sources"]["items"] == ["S/curve.csv"]
    assert "summary" not in stale and "goal" not in stale
    assert run(folder, "decisions", topic="other")["items"] == [confirmed]
    with pytest.raises(ValueError):
        run(folder, "finish", stale, summary="premature", status="done")
    with pytest.raises(ValueError):
        run(folder, "decide", stale, topic="curve", decisions=[confirmed])
    checked = run(
        folder,
        "update",
        stale,
        topic="curve",
        sources=["S/curve.csv"],
        summary="revised",
    )
    assert run(folder, "resume")["state"] == "review"
    assert run(folder, "decisions", topic="curve")["items"] == [
        dict(key="unit", state="review")
    ]
    versions = run(folder, "decisions", topic="curve", history=True)["items"]
    assert (
        versions[0]["current_source"] is False
        and versions[0]["receipt"] == a["receipt"]
    )
    with pytest.raises(ValueError):
        run(folder, "finish", checked, summary="old draft", status="done")
    dropped = run(folder, "finish", checked, summary="superseded", status="abandoned")
    assert dropped["archived"] == 0 and draft.read_text() == "unverified"
    run(folder, "decide", dropped, topic="curve", decisions=[confirmed])
    assert run(folder, "decisions", topic="curve")["items"] == [confirmed]


def test_related_sheet_change_cannot_silently_validate_old_sample(study):
    src, folder, initial = study
    links = {"S/curve.csv": {"sample": "E4", "related": "S/sheet.csv"}}
    linked = run(folder, "link", initial, links=links)
    assert linked["review"] == ["curve"]
    linked = run(
        folder,
        "update",
        linked,
        topic="curve",
        summary="verified sample",
        sources=["S/curve.csv"],
    )
    sample = note(key="sample", text="E4", state="confirmed", basis="sheet.csv")
    decision = run(folder, "decide", linked, topic="curve", decisions=[sample])
    run(folder, "begin", decision, topic="curve", goal="draw E4")
    (src / "sheet.csv").write_text("remapped")
    state = run(folder, "resume")
    assert state["state"] == "review"
    assert run(folder, "decisions", topic="curve")["items"] == [
        dict(key="sample", state="review")
    ]
    with pytest.raises(ValueError):
        run(folder, "finish", state, summary="stale mapping", status="done")


def test_corrupt_receipt_blocks_reads_and_writes(study):
    _, folder, initial = study
    saved = run(folder, "decide", initial, topic="curve", decisions=[note()])
    before = (folder / INDEX).read_bytes()
    (folder / saved["receipt"]).write_text("modified")
    with pytest.raises(ValueError, match="归档校验失败"):
        run(folder, "history")
    with pytest.raises(ValueError, match="归档校验失败"):
        run(folder, "begin", saved, topic="curve", goal="draw")
    assert (folder / INDEX).read_bytes() == before
    assert not (folder / "工作区").exists()


@pytest.mark.parametrize("label", ["G*", "temperature > 300K", "X?", "x."])
def test_scientific_topic_does_not_become_path_syntax(study, label):
    _, folder, initial = study
    added = run(folder, "update", initial, topic=label, summary="modulus", sources=[])
    started = run(folder, "begin", added, topic=label, goal="draw modulus")
    receipt = run(folder, "finish", started, status="done", summary="safe")
    assert run(folder, "resume")["topic"] == label
    assert (folder / receipt["receipt"]).is_file()
    assert Path(receipt["receipt"]).parts[1] != label


def test_rebinding_rejects_old_prose_and_legacy_results(study):
    src, folder, initial = study
    links = {"S/curve.csv": {"sample": "A", "specimen": "3", "related": "S/sheet.csv"}}
    linked = run(folder, "link", initial, links=links)
    checked = run(
        folder,
        "update",
        linked,
        topic="curve",
        summary="specimen 3",
        sources=["S/curve.csv"],
    )
    saved = run(folder, "archive", checked, topic="curve", summary="specimen 3")
    same = run(folder, "link", saved, links=links)
    assert same["review"] == []
    (src / "sheet.csv").write_text("corrected")
    state = run(folder, "handoff", topic="curve")
    links["S/curve.csv"]["specimen"] = "8"
    linked = run(folder, "link", state, links=links)
    review = run(folder, "handoff", topic="curve")
    assert (
        review["state"] == "review"
        and "summary" not in review
        and "latest" not in review
    )
    assert run(folder, "handoff", topic="other")["state"] == "ready"
    run(
        folder,
        "update",
        linked,
        topic="curve",
        summary="specimen 8",
        sources=["S/curve.csv"],
    )
    answer = run(folder, "handoff", topic="curve")
    assert (
        answer["state"] == "ready"
        and answer["summary"] == "specimen 8"
        and "latest" not in answer
    )
