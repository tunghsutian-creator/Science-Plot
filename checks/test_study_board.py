"""Project progress is shared across CLI and loopback, separate from decisions."""

from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from sciplot_core.study import ENTRY, INDEX, PAGE, board, handle, recognize
from test_local_study import call, running


@pytest.fixture
def study(tmp_path):
    folder = tmp_path / "工程"
    topics = {"拉伸": {"summary": "待核"}, "弯曲": {"summary": "已核"}}
    handle(folder, dict(op="init", title="课题", topics=topics))
    return folder


def read(folder):
    return handle(folder, {"op": "board"})


def change(folder, snapshot, action, **params):
    request = dict(op="board", generation=snapshot["generation"], action=action)
    return handle(folder, {**request, **params})


def test_legacy_read_and_decisions_are_independent(study):
    source = study / "收件箱/曲线.csv"
    source.write_text("x,y\n1,2")
    decision = dict(key="拉伸", state="open", text="选择样品", reason="待研究者确认")
    generation = handle(study, {"op": "sync"})["generation"]
    result = handle(
        study,
        dict(op="decide", generation=generation, topic="拉伸", decisions=[decision]),
    )
    receipt = study / result["receipt"]
    before = receipt.read_bytes()
    index = study / INDEX
    raw = index.read_bytes()
    assert "board" not in json.loads(raw)["config"]
    assert '"op":"board"' in (study / ENTRY).read_text()
    initial = read(study)
    assert initial == dict(generation=result["generation"], todos=[], journal="")
    assert index.read_bytes() == raw
    assert "todos" not in handle(study, dict(op="resume"))
    added = change(study, initial, "add", text="整理备选方案", topic="拉伸")
    item = added["todos"][0]
    done = change(study, added, "complete", id=item["id"])
    assert done["todos"] == [dict(item, done=True)]
    assert "todos" not in handle(study, dict(op="resume"))
    assert handle(study, dict(op="decisions", topic="拉伸"))["items"] == [decision]
    assert receipt.read_bytes() == before and source.read_text() == "x,y\n1,2"
    assert read(study) == done
    with pytest.raises(ValueError, match="已完成"):
        change(study, done, "add", text=item["text"], topic=item["topic"])
    again = change(study, done, "reopen", id=item["id"])
    assert again["todos"] == [item] and again["generation"] != added["generation"]
    with pytest.raises(board.Conflict):
        change(study, added, "remove", id=item["id"])
    assert not change(study, again, "remove", id=item["id"])["todos"]


def test_topic_edits_journal_and_short_resume(study):
    state = change(study, read(study), "journal", text="  目标期刊  ")
    assert read(study)["journal"] == "目标期刊"
    for topic in ("", "拉伸", "弯曲", "", "拉伸"):
        text = "准备 " + str(len(state["todos"]))
        state = change(study, state, "add", text=text, topic=topic)
    first = state["todos"][0]
    state = change(study, state, "complete", id=first["id"])
    assert handle(study, {"op": "resume"})["todos"] == state["todos"][1:4]
    assert (
        handle(study, {"op": "resume", "topic": "拉伸"})["todos"]
        == state["todos"][1::3]
    )
    edited = state["todos"][1]
    state = change(study, state, "edit", id=edited["id"], text="整理数据")
    assert state["todos"][1] == dict(edited, text="整理数据")
    state = change(study, state, "edit", id=edited["id"], text="准备 2", topic="")
    assert state["todos"][1]["topic"] == ""
    with pytest.raises(ValueError, match="已存在"):
        change(study, state, "edit", id=edited["id"], text=" 准备  2 ", topic="弯曲")
    cleared = change(study, state, "journal", text="")
    assert cleared["journal"] == "" and cleared["todos"] == state["todos"]


def test_invalid_changes_never_commit(study):
    state = read(study)
    original = (study / INDEX).read_bytes()
    for req in (
        dict(action="add", text=" "),
        dict(action="add", text="不合\n法"),
        dict(action="add", text="x" * 241),
        dict(action="add", text="未知", topic="未建主题"),
        dict(action="add", text="任务", id="assigned"),
        dict(action="journal", text="x" * 161),
        dict(action="journal"),
        dict(action="complete", id="missing"),
        dict(action="remove", text="missing"),
        dict(action="decide"),
        dict(action=[]),
        dict(text="无操作"),
    ):
        with pytest.raises(ValueError):
            handle(study, dict(op="board", generation=state["generation"], **req))
    assert (study / INDEX).read_bytes() == original


