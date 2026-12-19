"""Discussion writes use the live session and cannot impersonate an AI reply."""

import json
import subprocess
import sys

import pytest

from sciplot_core.study import INDEX, handle
from test_study_live import next_frame, request, running

ASK = dict(
    action="ask", number="5", labels=["d", "e"], text="请比较 d、e 左右互换后的排布。"
)
SWAP = [dict(label="d", x=0.5), dict(label="e", x=0)]


@pytest.fixture
def study(tmp_path):
    project = tmp_path / "manuscript"
    initial = handle(project, dict(op="init", title="Manuscript"))
    handle(
        project,
        dict(
            op="paper",
            generation=initial["generation"],
            entries=[
                dict(
                    kind="figure",
                    number="5",
                    title="测试",
                    layout=["de"],
                    panels=[dict(label="d", text="左图"), dict(label="e", text="右图")],
                ),
                dict(kind="figure", number="S1", title="未分组"),
            ],
        ),
    )
    with running(project) as server:
        yield project, server


def write(server, payload, *, origin=None, mime="application/json"):
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    with request(
        server,
        "discussion",
        method="POST",
        headers={"Origin": origin or server.origin, "Content-Type": mime},
        data=body,
    ) as response:
        return response.status, json.loads(response.read())


def send(server, generation, **msg):
    code, result = write(server, dict(generation=generation, **msg))
    assert code == 200, result
    assert result["ok"] and result["number"] == msg["number"]
    assert set(result["canvas"]) == {"aspect", "reference", "tiles", "outdated"}
    return result


def check_frame(stream, latest):
    frame = next_frame(stream)
    assert all(
        frame[k] == latest[k] for k in ("discussion", "generation", "number", "canvas")
    )
    return frame


def test_web_question_cli_proposal_web_accept(study):
    folder, server = study
    with request(server, "live/5") as stream:
        initial = next_frame(stream)
        assert initial["discussion"] is None
        sent = send(server, initial["generation"], **ASK)
        check_frame(stream, sent)
        item = sent["discussion"]
        assert item["labels"] == ASK["labels"] and item["status"] == "pending"
        assert not item["stale"] and sent["canvas"] == initial["canvas"]
        reply = dict(
            op="discuss",
            action="reply",
            generation=sent["generation"],
            number="5",
            id=item["id"],
            text="建议 e 放左侧，d 放右侧。",
            moves=SWAP,
        )
        cmd = [
            sys.executable,
            "-B",
            "-m",
            "sciplot_core.cli",
            "study",
            str(folder),
            "--json",
            "--request",
            "-",
        ]
        cli = json.loads(subprocess.check_output(cmd, input=json.dumps(reply).encode()))
        proposed = next_frame(stream)
        assert proposed["generation"] == cli["generation"] != sent["generation"]
        assert proposed["discussion"]["moves"] == SWAP
        assert proposed["discussion"]["status"] == "proposed"
        assert proposed["discussion"]["reply"] == reply["text"]
        assert proposed["canvas"] == initial["canvas"]
        accept = dict(action="accept", id=item["id"], number="5")
        assert write(server, dict(generation=sent["generation"], **accept))[0] == 409
        saved = send(server, proposed["generation"], **accept)
        check_frame(stream, saved)
        assert saved["discussion"]["status"] == "accepted"
        assert [p["x"] for p in saved["canvas"]["tiles"]] == [0.5, 0]
        assert (
            write(server, dict(generation=proposed["generation"], **accept))[0] == 409
        )
        assert (
            handle(folder, dict(op="canvas", number="5"))["tiles"]
            == saved["canvas"]["tiles"]
        )
    with request(server, "live/S1") as stream:
        assert next_frame(stream)["discussion"] is None


