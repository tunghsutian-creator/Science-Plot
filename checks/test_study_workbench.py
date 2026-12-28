"""Study switching and local-only API boundaries."""

from contextlib import contextmanager
import json
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from sciplot_core.study import Study, recent
from sciplot_core.study.server import Sidecar

pytestmark = pytest.mark.usefixtures("study_home")


@contextmanager
def running(path):
    with Sidecar(path) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def request(server, route, data=None, origin=True):
    headers = {"Content-Type": "application/json"}
    if origin:
        headers["Origin"] = server.url
    return urlopen(
        Request(
            server.url + "/api/" + route,
            data=json.dumps({"study_epoch": server.study_epoch, **data}).encode()
            if data is not None
            else None,
            headers=headers,
        ),
        timeout=6,
    )


def test_recent_order_limit_and_pruning(tmp_path, persistent_papers):
    with pytest.raises(ValueError):
        recent.latest()
    for i in range(11):
        Study(tmp_path / str(i)).init(str(i))
    assert [r["title"] for r in recent.papers()] == [str(i) for i in range(10, 0, -1)]
    (tmp_path / "10").rename(tmp_path / "away")
    assert recent.latest() == str(tmp_path / "9")
    Study(tmp_path / "7").init()
    assert recent.latest() == str(tmp_path / "7")
    assert len(recent.papers()) == 9


def test_switch_stream_epoch_and_port(persistent_papers, tmp_path):
    a = Study(tmp_path / "a")
    b = Study(tmp_path / "b")
    a.init()
    b.init()
    with running(a.root) as server, Sidecar(b.root, server.server_port) as fallback:
        assert server.server_port != fallback.server_port
        first = server.study_epoch
        with request(server, "events") as events:
            assert events.readline() == b"data: ready\n"
            events.readline()
            with pytest.raises(HTTPError) as denied:
                request(server, "switch", dict(path=str(b.root)), False)
            assert denied.value.code == 403
            for invalid in ["relative", str(tmp_path)]:
                with pytest.raises(HTTPError):
                    request(server, "switch", dict(path=invalid))
            assert server.study_epoch == first and server.study.root == a.root
            assert (
                json.load(request(server, "switch", dict(path=str(b.root))))["study_epoch"] != first
            )
            assert events.readline() == b"data: switched\n"
            events.readline()
            assert events.readline() == b"data: ready\n"
            events.readline()
            with pytest.raises(HTTPError) as stale:
                request(server, "context", dict(study_epoch=first, selected_group="stale"))
            assert stale.value.code == 409
            assert json.load(request(server, "state"))["title"] == "b"
            b.focus(dict(selected_group="SI"))
            assert events.readline() == b"data: change\n"
            assert json.load(request(server, "recent"))["recent"][0]["path"] == str(b.root)


def test_reveal_requires_local_origin_and_real_directories(tmp_path, monkeypatch):
    study = Study(tmp_path / "paper")
    study.init()
    opened = []
    with running(study.root) as server:
        monkeypatch.setattr("subprocess.run", lambda cmd, check: opened.append(cmd))
        for target in ("figures", "delivery"):
            request(server, "reveal", dict(target=target))
        assert opened == [
            ["/usr/bin/open", str(study.root / name)] for name in ("figures", "delivery")
        ]
        (study.root / "exports/submission").mkdir(parents=True)
        (study.root / "exports/Project.zip").touch()
        for target in ("submission", "archive"):
            with pytest.raises(HTTPError):
                request(server, "reveal", dict(target=target))
        with pytest.raises(HTTPError) as denied:
            request(server, "reveal", dict(target="delivery"), False)
        assert denied.value.code == 403
        (study.root / "delivery/figures").symlink_to(tmp_path)
        for target in ("raw", "../figures", str(study.root / "figures"), "delivery/figures"):
            with pytest.raises(HTTPError):
                request(server, "reveal", dict(target=target))
        assert len(opened) == 2


