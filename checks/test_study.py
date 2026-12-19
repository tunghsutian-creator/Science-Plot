"""Integration tests for workspaces and source identities, independent of the renderer."""

import json
import os
import shutil

import pytest

from sciplot_core.study import handle, INDEX, PAGE, ENTRY


@pytest.fixture
def setup(tmp_path):
    src = tmp_path / "inputs"
    src.mkdir()
    (src / "run.CSV").write_text("a")
    (src / "sheet").write_text("test")
    work = tmp_path / "Study"
    cfg = dict(
        op="init",
        roots={"A": str(src)},
        title="Polymer A/B",
        topics={
            "curve": {"summary": "first", "sources": ["A/run.CSV"]},
            "other": {"summary": "second", "sources": ["A/sheet"]},
        },
        rules=[dict(pattern="a/*.csv", category="measurements", experiment="tensile")],
        links={"A/run.CSV": {"sample": "E4", "related": "A/sheet", "specimen": "3"}},
    )
    return src, work, cfg


def test_handoff_and_edits(setup):
    src, w, cfg = setup
    start = handle(w, cfg)
    assert start["files"] == 2
    result = handle(w, {"op": "handoff", "topic": "curve"})
    assert result["state"] == "ready" and result["summary"] == "first"
    assert "sources" not in result and result["generation"] == start["generation"]
    assert handle(w, dict(op="handoff", topic="curve", sources=True))["sources"][
        "items"
    ] == ["A/run.CSV"]
    assert "AGENTS.md" in (w / PAGE).read_text()
    assert "study" in (w / ENTRY).read_text()
    q = dict(op="find", query="e4 csv", where={"experiment": "tensile"}, path=True)
    assert handle(w, q)["items"][0]["path"] == str(src / "run.CSV")
    just_paths = handle(w, dict(op="find", paths_only=True, query="3号"))
    assert just_paths["items"] == [str(src / "run.CSV")]
    before = (w / INDEX).stat().st_mtime_ns
    assert handle(w, dict(op="sync"))["generation"] == start["generation"]
    assert (w / INDEX).stat().st_mtime_ns == before
    a = src / "run.CSV"
    st = a.stat()
    a.write_text("b")
    os.utime(a, ns=(st.st_atime_ns, st.st_mtime_ns))
    stale = handle(w, {"op": "handoff", "topic": "curve"})
    assert stale["state"] == "review" and "summary" not in stale
    assert handle(w, dict(op="handoff", topic="other"))["state"] == "ready"
    assert handle(w, q)["total"] == 0
    change = dict(
        op="update",
        topic="curve",
        summary="corrected",
        sources=["A/run.CSV"],
        generation=start["generation"],
    )
    with pytest.raises(ValueError, match="generation"):
        handle(w, change)
    with pytest.raises(ValueError, match="Review changed"):
        handle(
            w,
            dict(
                op="archive",
                topic="curve",
                generation=stale["generation"],
                summary="not ok",
            ),
        )
    change["generation"] = stale["generation"]
    verified = handle(w, change)
    assert verified["review"] == [] and verified["links_pending"] == 1
    handle(w, dict(op="link", links=cfg["links"], generation=verified["generation"]))
    assert handle(w, q)["total"] == 1
    assert a.read_text() == "b"


def test_entry_find_paths_within_current_topic(tmp_path):
    source, study = tmp_path / "source", tmp_path / "study"
    source.mkdir()
    for name in ("A.xlsx", "B.xlsx", "C.txt"):
        (source / name).write_text("example")
    handle(
        study,
        dict(
            op="init",
            title="Example",
            roots={"D": str(source)},
            topics={
                "current": dict(summary="current", sources=["D/A.xlsx", "D/C.txt"]),
                "other": dict(summary="other", sources=["D/B.xlsx"]),
            },
        ),
    )
    lines = (study / ENTRY).read_text().splitlines()
    request = next(json.loads(line) for line in lines if '"paths_only"' in line)
    assert request["topic"] == "T" and request["limit"] == 3
    request["topic"] = "current"
    assert handle(study, request)["items"] == [str(source / "A.xlsx")]
    request.update(topic="other", query="B.XLSX")
    assert handle(study, request)["items"] == [str(source / "B.xlsx")]
    request.update(topic="current", query="C.txt")
    assert handle(study, request)["items"] == [str(source / "C.txt")]


def test_tagged_identifiers_are_exact(setup):
    src, w, cfg = setup
    cfg["links"]["A/run.CSV"].update(figure="2b")
    cfg["links"]["A/sheet"] = {"specimen": "13", "figure": "2B", "note": "13号"}
    handle(w, cfg)
    entry = (w / ENTRY).read_text()
    example = next(json.loads(line) for line in entry.splitlines() if '"where"' in line)
    exact = handle(w, example)
    assert [i["key"] for i in exact["items"]] == ["A/run.CSV"]
    assert handle(w, dict(op="find", query="图2B 3号 e4")) == exact
    assert handle(w, dict(op="find", query="3号")) == exact
    assert handle(w, dict(op="find", query="图2"))["total"] == 0
    assert handle(w, dict(op="find", query="图2b"))["total"] == 2


def test_upgrading_generator_refreshes_only_unedited_outputs(setup, monkeypatch):
    import sciplot_core.study as study

    _, w, cfg = setup
    start = handle(w, cfg)
    page = w / PAGE
    original = page.read_text()
    (w / ENTRY).write_text("my notes")
    monkeypatch.setattr(study, "__version__", "new")
    monkeypatch.setattr(study.view, "render", lambda *_: "new template")
    reply = handle(w, dict(op="sync"))
    assert reply["generation"] == start["generation"]
    assert reply["preserved_local_edits"] == [ENTRY]
    assert (w / ENTRY).read_text() == "my notes"
    assert page.read_text() == "new template" != original