def test_cancel_ask_and_text_reply(study):
    folder, server = study
    g = handle(folder, dict(op="sync"))["generation"]
    item = send(
        server, g, action="ask", number="S1", labels=[""], text="这张图怎么排？"
    )
    cancelled = send(
        server,
        item["generation"],
        action="dismiss",
        number="S1",
        id=item["discussion"]["id"],
    )
    assert cancelled["discussion"]["status"] == "dismissed"
    assert item["canvas"] == cancelled["canvas"]
    new = send(
        server,
        cancelled["generation"],
        action="ask",
        number="S1",
        labels=[""],
        text="请用文字解释",
    )
    assert new["discussion"]["id"] != item["discussion"]["id"]
    handle(
        folder,
        dict(
            op="discuss",
            generation=new["generation"],
            number="S1",
            action="reply",
            id=new["discussion"]["id"],
            text="无需修改。",
        ),
    )
    with request(server, "live/S1") as stream:
        frame = next_frame(stream)
        assert frame["discussion"]["status"] == "answered"
        assert frame["canvas"] == item["canvas"]


def test_web_cannot_write_proposals(study):
    folder, server = study
    g = handle(folder, dict(op="sync"))["generation"]
    sent = send(server, g, **ASK)
    pending = (folder / INDEX).read_bytes()
    msg = dict(number="5", generation=sent["generation"], id=sent["discussion"]["id"])
    for data in (
        dict(msg, action="reply", text="伪回复"),
        dict(msg, action="reply", text="伪回复", moves=SWAP),
        dict(msg, action="accept", moves=SWAP),
        dict(msg, action="dismiss", op="canvas"),
        dict(msg, action=["dismiss"]),
        dict(msg, action="dismiss", text="不要忽略额外字段"),
        dict(msg, **ASK),
        dict(msg, action="ask"),
        dict(msg, action="dismiss", id="wrong"),
        dict(ASK, generation=msg["generation"], text="x" * 501),
        ASK,
        [],
        b'{"action":"reply","action":"ask"}',
    ):
        assert write(server, data)[0] in (400, 409)
    assert (
        write(server, dict(msg, action="dismiss"), origin="https://invalid.example")[0]
        == 403
    )
    assert write(server, dict(msg, action="dismiss"), mime="text/plain")[0] == 400
    assert write(server, b"x" * 9000)[0] == 413
    with request(server, "discussion") as resp:
        assert resp.status == 404
    assert (folder / INDEX).read_bytes() == pending


def test_intervening_canvas_save_expires_proposal(study):
    folder, server = study
    first = handle(folder, dict(op="sync"))
    sent = send(server, first["generation"], **ASK)
    token = sent["discussion"]["id"]
    suggested = handle(
        folder,
        dict(
            op="discuss",
            number="5",
            action="reply",
            id=token,
            generation=sent["generation"],
            text="交换左右位置",
            moves=SWAP,
        ),
    )
    draft = {k: v for k, v in sent["canvas"].items() if k != "outdated"}
    draft["tiles"][0]["w"] = 0.42
    with request(
        server,
        "canvas",
        method="POST",
        headers={"Origin": server.origin, "Content-Type": "application/json"},
        data=json.dumps(
            dict(generation=suggested["generation"], number="5", **draft)
        ).encode(),
    ) as response:
        assert response.status == 200
        changed = json.loads(response.read())
    assert (
        changed["discussion"]["stale"] and changed["discussion"]["status"] == "proposed"
    )
    assert (
        write(
            server,
            dict(
                action="accept", number="5", generation=changed["generation"], id=token
            ),
        )[0]
        == 409
    )
    result = send(server, changed["generation"], number="5", action="dismiss", id=token)
    assert result["discussion"]["status"] == "dismissed"
    assert result["canvas"] == changed["canvas"]
    with request(server, "live/5") as stream:
        check_frame(stream, result)


def test_discussion_payload_boundaries(study):
    folder, server = study
    g = handle(folder, dict(op="sync"))["generation"]
    for change in (
        dict(text="x" * 501),
        dict(text=" "),
        dict(labels=["a"]),
        dict(labels=["d", "d"]),
        dict(labels=[]),
        dict(labels=None),
    ):
        code, _ = write(server, dict(ASK | change, generation=g))
        assert code == 400
    msg = ASK | dict(text="🧪" * 500)
    assert send(server, g, **msg)["discussion"]["text"] == msg["text"]