def test_mcp_streamable(persistent_papers, tmp_path):
    w = Study(tmp_path / "sample")
    w.init()
    with running(w.root) as server:

        def post(msg, origin=server.url):
            return urlopen(
                Request(
                    server.url + "/mcp",
                    data=json.dumps(dict(jsonrpc="2.0", **msg)).encode(),
                    headers={
                        "Content-Type": "application/json",
                        "Origin": origin,
                        "Accept": "application/json, text/event-stream",
                    },
                ),
                timeout=5,
            )

        with pytest.raises(HTTPError) as ex:
            post(dict(method="ping", id=1), "http://outside.test")
        assert ex.value.code == 403
        assert post(dict(method="notifications/initialized")).status == 202

        def call(name, **args):
            result = json.load(
                post(
                    dict(
                        method="tools/call",
                        id=2,
                        params=dict(name="sciplot_" + name, arguments=args),
                    )
                )
            )["result"]
            assert not result["isError"]
            body = json.loads(result["content"][0]["text"])
            if args.get("rule_id"):
                assert body["rules"][0]["contract"]
            if name == "study_brief":
                assert "generation" in body
            return result["structuredContent"]

        assert call("study_list")["papers"][0]["title"] == "sample"
        assert "grid" in call("study_brief", scope="full", paper="sample")
        assert "grid" not in call("study_brief")
        assert len(call("rules_catalog", rule_id="tensile_curve")["rules"]) == 1
        assert len(call("rules_catalog", query="tensile")["rules"]) > 1
        assert not call("rules_catalog", category="unknown")["rules"]


def test_app_contract():
    from sciplot_core.study import mcp

    tools = {t["name"]: t for t in mcp.TOOLS}
    assert tools["sciplot_app"]["_meta"]["ui"]["visibility"] == ["app"]
    uri = tools["sciplot_open_workbench"]["_meta"]["ui"]["resourceUri"]
    result = mcp.reply(
        None, None, dict(jsonrpc="2.0", id=1, method="resources/read", params=dict(uri=uri))
    )
    page = result["result"]["contents"][0]
    assert page["mimeType"] == "text/html;profile=mcp-app"
    assert "ui/initialize" in page["text"] and "script src" not in page["text"]


