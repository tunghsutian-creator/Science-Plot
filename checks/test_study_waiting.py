"""CLI waits use isolated studies. No server or real project is involved."""

import fcntl
from io import BytesIO
import json
import os
from types import SimpleNamespace

import pytest

from sciplot_core.cli import entrypoint
from sciplot_core.study import INDEX, handle, inventory, local, waiting

QUERY = dict(op="discuss", number="5", wait=1)


@pytest.fixture
def folder(tmp_path):
    p = tmp_path / "课题"
    first = handle(p, dict(op="init", title="画布"))
    entries = [
        dict(
            kind="figure", number=n, title="测试", panels=[dict(label="a", text="曲线")]
        )
        for n in ("5", "S2")
    ]
    handle(p, dict(op="paper", entries=entries, generation=first["generation"]))
    return p


def change(p, number="5", action="ask", **fields):
    if action == "ask":
        fields.update(labels=["a"], text="图例放哪里？")
    generation = local._index(p)["generation"]
    return handle(
        p,
        dict(
            op="discuss", number=number, action=action, generation=generation, **fields
        ),
    )


def cli(p, request, capsys, monkeypatch):
    stream = BytesIO(json.dumps(request).encode())
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=stream))
    status = entrypoint.main(["study", str(p), "--json", "--request", "-"])
    return status, json.loads(capsys.readouterr().out)


def test_cli_returns_the_exact_query_and_no_rewrite(folder, capsys, monkeypatch):
    change(folder)
    before = local._stamp(folder / INDEX)
    monkeypatch.setattr(waiting, "sleep", lambda _: pytest.fail("already pending"))
    expected = cli(folder, dict(op="discuss", number="5"), capsys, monkeypatch)
    actual = cli(folder, dict(QUERY, wait=120), capsys, monkeypatch)
    assert actual == expected
    assert actual[0] == 0 and actual[1]["discussion"]["status"] == "pending"
    assert local._stamp(folder / INDEX) == before


def test_timeout_only_checks_index_changes(folder, capsys, monkeypatch):
    change(folder)
    before = {f: local._stamp(f) for f in folder.iterdir()}
    reads = []
    read = local._index

    def count(p):
        reads.append(p)
        return read(p)

    monkeypatch.setattr(local, "_index", count)
    monkeypatch.setattr(inventory, "scan", lambda *_: pytest.fail("rescanned sources"))
    clock = [0]
    monkeypatch.setattr(waiting, "monotonic", lambda: clock[0])

    def tick(seconds):
        assert 0 < seconds <= 1
        clock[0] += seconds

    monkeypatch.setattr(waiting, "sleep", tick)
    assert cli(folder, dict(QUERY, number="s2"), capsys, monkeypatch) == (
        0,
        dict(ok=True, number="S2", waiting=False, timeout=True),
    )
    assert reads == [folder] and clock == [1]
    assert before == {f: local._stamp(f) for f in folder.iterdir()}


def test_writer_can_post_while_waiter_sleeps(folder, monkeypatch):
    def post(_):
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
        change(folder)

    monkeypatch.setattr(waiting, "sleep", post)
    result = waiting.wait_for_discussion(folder, QUERY)
    assert result == handle(folder, dict(op="discuss", number="5"))
    assert result["selected"] == {"a": "曲线"}


def test_retracted_question_replaced_during_final_check(folder, monkeypatch):
    old = change(folder)["discussion"]["id"]
    ids = []

    def race(p, req):
        ids.append(req["id"])
        if len(ids) == 1:
            change(p, action="dismiss", id=old)
            change(p)
        return handle(p, req)

    monkeypatch.setattr(waiting, "handle", race)
    result = waiting.wait_for_discussion(folder, QUERY)
    assert ids == [old, result["discussion"]["id"]] and ids[1] != old


@pytest.mark.parametrize("state", ["stale", "answered"])
def test_only_replyable_questions_wake_reader(folder, monkeypatch, state):
    question = change(folder)
    if state == "answered":
        change(folder, action="reply", id=question["discussion"]["id"], text="右侧")
    else:
        handle(
            folder,
            dict(
                op="canvas",
                number="5",
                generation=question["generation"],
                moves=[dict(label="a", w=0.5)],
            ),
        )
    monkeypatch.setattr(waiting, "monotonic", iter([0, 1]).__next__)
    assert waiting.wait_for_discussion(folder, QUERY)["timeout"]


@pytest.mark.parametrize(
    "fields",
    [
        dict(op="sync"),
        dict(action="ask"),
        dict(generation="G"),
        dict(text="x"),
        dict(other=1),
        dict(number="0"),
        dict(number="5a"),
        dict(number=5),
        dict(wait=True),
        dict(wait=1.0),
        dict(wait="1"),
        dict(wait=None),
        dict(wait=0),
        dict(wait=121),
    ],
)
def test_invalid_wait_rejected_before_opening(tmp_path, fields, monkeypatch, capsys):
    status, result = cli(tmp_path / "absent", QUERY | fields, capsys, monkeypatch)
    assert status == 1 and result["reason_code"] == "invalid_request"


def test_rejects_unknown_figure_and_replaced_index(folder, monkeypatch):
    with pytest.raises(ValueError, match="建立"):
        waiting.wait_for_discussion(folder, dict(QUERY, number="6"))
    index = folder / INDEX

    def redirect(_):
        moved = index.rename(folder / "outside")
        index.symlink_to(moved)

    monkeypatch.setattr(waiting, "sleep", redirect)
    with pytest.raises((ValueError, OSError)):
        waiting.wait_for_discussion(folder, QUERY)