def test_changes_and_offline(setup):
    src, w, cfg = setup
    handle(w, cfg)
    (src / "new.csv").write_text("a")
    (src / "sheet").unlink()
    (src / "sym").symlink_to(src / "run.CSV")
    (src / ".ignore").touch()
    t = handle(w, {"op": "sync"})
    assert t["files"] == 2 and t["links_pending"] == 1
    assert t["changes"]["missing"] == t["changes"]["added"] == 1
    # The missing sheet is also the explicit processing table behind the curve.
    assert t["review"] == ["curve", "other"]
    assert handle(w, dict(op="handoff", topic="curve"))["sources"]["items"] == [
        "A/sheet"
    ]
    assert handle(w, dict(op="find", where={"category": "measurements"}))["total"] == 2
    saved = (w / INDEX).read_bytes()
    src.rename(src.with_name("gone"))
    with pytest.raises(ValueError, match="unavailable"):
        handle(w, dict(op="sync"))
    assert (w / INDEX).read_bytes() == saved


def test_existing_and_nested(setup):
    src, w, cfg = setup
    with pytest.raises(ValueError):
        handle(src / "new", cfg)
    with pytest.raises(FileExistsError):
        handle(src, cfg)
    with pytest.raises(ValueError):
        handle(w, {**cfg, "roots": {"A": str(src), "B": str(src)}})
    assert not w.exists()
    with pytest.raises(ValueError):
        handle(
            w,
            {
                **cfg,
                "topics": {"bad": {"summary": "missing", "sources": ["A/../outside"]}},
            },
        )
    assert not w.exists()


def test_publish_failure_no_partial_init(setup, monkeypatch):
    _, w, cfg = setup

    def fail(*_):
        raise OSError("no space")

    monkeypatch.setattr("sciplot_core.study.view.render", fail)
    with pytest.raises(OSError):
        handle(w, cfg)
    assert not w.exists()


def test_archive_and_review(setup):
    src, w, cfg = setup
    a = handle(w, cfg)
    req = {
        "op": "archive",
        "generation": a["generation"],
        "topic": "curve",
        "summary": "approved",
        "next": "repeat",
        "files": [str(src / "sheet")],
    }
    saved = handle(w, req)
    assert saved["archives"] == 1
    with pytest.raises(ValueError):
        handle(w, req)
    state = handle(w, dict(op="handoff", topic="curve"))
    assert (
        state["latest"]["next"] == "repeat"
        and state["generation"] == saved["generation"]
    )
    handle(
        w,
        dict(
            op="update",
            generation=state["generation"],
            topic="curve",
            summary="changed",
            sources=["A/sheet"],
        ),
    )
    assert "latest" not in handle(w, dict(op="handoff", topic="curve"))
    shutil.rmtree((w / saved["receipt"]["path"]).parent)
    with pytest.raises(ValueError, match="missing"):
        handle(w, dict(op="sync"))


def test_no_user_overwrite(setup):
    src, w, cfg = setup
    handle(w, cfg)
    (w / ENTRY).write_text("manual")
    (src / "added").write_text("some")
    assert handle(w, dict(op="sync"))["preserved_local_edits"] == [ENTRY]
    assert (w / ENTRY).read_text() == "manual"
    (w / PAGE).unlink()
    (w / PAGE).symlink_to(src / "sheet")
    with pytest.raises(ValueError):
        handle(w, dict(op="sync"))
    assert (src / "sheet").read_text() == "test"


@pytest.mark.parametrize(
    "request_data",
    [
        {"op": "find", "limit": 0},
        {"op": "find", "offset": True},
        {"op": "find", "limit": 51},
        {"op": "find", "where": {"unknown": "foo"}},
        {"op": "find", "path": "false"},
        {"op": "handoff", "topic": ".."},
        {"op": "sync", "typo": True},
        {"op": "archive", "topic": "x"},
    ],
)
def test_reject_unknown_and_bad_options(setup, request_data):
    _, w, cfg = setup
    handle(w, cfg)
    before = (w / INDEX).read_bytes()
    with pytest.raises((ValueError, KeyError)):
        handle(w, request_data)
    assert (w / INDEX).read_bytes() == before


def test_new_label_and_new_topic(setup):
    src, w, cfg = setup
    handle(w, cfg)
    extra = src / "batch.csv"
    extra.write_text("x")
    start = handle(w, dict(op="sync"))
    row = handle(
        w,
        dict(
            op="link",
            links={"A/batch.csv": {"sample": "L", "condition": "hot"}},
            generation=start["generation"],
        ),
    )
    assert handle(w, dict(op="find", where={"sample": "L"}))["total"] == 1
    done = handle(
        w,
        dict(
            op="update",
            generation=row["generation"],
            topic="batch",
            summary="see test",
            sources=["A/batch.csv"],
        ),
    )
    assert "batch" in done["topics"]
    assert (
        handle(w, dict(op="handoff", topic="batch"))["generation"] == done["generation"]
    )
    found = handle(w, dict(op="find", limit=1))
    assert found["total"] == 3 and len(found["items"]) == 1 and found["offset"] == 1
    assert json.loads((w / INDEX).read_text())["files"]["A/batch.csv"]["sample"] == "L"