def test_independent_plate_export(tmp_path, monkeypatch):
    from sciplot_core.study import handle, plates

    handle(tmp_path, {"op": "init"})
    (tmp_path / "prepared/in.csv").write_text("X,Y\n1,2\n2,5\n3,4\n")
    panels = [
        dict(
            name=f"Fig1{n}",
            panel_size="60x55",
            rule_id="composite_plot",
            source="prepared/in.csv",
            x="X",
            y="Y",
            layers=[dict(type="line")],
        )
        for n in "ab"
    ]
    q = handle(tmp_path, dict(op="propose", kind="create", figures=panels))
    handle(tmp_path, dict(op="accept", proposal_id=q["proposal_id"]))
    with running(tmp_path) as server:
        s = json.load(request(server, "state"))
        base = dict(group="Fig1", base_generation=s["generation"], base_grid_hash=s["grid_hash"])
        with pytest.raises(HTTPError, match="400"):
            request(server, "plate/export", base)
        updated = json.load(
            request(
                server, "plate", dict(base, edit=dict(action="place", ids=["r2c4"], panel="Fig1b"))
            )
        )
        with pytest.raises(HTTPError, match="409"):
            request(server, "plate/export", base)
        base["base_grid_hash"] = updated["grid_hash"]
        result = json.load(request(server, "plate/export", base))
        assert not result["reused"] and result["figure"] == "Figure1"
        folder = tmp_path / "exports/plates"
        svg, pdf = folder / "Figure1.svg", folder / "Figure1.pdf"
        assert sorted(folder.iterdir()) == [pdf, svg] and b"panel-i" in svg.read_bytes()
        assert not (tmp_path / "exports/submission").exists()

        def snapshots():
            return {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*") if p.is_file()}

        before = snapshots()

        def fail(*args, **kwargs):
            pytest.fail("unexpected page assembly")

        monkeypatch.setattr(plates, "svg", fail)
        monkeypatch.setattr(plates, "pdf", fail)
        assert json.load(request(server, "plate/export", base))["reused"]
        assert snapshots() == before
        opened = []
        monkeypatch.setattr("subprocess.run", lambda cmd, check: opened.append(cmd))
        request(server, "reveal", dict(target="plate", figure="Figure1"))
        assert opened == [["/usr/bin/open", "-R", str(pdf)]]
        with pytest.raises(HTTPError):
            request(server, "reveal", dict(target="plate", figure="../Paper"))
        svg.write_bytes(b"external")
        with pytest.raises(HTTPError, match="409"):
            request(server, "plate/export", base)
        assert svg.read_bytes() == b"external"


def test_rebuild_from_workbench(tmp_path):
    from sciplot_core.study import handle

    handle(tmp_path, dict(op="init"))
    source = tmp_path / "prepared/data.csv"
    source.write_text("x,y\n1,2\n2,3\n3,4\n")
    panel = dict(
        name="A",
        rule_id="composite_plot",
        source="prepared/data.csv",
        x="x",
        y="y",
        layers=[dict(type="line")],
    )
    q = handle(tmp_path, dict(op="propose", kind="create", figures=[panel]))
    handle(tmp_path, dict(op="accept", proposal_id=q["proposal_id"]))
    with running(tmp_path) as server:

        def call(route="rebuild", args=None):
            return json.load(request(server, route, {} if route == "rebuild" else args))

        assert call()["status"] == "current"
        source.write_text("x,y\n1,2.0\n2,3\n3,4\n")
        assert call()["status"] == "current" and not call("state")["drift"]
        source.write_text("x,y\n1,5\n2,3\n3,4\n")
        call("lock", dict(lock="A"))
        assert call()["status"] == "locked_conflict"
        call("lock", dict(unlock="A"))
        change = call()
        assert change["status"] == "pending" and change == call()
        state = call("state")
        assert len(state["reviews"]) == 1
        assert state["reviews"][0]["rebuild"] == state["rebuild_key"]
        assert not state["reviews"][0]["stale"]
        source.write_text("x,y\n1,6\n2,3\n3,4\n")
        assert call("state")["reviews"][0]["stale"]
        source.unlink()
        assert call()["status"] == "blocked"


def test_first_paper_without_recent_or_reinit(persistent_papers, tmp_path):
    from sciplot_core.study.mcp import call

    def init(path):
        return call(
            None,
            None,
            dict(name="sciplot_study_init", arguments=dict(paper=str(path), title="First")),
        )

    assert init("relative")["isError"]
    root = tmp_path / "New paper"
    assert not init(root)["isError"]
    assert recent.latest() == str(root)
    assert (root / "prepared").is_dir()
    assert not (root / "Paper.sciplot").exists()
    assert init(root)["isError"]
    with running(root) as server:
        first = server.study_epoch
        other = tmp_path / "Other"
        result = call(
            root, None, dict(name="sciplot_study_init", arguments=dict(paper=str(other))), server
        )
        assert not result["isError"]
        assert server.active()[0].root == other and server.study_epoch != first


def test_connect_separate_clients(tmp_path, monkeypatch):
    from pathlib import Path
    from sciplot_core.study.connect import connect

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(
        "subprocess.check_output", lambda *a, **kw: b'{"result":{"serverInfo":{"name":"sciplot"}}}'
    )
    config = tmp_path / ".claude.json"
    config.write_text('{"preferences":{"keep":true}}')
    assert connect("claude-code", preview=True)["printed"]
    assert "mcpServers" not in json.loads(config.read_text())
    clients = connect("all")["clients"]
    assert Path(clients["claude-code"]["path"]) == config
    assert clients["claude"]["path"] != str(config)
    assert Path(clients["antigravity"]["path"]) == tmp_path / ".gemini/config/mcp_config.json"
    data = json.loads(config.read_text())
    assert data["preferences"]["keep"] and data["mcpServers"]["sciplot"]["type"] == "stdio"
    assert config.stat().st_mode & 0o077 == 0
    before = config.stat().st_mtime_ns
    connect("claude-code")
    assert config.stat().st_mtime_ns == before
    config.write_text('{"mcpServers":{"sciplot":{"command":"existing"}}}')
    with pytest.raises(ValueError, match="differs"):
        connect("claude-code")


def test_mcp_does_not_block_or_cross_switch(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from sciplot_core.study import previews

    a, b = (Study(tmp_path / k) for k in ("a", "b"))
    a.init()
    b.init()
    (a.root / "prepared/data.csv").write_text("x,y\n1,2\n2,4\n3,6\n")
    started, release = threading.Event(), threading.Event()
    render = previews.render

    def pause(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return render(*args, **kwargs)

    monkeypatch.setattr(previews, "render", pause)
    fig = dict(
        name="Fig1a",
        rule_id="composite_plot",
        source="prepared/data.csv",
        x="x",
        y="y",
        layers=[dict(type="line")],
    )
    msg = dict(
        jsonrpc="2.0",
        id=1,
        method="tools/call",
        params=dict(name="sciplot_study_propose", arguments=dict(kind="create", figures=[fig])),
    )
    with running(a.root) as server, ThreadPoolExecutor(2) as pool:

        def propose():
            req = Request(
                server.url + "/mcp",
                data=json.dumps(msg).encode(),
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                },
            )
            return json.load(urlopen(req, timeout=20))["result"]

        future = pool.submit(propose)
        try:
            assert started.wait(4)
            now = pool.submit(lambda: json.load(request(server, "state")))
            assert now.result(timeout=2)["title"] == "a"
            assert json.load(request(server, "context", dict(selected_group="SI")))["ok"]
            for study in [b, a]:
                request(server, "switch", dict(path=str(study.root)))
        finally:
            release.set()
        assert future.result()["isError"]
        assert not list(a.proposals.iterdir()) and not list(b.proposals.iterdir())


def test_workbench_language_catalog():
    import re
    from sciplot_core.study import app_resource, server

    ui = app_resource.UI
    assert "/i18n.js" in server.STATIC
    script = (ui / "i18n.js").read_text()
    words, tail = json.JSONDecoder().raw_decode(script.split("=", 1)[1])
    page = app_resource.resource()["text"]
    assert "const english=" in page and "import {" not in page
    sources = [
        p.read_text() for p in ui.iterdir() if p.suffix in {".html", ".js"} and p.name != "i18n.js"
    ]
    source = "\n".join(sources + [script.split("=", 1)[1][tail:]])
    expected = set(re.findall(r"\bt\('([^']+)'\)", source))
    expected.update(re.findall(r"<span data-label>([^<]+)<", source))
    expected.update(
        re.findall(r'(?:aria-label|placeholder|title)="([^"$]*[\u4e00-\u9fff][^"$]*)"', source)
    )
    expected.update(re.findall(r"button\('[a-z-]+','[a-z-]+','([^']+)'\)", source))
    assert expected == words.keys()
    assert all(words.values())


def test_previous_instance_is_stale(tmp_path):
    a, b = (Study(tmp_path / name) for name in ("first", "second"))
    a.init()
    b.init()
    with running(a.root) as old:
        token = json.load(request(old, "state"))["study_epoch"]
    with running(b.root) as new:
        with pytest.raises(HTTPError) as err:
            request(new, "context", dict(study_epoch=token, selected_group="SI"))
        assert err.value.code == 409
        assert b.snapshot()[1]["selected_group"] == "Fig1"


@pytest.mark.parametrize("explicit", [False, True])
def test_stdio_switch_while_staging(persistent_papers, tmp_path, monkeypatch, explicit):
    from sciplot_core.study import mcp, previews
    from sciplot_core.plot_backends.managed import Renderer

    a, b = (Study(tmp_path / name) for name in ("first", "second"))
    b.init()
    a.init()
    (a.root / "prepared/series.csv").write_text("x,y\n1,2\n2,3\n3,4\n")

    def change(*args, **kw):
        recent.papers(b, "second")
        recent.papers(a, "first")
        return render(*args, **kw)

    render = previews.render
    monkeypatch.setattr(previews, "render", change)
    fig = dict(
        name="Fig1a",
        rule_id="composite_plot",
        source="prepared/series.csv",
        x="x",
        y="y",
        layers=[dict(type="line")],
    )
    args = dict(kind="create", figures=[fig])
    if explicit:
        args["paper"] = str(a.root)
    with Renderer() as worker:
        result = mcp.call(None, worker, dict(name="sciplot_study_propose", arguments=args))
    assert result["isError"] is not explicit
    assert bool(list(a.proposals.iterdir())) == explicit
    assert not list(b.proposals.iterdir())