def test_concurrent_writes_and_changed_sources(study):
    before = read(study)
    (study / "收件箱/新数据.csv").write_bytes(b"1,2")
    with pytest.raises(board.Conflict):
        change(study, before, "add", text="核对新资料")
    latest = read(study)

    def submit(text):
        try:
            return change(study, latest, "add", text=text)
        except board.Conflict:
            return None

    with ThreadPoolExecutor(2) as pool:
        replies = list(pool.map(submit, ["第一窗口", "第二窗口"]))
    assert replies.count(None) == 1 and read(study) in replies
    assert len(read(study)["todos"]) == 1


def post(server, raw, *, headers=(), length=None, eof=False):
    size = len(raw) if length is None else length
    return call(
        server,
        "board",
        method="POST",
        headers=[
            ("Origin", server.origin),
            ("Content-Type", "application/json; charset=utf-8"),
            ("Content-Length", str(size)),
            *headers,
        ],
        data=raw,
        eof=eof,
    )


def test_loopback_and_cli_share_one_board(study):
    with running(study) as server:
        state = read(study)
        req = dict(generation=state["generation"], action="add", text="准备复核")
        raw = json.dumps(req, ensure_ascii=False).encode()
        status, _, result = post(server, raw)
        assert status == 200 and result == dict(ok=True, **read(study))
        task = result["todos"][0]
        assert task == dict(id=task["id"], text=req["text"], topic="", done=False)
        assert post(server, raw)[0] == 409
        done = change(study, result, "complete", id=task["id"])
        req.update(generation=result["generation"], text="过期的新任务")
        status, _, error = post(server, json.dumps(req).encode())
        assert status == 409 and "刷新" in error["message"] and read(study) == done
        page = call(server)[2]
        assert page == (study / PAGE).read_bytes()
        data = json.loads(page.split(b'id="index">')[1].split(b"</script>")[0])
        assert dict(generation=data["generation"], **data["board"]) == done


def test_loopback_rejects_invalid_input_and_untrusted_pages(study):
    initial = read(study)
    req = dict(generation=initial["generation"], action="add", text="测试")
    raw = json.dumps(req).encode()
    with running(study) as server:
        assert call(server, "board")[0] == 404
        assert call(server, "board", method="POST")[0] == 403
        assert post(server, raw, headers=[("Origin", "null")])[0] == 403
        assert post(server, raw, headers=[("Content-Type", "text/plain")])[0] == 400
        assert post(server, raw, length=8193)[0] == 413
        assert post(server, raw, length=len(raw) + 1, eof=True)[0] == 400
        for invalid in (
            b"[]",
            b"{}",
            b"\xff",
            b'{"action":"add","action":"remove"}',
            json.dumps(dict(req, op="decide")).encode(),
            json.dumps(dict(req, text="")).encode(),
        ):
            assert post(server, invalid)[0] == 400
        (study / PAGE).write_text("自定义页面")
        assert post(server, raw)[0] == 409
        assert read(study) == initial


def test_inbox_hints_only_describe_the_requested_page(study, monkeypatch):
    for number in range(4):
        (study / f"收件箱/{number}.csv").write_text(f"time,value\n1,{number}")
    handle(study, dict(op="sync"))
    before = (study / INDEX).read_bytes()
    calls = []

    def inspect(folder, key, info):
        assert folder == study.resolve() and "sha256" in info
        calls.append(key)
        return {"columns": ["time", "value"]} if len(calls) == 1 else {}

    monkeypatch.setattr(recognize, "inspect", inspect)
    data = handle(study, dict(op="inbox", offset=1, limit=2))
    assert calls == [item["key"] for item in data["items"]]
    assert data["items"][0]["hint"] == {"columns": ["time", "value"]}
    assert "hint" not in data["items"][1]
    assert (study / INDEX).read_bytes() == before
