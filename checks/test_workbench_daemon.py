"""Exercise only isolated, synthetic studies. No desktop browser or installed server."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import errno
import json
from pathlib import Path
import socket
import subprocess
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from sciplot_core import __version__
from sciplot_core.study import Study, handle, mcp, recent
from test_workbench_3_0 import CLI

pytestmark = pytest.mark.usefixtures("study_home")


def create(path):
    Study(path).init()
    (path / "prepared/example.csv").write_text("X,Y\n1,1\n2,2\n3,5\n")
    return dict(
        kind="create",
        figures=[
            dict(
                name="Fig1a",
                panel_size="60x55",
                rule_id="composite_plot",
                source="prepared/example.csv",
                x="X",
                y="Y",
                layers=[dict(type="line")],
            )
        ],
    )


def cli(*args):
    return json.loads(subprocess.check_output([CLI, "serve", *args, "--json"], timeout=20))


def api(info, route, body=None, token=None, **headers):
    connection = HTTPConnection("127.0.0.1", info["port"], timeout=5)
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        connection.request(
            "POST" if body is not None else "GET",
            "/api/" + route,
            json.dumps(body) if body is not None else None,
            {"Content-Type": "application/json", **headers},
        )
        response = connection.getresponse()
        return response.status, json.load(response) if response.status == 200 else None
    finally:
        connection.close()


@pytest.fixture
def isolated(persistent_papers, monkeypatch):
    from sciplot_core.study import daemon

    monkeypatch.delenv("SCIPLOT_NO_DAEMON", raising=False)
    monkeypatch.setenv("SCIPLOT_NO_BROWSER", "1")
    try:
        yield daemon
    finally:
        daemon.stop()
        assert not (Path.home() / ".sciplot/workbench.json").exists()


def test_detached_singleton_and_focus(tmp_path, isolated, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b & β"
    create(a)
    request = create(b)
    monkeypatch.setenv("SCIPLOT_NO_DAEMON", "1")
    key = handle(b, dict(op="propose", **request))["proposal_id"]
    monkeypatch.delenv("SCIPLOT_NO_DAEMON")
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        port = occupied.getsockname()[1]
        with ThreadPoolExecutor(3) as pool:
            jobs = list(
                pool.map(lambda _: cli(a, "--daemon", "--port", str(port), "--no-open"), range(3))
            )
        assert len({j["pid"] for j in jobs}) == 1
        # Concurrent Chromium/tests may also own adjacent ephemeral ports.
        assert urlsplit(jobs[0]["url"]).port > port
    state = Path.home() / ".sciplot/workbench.json"
    info = json.loads(state.read_bytes())
    assert state.stat().st_mode & 0o777 == 0o600
    assert {"pid", "url", "port", "host", "started_at", "token"} <= info.keys()
    assert info["host"] == "127.0.0.1" and len(info["token"]) >= 32
    status = cli("--status")
    assert status["running"] and status["pid"] == info["pid"] and "token" not in status
    assert api(info, "health") == (
        200,
        dict(ok=True, active_paper=str(a), version=__version__, pid=info["pid"], url=info["url"]),
    )
    body = dict(paper=str(b), proposal_id=key, panel="Fig1a")
    token = info["token"]
    for bad in (None, "wrong"):
        assert api(info, "focus", body, bad)[0] == 403
        assert api(info, "stop", {}, bad)[0] == 403
    assert api(info, "focus", body, token, Origin="https://invalid.example")[0] == 403
    other = tmp_path / "unlisted"
    with monkeypatch.context() as local:
        local.setenv("SCIPLOT_NO_RECENT", "1")
        create(other)
    for invalid in (
        dict(paper=str(other)),
        dict(paper="../b"),
        dict(body, panel="unknown"),
        dict(body, proposal_id="bad"),
    ):
        assert api(info, "focus", invalid, token)[0] == 400
    old = api(info, "state")[1]["study_epoch"]
    assert api(info, "health")[1]["active_paper"] == str(a)
    stream = HTTPConnection(info["host"], info["port"], timeout=5)
    stream.request("GET", "/api/events")
    events = stream.getresponse()
    try:
        assert events.readline() == b"data: ready\n"
        events.readline()
        assert api(info, "focus", body, token)[0] == 200
        assert events.readline() == b"data: switched\n"
        current = api(info, "state")[1]
        assert current["study_epoch"] != old and current["focus"]["proposal_id"] == key
        assert current["focus"]["panel"] == "Fig1a"
        assert (
            api(info, "context", dict(study_epoch=old, selected_group="SI"), Origin=info["url"])[0]
            == 409
        )
        assert cli("--status")["active_paper"] == str(b)
        assert cli("--stop")["running"] is False
    finally:
        events.close()
        stream.close()
    assert not state.exists() and not cli("--status")["running"]
    assert not cli("--stop")["running"]
    # A stale receipt must never turn status/stop into a request to an unrelated listener.
    with socket.socket() as stranger:
        stranger.bind(("127.0.0.1", 0))
        stranger.listen()
        stranger.setblocking(False)
        info["port"] = stranger.getsockname()[1]
        info["url"] = f"http://127.0.0.1:{info['port']}"
        state.write_text(json.dumps(info))
        assert not cli("--status")["running"]
        with pytest.raises(BlockingIOError):
            stranger.accept()
    assert token not in state.with_suffix(".log").read_text()


def test_auto_cli_mcp_browser_and_upgrade(tmp_path, isolated, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b & β"
    body = create(a)
    create(b)
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url) or True)
    monkeypatch.delenv("SCIPLOT_NO_BROWSER")
    original = isolated.ensure_running
    monkeypatch.setattr(
        isolated, "ensure_running", lambda *args, **kw: original(*args, port=0, **kw)
    )
    reply = mcp.call(a, None, dict(name="sciplot_study_propose", arguments=body))
    assert not reply["isError"] and all(item["type"] != "image" for item in reply["content"])
    first = reply["structuredContent"]
    assert first["workbench_opened"] and first["status"] == "pending"
    assert len(opened) == 1
    first_url = urlsplit(opened[0])
    assert first_url.hostname == "127.0.0.1"
    assert parse_qs(first_url.query) == dict(
        paper=[str(a)], proposal=[first["proposal_id"]], panel=["Fig1a"]
    )
    second = mcp.call(
        a, None, dict(name="sciplot_study_propose", arguments=dict(**body, title="Second"))
    )
    assert not second["isError"] and len(opened) == 1
    saved = cli("--status")
    assert saved["running"]
    result = mcp.call(b, None, dict(name="sciplot_open_workbench", arguments={}))
    assert not result["isError"] and len(opened) == 2
    assert parse_qs(urlsplit(opened[-1]).query)["paper"] == [str(b)]
    assert cli("--status")["active_paper"] == str(b)
    handle(b, dict(op="propose", **body))
    assert len(opened) == 3
    monkeypatch.setenv("SCIPLOT_NO_BROWSER", "1")
    handle(a, dict(op="open_workbench"))
    assert len(opened) == 3 and cli("--status")["pid"] == saved["pid"]
    with monkeypatch.context() as upgrade:
        upgrade.setattr(isolated, "__version__", f"{int(__version__.split('.')[0]) + 1}.0.0")
        replacement = isolated.ensure_running(a)
        assert replacement["pid"] != saved["pid"] and replacement["started"]
    assert cli("--status")["pid"] == replacement["pid"]


def test_silent_and_failed_wake(tmp_path, monkeypatch):
    from sciplot_core.study import daemon

    body = create(tmp_path)
    calls = []

    def fail(*args, **kw):
        calls.append(args)
        raise OSError("offline")

    monkeypatch.setattr(daemon, "ensure_running", fail)
    monkeypatch.setattr("webbrowser.open", lambda *_: pytest.fail("unexpected browser"))
    monkeypatch.delenv("SCIPLOT_NO_DAEMON", raising=False)
    handle(tmp_path, dict(op="open_workbench"))
    monkeypatch.setattr(recent, "temporary", lambda path: False)
    monkeypatch.setenv("SCIPLOT_NO_DAEMON", "1")
    handle(tmp_path, dict(op="propose", **body))
    assert calls == [] and not (Path.home() / ".sciplot").exists()
    monkeypatch.delenv("SCIPLOT_NO_DAEMON")
    with pytest.raises(ValueError):
        handle(tmp_path, dict(op="propose", kind="unknown"))
    assert calls == []
    result = handle(tmp_path, dict(op="propose", **body))
    assert result["status"] == "pending" and len(calls) == 1
    assert "workbench_error" in result


def test_default_port_order(tmp_path, monkeypatch):
    from sciplot_core.study.server import Sidecar

    create(tmp_path)
    attempts = []
    original = ThreadingHTTPServer.server_bind

    def bind(server):
        attempts.append(server.server_address)
        if len(attempts) < 3:
            raise OSError(errno.EADDRINUSE, "busy")
        server.server_address = ("127.0.0.1", 0)
        original(server)

    monkeypatch.setattr(ThreadingHTTPServer, "server_bind", bind)
    with Sidecar(tmp_path, 47120):
        assert attempts == [("127.0.0.1", port) for port in (47120, 47121, 47122)]


def test_idle_deadline(tmp_path, isolated, monkeypatch):
    from sciplot_core.study.server import Sidecar

    create(tmp_path)
    with Sidecar(tmp_path, token="secret") as server:
        assert server.idle_seconds == 12 * 60 * 60
        down = []
        monkeypatch.setattr(server, "shutdown", lambda: down.append(True))
        server.last_request = time.monotonic() - server.idle_seconds - 1
        server.service_actions()
        for _ in range(100):
            if down:
                break
            time.sleep(0.01)
        assert down
