"""Loopback integration checks using temporary synthetic studies only."""

from contextlib import contextmanager
from http.client import HTTPConnection
import json
from pathlib import Path
import socket
from threading import Thread
from urllib.parse import quote, urlsplit

import pytest

from sciplot_core.study import INDEX, PAGE, handle, inbox, local


@contextmanager
def running(folder):
    with local._Server(folder) as server:
        thread = Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def call(server, route="", *, method="GET", headers=(), data=b"", eof=False):
    conn = HTTPConnection(*server.server_address, timeout=4)
    try:
        path = route if route.startswith("/") else server.prefix + route
        conn.putrequest(method, path)
        for header, value in headers:
            conn.putheader(header, value)
        conn.endheaders(data)
        if eof:
            conn.sock.shutdown(socket.SHUT_WR)
        res = conn.getresponse()
        body = res.read()
        assert "Access-Control-Allow-Origin" not in res.headers
        assert res.headers["Cache-Control"] == "no-store"
        assert res.headers["X-Content-Type-Options"] == "nosniff"
        if res.headers.get_content_type() == "application/json":
            body = json.loads(body)
            assert body["ok"] == (res.status == 200)
            if res.status >= 400:
                assert body["message"]
        return res.status, res.headers, body
    finally:
        conn.close()


def upload(server, name, data, *, length=None, eof=False):
    headers = [
        ("Origin", server.origin),
        ("X-Filename", quote(name, safe="")),
        ("Content-Length", str(len(data) if length is None else length)),
    ]
    return call(server, "upload", method="POST", headers=headers, data=data, eof=eof)


def doc(server, kind, key):
    return call(server, "file/" + kind + "/" + quote(key, safe=""))


@pytest.fixture
def study(tmp_path):
    source = tmp_path / "原件"
    source.mkdir()
    (source / "一.csv").write_bytes(b"1,2")
    folder = tmp_path / "课题"
    handle(
        folder,
        dict(
            op="init",
            title="测试",
            roots={"A": str(source)},
            topics={"分析": {"summary": "已完成"}},
        ),
    )
    with running(folder) as server:
        yield server, folder, source


def test_start_private_url_and_stop(tmp_path, monkeypatch, capsys):
    folder = tmp_path / "课题"
    handle(folder, dict(op="init", title="测试", roots={}, inbox=True))
    opened = []
    monkeypatch.setattr(local.webbrowser, "open", opened.append)

    def stop(server):
        assert server.server_address[0] == "127.0.0.1"
        raise KeyboardInterrupt

    monkeypatch.setattr(local._Server, "handle_request", stop)
    local.serve(folder, open_browser=False)
    first = capsys.readouterr().out.strip()
    assert first.startswith("http://127.0.0.1:") and not opened
    local.serve(folder)
    second = capsys.readouterr().out.strip()
    assert opened == [second]
    assert urlsplit(first).path != urlsplit(second).path
    assert len(urlsplit(first).path) > 30 and first.endswith("/")


