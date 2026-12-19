"""Temporary local sessions only: preview is read-only; accepting is atomic."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from threading import Barrier

import pytest

from sciplot_core.study import handle
from test_study_live import next_frame, request, running


@pytest.fixture
def study(tmp_path):
    folder = tmp_path / "test"
    first = handle(folder, dict(op="init", title="Layout"))
    saved = handle(
        folder,
        dict(
            op="paper",
            generation=first["generation"],
            entries=[
                dict(
                    kind="figure",
                    number="5",
                    title="Test",
                    layout=["de"],
                    panels=[
                        dict(label="d", text="Left"),
                        dict(label="e", text="Right"),
                    ],
                ),
            ],
        ),
    )
    payload = dict(
        action="preview",
        number="5",
        generation=saved["generation"],
        labels=["d", "e"],
        moves=[dict(label="d", x=0.5), dict(label="e", x=0)],
    )
    with running(folder) as server:
        yield folder, server, payload


def fingerprint(folder):
    return {
        str(f.relative_to(folder)): (
            f.stat().st_ino,
            f.stat().st_mtime_ns,
            sha256(f.read_bytes()).digest(),
        )
        for f in folder.rglob("*")
        if f.is_file()
    }


def post(server, payload, route="selection", **headers):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    headers = {"Origin": server.origin, "Content-Type": "application/json", **headers}
    with request(server, route, method="POST", headers=headers, data=data) as res:
        assert res.headers.get_content_type() == "application/json"
        body = json.loads(res.read())
        assert body["ok"] is (res.status == 200)
        return res.status, body


def test_preview_changes_no_files_and_only_accept_publishes(study):
    folder, server, payload = study
    before = fingerprint(folder)
    with request(server, "live/5") as stream:
        initial = next_frame(stream)
        assert [t["x"] for t in initial["canvas"]["tiles"]] == [0, 0.5]
        status, preview = post(server, payload)
        assert status == 200
        assert preview == dict(
            ok=True,
            number="5",
            generation=initial["generation"],
            moves=payload["moves"],
        )
        assert fingerprint(folder) == before
        accept = payload | dict(action="accept", moves=preview["moves"])
        status, saved = post(server, accept)
        assert status == 200
        assert saved.keys() == {"ok", "number", "generation", "canvas", "discussion"}
        assert saved["number"] == "5" and saved["generation"] != initial["generation"]
        assert saved["discussion"] is None
        assert [t["x"] for t in saved["canvas"]["tiles"]] == [0.5, 0]
        frame = next_frame(stream)
        for key in ("number", "generation", "canvas", "discussion"):
            assert frame[key] == saved[key]
    assert (
        handle(folder, dict(op="canvas", number="5"))["tiles"]
        == saved["canvas"]["tiles"]
    )


def test_only_one_window_can_accept_the_same_revision(study):
    folder, server, payload = study
    assert post(server, payload)[0] == 200
    gate = Barrier(2)

    def save():
        gate.wait(timeout=4)
        return post(server, payload | dict(action="accept"))[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(save) for _ in range(2)]
        assert sorted(result.result(timeout=6) for result in results) == [200, 409]
    after = fingerprint(folder)
    assert post(server, payload)[0] == 409
    assert fingerprint(folder) == after


@pytest.mark.parametrize("action", ["preview", "accept"])
def test_selection_is_scoped_and_never_accepts_other_operations(study, action):
    folder, server, payload = study
    payload = payload | dict(action=action)
    before = fingerprint(folder)
    for extra in (
        dict(reply="reply"),
        dict(text="message"),
        dict(op="canvas"),
        dict(id="unrelated"),
        dict(tiles=[]),
        dict(browser=True),
        dict(action="reply"),
        dict(action="ask"),
        dict(action=["preview"]),
        dict(labels=["d"]),
        dict(labels=[]),
        dict(labels=["d", "d"]),
        dict(moves=[dict(label="d", x=0.25)]),
        dict(moves=[dict(label="d", x=0, asset="other.png")]),
        dict(moves=[dict(label="d", x=2)]),
    ):
        assert post(server, payload | extra)[0] == 400
    for field in payload:
        assert post(server, {k: v for k, v in payload.items() if k != field})[0] == 400
    for malformed in ([], None, b'{"action":"preview","action":"accept"}'):
        assert post(server, malformed)[0] == 400
    assert fingerprint(folder) == before


def test_private_session_and_body_limits(study):
    folder, server, payload = study
    before = fingerprint(folder)
    with request(server, "selection") as response:
        assert response.status == 404
    assert post(server, payload, "/selection")[0] == 403
    assert post(server, payload, Origin="https://another.example")[0] == 403
    assert post(server, payload, Host="another.example")[0] == 403
    assert post(server, payload, **{"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert post(server, payload, **{"Content-Type": "text/plain"})[0] == 400
    assert post(server, b"x" * 8193)[0] == 413
    assert fingerprint(folder) == before


def test_no_silent_rebase_onto_a_new_layout(study):
    folder, server, payload = study
    status, result = post(server, payload)
    assert status == 200
    updated = handle(
        folder,
        dict(
            op="canvas",
            generation=result["generation"],
            number="5",
            moves=[dict(label="d", w=0.45)],
        ),
    )
    before = fingerprint(folder)
    assert post(server, payload | dict(action="accept"))[0] == 409
    assert fingerprint(folder) == before
    actual = handle(folder, dict(op="canvas", number="5"))
    assert actual["generation"] == updated["generation"]
    assert actual["tiles"][0]["x"] == 0 and actual["tiles"][0]["w"] == 0.45


def test_selection_does_not_override_a_pending_discussion(study):
    folder, server, payload = study
    opened = handle(
        folder,
        dict(
            op="discuss",
            action="ask",
            number="5",
            generation=payload["generation"],
            labels=["d"],
            text="这个位置合适吗？",
        ),
    )
    before = fingerprint(folder)
    for action in ("preview", "accept"):
        assert (
            post(
                server, payload | dict(action=action, generation=opened["generation"])
            )[0]
            == 409
        )
    assert fingerprint(folder) == before
