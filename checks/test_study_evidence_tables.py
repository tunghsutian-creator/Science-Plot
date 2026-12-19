"""A claim can depend on a different topic's registered plotting table."""

import json
from pathlib import Path

import pytest

from sciplot_core.study import PAGE, handle
from test_study_plotdata import FULL, commit, run, start, tables
from test_study_plotdata import study  # noqa: F401


RAW = "收件箱/raw.csv"
NOTES = "收件箱/notes.txt"
CLAIM = "图注依据"
OTHER = "无关主题"
DECISION = dict(key="strength", state="working", text="Use 5c", reason="Checked table")


def _read(root, op, topic=CLAIM, **extra):
    return handle(root, dict(op=op, topic=topic, **extra))


def _update(root, topic=CLAIM, **extra):
    return run(
        root,
        "update",
        topic=topic,
        summary="Evidence",
        sources=[RAW if topic == "拉伸" else NOTES],
        **extra,
    )


@pytest.fixture
def prepared(study):  # noqa: F811
    (study / NOTES).write_text("synthetic")
    start(study)
    commit(study)
    return study, tables(study)[0]["path"]


@pytest.fixture
def linked(prepared):
    root, key = prepared
    # Both topics cite the same note. Only one relies on the plotting table.
    _update(root, OTHER)
    _update(root, table_refs=[key])
    run(root, "begin", topic=CLAIM, goal="Check figure")
    run(root, "finish", status="done", summary="Checked", decisions=[DECISION])
    return root, key


def _current(root):
    resume = handle(root, dict(op="resume"))
    assert resume["topic"] == CLAIM and resume["state"] == "done"
    assert resume["summary"] == "Checked" and resume["decisions"] == [DECISION]
    assert _read(root, "handoff")["state"] == "ready"
    assert _read(root, "decisions")["items"] == [DECISION]


def _review(root):
    for op in ("resume", "handoff"):
        result = _read(root, op)
        assert result["state"] == "review"
        assert not {"summary", "latest", "next", "decisions"}.intersection(result)
    assert _read(root, "decisions")["items"] == [dict(key="strength", state="review")]
    [old] = _read(root, "decisions", history=True)["items"]
    assert old["current_source"] is False and old["text"] == DECISION["text"]
    with pytest.raises(ValueError):
        run(root, "begin", topic=CLAIM, goal="Reuse")
    with pytest.raises(ValueError):
        run(root, "decide", topic=CLAIM, decisions=[DECISION])
    assert _read(root, "handoff", OTHER)["state"] == "ready"


@pytest.mark.parametrize("fault", ["missing", "changed", "upstream"])
def test_loss_and_exact_restoration_of_external_evidence(linked, fault):
    root, key = linked
    _current(root)
    path = root / (RAW if fault == "upstream" else key)
    original = path.read_bytes()
    if fault == "missing":
        path.unlink()
    else:
        # Keep the same filename and byte count to exercise content checks.
        path.write_bytes(
            b"new" if fault == "upstream" else original.replace(b"22", b"27")
        )
    assert handle(root, dict(op="resume"))["state"] == "review"
    _review(root)
    path.write_bytes(original)
    _current(root)
    assert (root / key).read_text() == FULL


def test_new_version_requires_explicit_rebinding_and_fresh_decision(linked):
    root, old = linked
    start(root, FULL.replace("22", "24"))
    commit(root)
    raw = (
        (root / PAGE)
        .read_text()
        .split('<script type="application/json" id="index">', 1)[1]
    )
    assert old in json.JSONDecoder().raw_decode(raw)[0]["topics"][CLAIM]["stale"]
    new = tables(root)[0]["path"]
    assert old != new and (root / old).read_text() == FULL
    _review(root)
    _update(root, table_refs=[new])
    assert _read(root, "handoff")["state"] == "ready"
    assert _read(root, "decisions")["items"] == [dict(key="strength", state="review")]
    run(root, "begin", topic=CLAIM, goal="Recheck changed values")
    assert _read(root, "resume")["state"] == "draft"