def test_home_sync_and_readonly(study):
    server, folder, source = study
    (source / "new.csv").write_bytes(b"new")
    assert doc(server, "source", "A/new.csv")[0] == 404
    status, headers, body = call(server)
    assert status == 200 and body == (folder / PAGE).read_bytes()
    assert headers["Referrer-Policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert b"new.csv" in body
    assert doc(server, "source", "A/new.csv")[2] == b"new"
    assert upload(server, "new.csv", b"other")[0] == 403
    assert not (folder / inbox.NAME).exists()
    assert (source / "new.csv").read_bytes() == b"new"


def test_upload_without_waiting_for_eof_refresh_and_download(tmp_path):
    folder = tmp_path / "课题"
    handle(folder, dict(op="init", title="测试", roots={}, inbox=True))
    name = "试样 #1 + 20%.csv"
    data = b"A,B\r\n1,2\x00\xff"
    with running(folder) as server:
        status, _, result = upload(server, name, data)
        assert status == 200
        key = f"{inbox.NAME}/{name}"
        assert result == dict(ok=True, key=key, duplicate=False)
        assert upload(server, "another.csv", data)[2] == dict(result, duplicate=True)
        assert (folder / key).read_bytes() == data
        assert doc(server, "source", key)[0] == 404
        status, _, reply = call(
            server, "refresh", method="POST", headers=[("Origin", server.origin)]
        )
        assert status == 200 and reply["files"] == 1
        assert (
            reply["generation"]
            == json.loads((folder / INDEX).read_bytes())["generation"]
        )
        status, headers, body = doc(server, "source", key)
        assert status == 200 and body == data
        assert headers["Content-Disposition"].startswith("attachment;")
        assert quote(name) in headers["Content-Disposition"]
        assert headers["Content-Type"] == "application/octet-stream"
        assert key.encode() in call(server)[2]


def test_bad_upload_framing_is_never_committed(tmp_path):
    folder = tmp_path / "课题"
    handle(folder, dict(op="init", title="测试", roots={}, inbox=True))
    with running(folder) as server:
        base = [("Origin", server.origin), ("X-Filename", "data.csv")]
        size = ("Content-Length", "1")
        for extra in (
            [],
            [size, size],
            [size, ("Transfer-Encoding", "chunked")],
            [size, ("X-Filename", "other.csv")],
            [("Content-Length", "-1")],
            [("Content-Length", "1e2")],
        ):
            assert call(server, "upload", method="POST", headers=base + extra)[0] >= 400
        assert upload(server, "big.csv", b"", length=inbox.MAX_BYTES + 1)[0] == 413
        assert upload(server, "short.csv", b"abc", length=4, eof=True)[0] == 400
        for name in ("../outside.csv", "bad.html", "script.command"):
            assert upload(server, name, b"no")[0] == 400
    assert not list((folder / inbox.NAME).iterdir())
    assert not (folder / "outside.csv").exists()


def test_exact_authority_origin_and_routes(study):
    server, folder, source = study
    original = (folder / INDEX).read_bytes()
    (source / "added.txt").touch()
    for route in (
        "/",
        "/refresh",
        "/" + server.prefix,
        "/wrong/",
        "?query",
        "upload",
        "refresh",
        "file/source/A/added.txt",
        "file/archive/../added.txt",
    ):
        assert call(server, route)[0] >= 400
    for headers in (
        [("Host", server.authority)],
        [("Host", "example.invalid")],
        [("Origin", "null")],
        [("Origin", "https://example.invalid")],
        [("Sec-Fetch-Site", "same-site")],
        [("Sec-Fetch-Site", "cross-site")],
    ):
        assert call(server, headers=headers)[0] == 403
    origin = ("Origin", server.origin)
    for extra in ([], [origin, origin], [("Origin", server.origin + "evil")]):
        assert call(server, "refresh", method="POST", headers=extra)[0] == 403
    assert (
        call(
            server,
            "refresh",
            method="POST",
            headers=[origin, ("Content-Length", "1")],
            data=b"a",
        )[0]
        == 400
    )
    assert call(server, "upload", method="OPTIONS")[0] >= 400
    assert (folder / INDEX).read_bytes() == original


@pytest.mark.parametrize("target", ["study", "inbox"])
def test_old_url_cannot_write_to_replacement_directory(tmp_path, target):
    folder = tmp_path / "课题"
    handle(folder, dict(op="init", title="已打开", roots={}, inbox=True))
    with running(folder) as server:
        if target == "inbox":
            (folder / inbox.NAME).rename(tmp_path / "旧收件箱")
            (folder / inbox.NAME).mkdir()
        else:
            folder.rename(tmp_path / "旧课题")
            handle(folder, dict(op="init", title="新的", roots={}, inbox=True))
        assert upload(server, "example.csv", b"no")[0] >= 400
        assert call(server)[0] >= 400
    assert not list((folder / inbox.NAME).iterdir())


def test_local_edits_are_preserved_and_not_served(study):
    server, folder, source = study
    altered = b"<script>unsafe()</script>"
    (folder / PAGE).write_bytes(altered)
    (source / "more.csv").touch()
    assert call(server)[0] == 409
    assert (
        call(server, "refresh", method="POST", headers=[("Origin", server.origin)])[0]
        == 409
    )
    assert doc(server, "source", "A/一.csv")[0] == 409
    assert (folder / PAGE).read_bytes() == altered


def test_document_policy_and_replacement(study):
    server, folder, source = study
    for name in ("a.html", "a.svg", "a.py", "run.txt", ".hidden.txt", "note.txt"):
        (source / name).write_bytes(b"<script>unsafe()</script>")
    (source / "run.txt").chmod(0o755)
    nested = source / "nested"
    nested.mkdir()
    (nested / "sample.txt").write_bytes(b"sample")
    handle(folder, {"op": "sync"})
    for key in (
        "A/a.html",
        "A/a.svg",
        "A/a.py",
        "A/run.txt",
        "A/.hidden.txt",
        "A/../一.csv",
        "A//一.csv",
        "A/./一.csv",
        "A/%2e%2e/一.csv",
        "/etc/passwd",
        "A/.sciplot-study.json",
    ):
        assert doc(server, "source", key)[0] >= 400
    status, headers, _ = doc(server, "source", "A/note.txt")
    assert status == 200 and headers.get_content_type() == "text/plain"
    assert "sandbox" in headers["Content-Security-Policy"]
    (source / "note.txt").write_bytes(b"changed")
    assert doc(server, "source", "A/note.txt")[0] >= 400
    backup = folder.parent / "outside"
    nested.rename(backup)
    nested.symlink_to(backup, target_is_directory=True)
    assert doc(server, "source", "A/nested/sample.txt")[0] >= 400
    (source / "一.csv").unlink()
    (source / "一.csv").symlink_to(backup / "sample.txt")
    assert doc(server, "source", "A/一.csv")[0] >= 400


def test_archive_only_verified_receipt_and_passive_attachments(study):
    server, folder, source = study
    plot = source / "plot.png"
    plot.write_bytes(b"image data")
    script = source / "run.py"
    script.write_bytes(b"raise RuntimeError")
    generation = handle(folder, {"op": "sync"})["generation"]
    rec = handle(
        folder,
        dict(
            op="archive",
            generation=generation,
            topic="分析",
            summary="归档",
            files=[str(plot), str(script)],
        ),
    )["receipt"]
    assert doc(server, "archive", rec["path"])[2] == (folder / rec["path"]).read_bytes()
    image, program = (f["path"] for f in rec["files"])
    status, headers, data = doc(server, "archive", image)
    assert status == 200 and data == plot.read_bytes()
    assert headers["Content-Type"] == "image/png"
    assert "sandbox" in headers["Content-Security-Policy"]
    entry = Path(rec["path"]).parent
    (folder / entry / "other.txt").touch()
    for key in (
        program,
        str(entry / "记录.json"),
        str(entry / "other.txt"),
        "A/一.csv",
    ):
        assert doc(server, "archive", key)[0] >= 400
    (folder / image).write_bytes(b"tampered")
    assert doc(server, "archive", image)[0] >= 400
    assert doc(server, "archive", rec["path"])[0] >= 400


def test_paper_preview_and_canvas_share_generation(study):
    from io import BytesIO
    from PIL import Image

    server, folder, root = study
    Image.new("RGB", (16, 8), "red").save(root / "cover.png")
    g = handle(folder, {"op": "sync"})["generation"]
    handle(
        folder,
        dict(
            op="paper",
            entries=[
                dict(kind="figure", number="1", title="one", refs=["A/cover.png"])
            ],
            generation=g,
        ),
    )
    d = handle(folder, dict(op="canvas", number="1"))
    assert d["reference"] == "A/cover.png"
    draft = {k: d[k] for k in ("generation", "number", "tiles", "reference", "aspect")}
    draft["tiles"][0]["asset"] = "A/cover.png"
    status, headers, image = call(server, "preview/A%2Fcover.png")
    assert status == 200 and headers.get_content_type() == "image/png"
    with Image.open(BytesIO(image)) as pix:
        assert pix.width == 2 * pix.height
    assert call(server, "preview/A%2Fnonexistent.png")[0] != 200
    assert call(server, "preview/A%2F..%2Fcover.png")[0] != 200

    def save(payload):
        raw = json.dumps(payload).encode()
        return call(
            server,
            "canvas",
            method="POST",
            data=raw,
            headers=[
                ("Origin", server.origin),
                ("Content-Type", "application/json"),
                ("Content-Length", str(len(raw))),
            ],
        )[0]

    assert save(draft | dict(action="remove")) == 400
    assert save(draft) == 200 and save(draft) == 409
    assert handle(folder, dict(op="canvas", number="1"))["tiles"] == draft["tiles"]
