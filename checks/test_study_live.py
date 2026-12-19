"""Live canvas frames over a private, ephemeral loopback session."""

from contextlib import contextmanager
from http.client import HTTPConnection
import json
import subprocess
import sys
from threading import Thread

import pytest

from sciplot_core.study import INDEX, PAGE, handle, local


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "project"
    first = handle(folder, dict(op="init", title="Private project"))
    handle(
        folder,
        dict(
            op="paper",
            generation=first["generation"],
            entries=[
                dict(
                    kind="figure",
                    number="5",
                    title="拉伸",
                    panels=[dict(label="a", text="曲线"), dict(label="b", text="强度")],
                    layout=["ab"],
                ),
                dict(kind="figure", number="S1", title="附图"),
                dict(kind="table", number="2", title="样品"),
            ],
        ),
    )
    return folder


@contextmanager
def running(folder):
    with local._Server(folder) as server:
        thread = Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(timeout=2)
            assert not thread.is_alive()


@contextmanager
def request(server, route="live/5", *, headers=None, method="GET", data=None):
    connection = HTTPConnection(*server.server_address, timeout=4)
    try:
        connection.request(
            method,
            route if route.startswith("/") else server.prefix + route,
            body=data,
            headers=headers or {},
        )
        with connection.getresponse() as response:
            assert "Access-Control-Allow-Origin" not in response.headers
            assert response.headers["Cache-Control"] == "no-store"
            yield response
    finally:
        connection.close()


def next_frame(response):
    assert response.status == 200
    assert response.headers.get_content_type() == "text/event-stream"
    assert "Content-Length" not in response.headers
    line = response.readline()
    assert line.startswith(b"data: ") and response.readline() == b"\n"
    return json.loads(line[len(b"data: ") :])


def test_live_external_writer_and_http_save(project):
    with (
        running(project) as server,
        request(
            server, headers={"Origin": server.origin, "Sec-Fetch-Site": "same-origin"}
        ) as stream,
    ):
        first = next_frame(stream)
        assert set(first) == {
            "title",
            "generation",
            "number",
            "canvas",
            "panels",
            "discussion",
        }
        assert first["discussion"] is None
        assert first["title"] == "拉伸" and first["panels"][1] == dict(
            label="b", text="强度"
        )
        draft = first["canvas"]
        assert not draft.pop("outdated")
        draft["tiles"][0]["w"] = 0.323
        command = [
            sys.executable,
            "-B",
            "-m",
            "sciplot_core.cli",
            "study",
            str(project),
            "--json",
            "--request",
            "-",
        ]
        req = dict(op="canvas", number="5", generation=first["generation"], **draft)
        saved = json.loads(
            subprocess.check_output(command, input=json.dumps(req).encode())
        )
        frame = next_frame(stream)
        assert frame["generation"] == saved["generation"] != first["generation"]
        assert frame["canvas"]["tiles"][0]["w"] == 0.323
        draft["tiles"][1]["x"] = 0.4012345678
        body = json.dumps(
            dict(generation=frame["generation"], number="5", **draft)
        ).encode()
        with request(
            server,
            "canvas",
            method="POST",
            headers={"Content-Type": "application/json", "Origin": server.origin},
            data=body,
        ) as res:
            assert res.status == 200
            web = json.loads(res.read())
        nxt = next_frame(stream)
        assert web["generation"] == nxt["generation"] != frame["generation"]
        assert web["canvas"] == nxt["canvas"]
        assert nxt["canvas"]["tiles"][1]["x"] == 0.4012346
        with request(
            server,
            "canvas",
            method="POST",
            headers={"Content-Type": "application/json", "Origin": server.origin},
            data=body,
        ) as res:
            assert res.status == 409


def test_unmodified_index_is_not_reloaded(project, monkeypatch):
    calls = []
    original = local._index

    def count(path):
        calls.append(path)
        return original(path)

    with running(project) as server:
        monkeypatch.setattr(local, "_index", count)
        monkeypatch.setattr(local, "_LIVE_HEARTBEAT", 0.15)
        with request(server, "live/S1") as stream:
            first = next_frame(stream)
            assert first["panels"] == [dict(label="", text="附图")]
            assert stream.readline() == b": keepalive\n" and stream.readline() == b"\n"
            assert calls == [project.resolve()]


def test_connection_limit_and_disconnect(project, monkeypatch):
    monkeypatch.setattr(local, "_LIVE_LIMIT", 1)
    with running(project) as server:
        with request(server) as stream:
            next_frame(stream)
            with request(server) as refused:
                assert refused.status == 503
        assert server.live_slots.acquire(timeout=2)
        server.live_slots.release()
        with request(server) as stream:
            next_frame(stream)
            server.server_close()
            assert stream.readline() == b""


@pytest.mark.parametrize(
    "route,headers,method,status",
    [
        ("/live/5", {}, "GET", 403),
        ("live/5", {"Host": "unrelated.example"}, "GET", 403),
        ("live/5", {"Origin": "https://unrelated.example"}, "GET", 403),
        ("live/5", {"Sec-Fetch-Site": "cross-site"}, "GET", 403),
        ("live/5", {}, "POST", 403),
        ("live/5?x", {}, "GET", 404),
        ("live/..%2F5", {}, "GET", 404),
        ("live/2", {}, "GET", 400),
        ("live/S7", {}, "GET", 400),
    ],
)
def test_only_current_figure_in_session(project, route, headers, method, status):
    with (
        running(project) as server,
        request(server, route, headers=headers, method=method) as r,
    ):
        assert r.status == status
        assert r.headers.get_content_type() == "application/json"


@pytest.mark.parametrize("replacement", ["directory", "roots", "index", "page"])
def test_stream_stops_on_invalid_study(project, replacement):
    with running(project) as server, request(server) as stream:
        next_frame(stream)
        index = project / INDEX
        if replacement == "directory":
            project.rename(project.with_name("previous"))
            project.mkdir()
        elif replacement == "index":
            index.write_bytes(b"corrupt")
        else:
            data = json.loads(index.read_bytes())
            if replacement == "roots":
                data["config"]["roots"] = {"different": "path"}
            else:
                (project / PAGE).write_text("manually edited")
            index.write_text(json.dumps(data))
        assert stream.readline() == b""