def test_omitted_references_survive_update_and_empty_list_removes_them(linked):
    root, key = linked
    _update(root)
    assert _read(root, "handoff")["state"] == "ready"
    (root / key).unlink()
    assert _read(root, "handoff")["state"] == "review"
    _update(root, table_refs=[])
    assert _read(root, "handoff")["state"] == "ready"
    assert _read(root, "handoff", "拉伸")["state"] == "review"
    run(root, "begin", topic=CLAIM, goal="Use notes alone")


@pytest.mark.parametrize("fault", ["unknown", "history", "self", "stale"])
def test_only_current_tables_of_other_topics_can_be_bound(prepared, fault):
    root, key = prepared
    if fault == "unknown":
        key = "绘图数据/loose.csv"
        (root / key).write_text(FULL)
    elif fault == "history":
        start(root, FULL.replace("22", "25"))
        commit(root)
        assert tables(root)[0]["path"] != key
    elif fault == "stale":
        (root / key).write_text("changed")
    topic = "拉伸" if fault == "self" else CLAIM
    before = handle(root, dict(op="resume"))
    with pytest.raises(ValueError):
        _update(root, topic, table_refs=[key])
    assert handle(root, dict(op="resume")) == before
    assert CLAIM not in handle(root, dict(op="handoff"))["topics"]


def test_stale_reference_blocks_finish_without_losing_draft(linked):
    root, key = linked
    started = run(root, "begin", topic=CLAIM, goal="Revise caption")
    draft = Path(started["workdir"]) / "caption.txt"
    draft.write_text("draft")
    (root / key).unlink()
    result = handle(root, dict(op="resume"))
    assert result["state"] == "review" and root / result["draft"] == draft.parent
    with pytest.raises(ValueError):
        run(root, "finish", status="done", summary="Must not publish")
    assert draft.read_text() == "draft"
    (root / key).write_text(FULL)
    assert handle(root, dict(op="resume"))["state"] == "draft"


def test_references_propagate_and_reject_indirect_cycle(linked):
    root, key = linked
    work = run(root, "begin", topic=CLAIM, goal="Derived table")
    (Path(work["workdir"]) / "derived.csv").write_text(FULL.replace("22", "29"))
    spec = dict(file="derived.csv", figure="5e", title="Derived")
    result = run(root, "finish", status="done", summary="Derived", plot_data=[spec])
    derived = result["plot_data"][0]["path"]
    _update(root, OTHER, table_refs=[derived])
    before = _read(root, "handoff", OTHER, sources=True)
    assert before["table_refs"]["items"] == [
        dict(path=derived, receipt=result["receipt"])
    ]
    with pytest.raises(ValueError, match="循环"):
        _update(root, "拉伸", table_refs=[derived])
    assert _read(root, "handoff", OTHER, sources=True) == before
    (root / key).write_text("changed")
    assert _read(root, "handoff", OTHER)["sources"]["items"] == [derived]
    assert _read(root, "handoff", CLAIM)["sources"]["items"] == [key]
    assert tables(root, topic=CLAIM)[0]["outdated"]
    (root / key).write_text(FULL)
    assert _read(root, "handoff", OTHER, sources=True) == before


def test_deduplicated_table_requires_receipt_and_keeps_original_binding(linked):
    root, key = linked
    work = run(root, "begin", topic=OTHER, goal="same file, different provenance")
    (Path(work["workdir"]) / "copy.csv").write_text(FULL)
    result = run(
        root,
        "finish",
        status="done",
        summary="Other",
        plot_data=[dict(file="copy.csv", figure="5d")],
    )
    assert key == result["plot_data"][0]["path"]
    _update(root)
    assert _read(root, "handoff")["state"] == "ready"
    with pytest.raises(ValueError, match="receipt"):
        _update(root, "new", table_refs=[key])
    link = dict(path=key, receipt=result["receipt"])
    _update(root, "new", table_refs=[link])
    (root / RAW).write_text("changed")
    assert _read(root, "handoff")["state"] == "review"
    assert _read(root, "handoff", "new")["state"] == "ready"
