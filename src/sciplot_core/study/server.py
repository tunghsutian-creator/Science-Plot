"""A loopback-only sidecar. All mutations use the same protocol as the CLI."""

from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import errno
import os
import select
import subprocess
from pathlib import Path
import threading
from urllib.parse import unquote, urlsplit
import webbrowser

from sciplot_core.cli.entrypoint import _failure
from sciplot_core.current import project
from sciplot_core.foundation.strict_json import decode_json, encode_json_line
from sciplot_core.plot_backends.managed import Renderer
from . import (
    composer,
    Study,
    brief,
    exports,
    handle,
    history,
    preflight,
    previews,
    proposals,
    recent,
)

UI = Path(__file__).with_name("ui")
STATIC = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    **{
        "/" + name + ".js": (name + ".js", "text/javascript")
        for name in (
            "common",
            "gallery",
            "app",
            "pins",
            "comparison",
            "vector",
            "viewer",
            "switcher",
            "menu",
            "composer",
        )
    },
}


def signature(w):
    paths = [w.file, w.state, w.context]
    paths.extend(w.proposals.glob("*/proposal.json"))
    for name in ("raw", "scripts", "prepared"):
        paths.extend((w.root / name).rglob("*"))
    result = {}
    for p in paths:
        try:
            stat = p.lstat()
            result[p] = stat.st_ino, stat.st_size, stat.st_mtime_ns
        except FileNotFoundError:
            continue
    return result


@contextmanager
def changes(server, study):
    """Wake immediately on a new proposal on macOS, poll other file signatures at 200 ms."""
    if not hasattr(select, "kqueue"):
        yield server.stopped.wait
        return
    fd = os.open(study.proposals, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with closing(select.kqueue()) as queue:
            event = select.kevent(
                fd,
                filter=select.KQ_FILTER_VNODE,
                flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                fflags=select.KQ_NOTE_WRITE,
            )
            queue.control([event], 0, 0)

            def wait(timeout):
                queue.control(None, 1, timeout)
                return server.stopped.is_set()

            yield wait
    finally:
        os.close(fd)


def checked_study(path):
    study = Study(path)
    state, _, doc, _ = study.snapshot()
    proposals.validate_grid(state["grid"], doc)
    return study, state["title"]


class Sidecar(ThreadingHTTPServer):
    def __init__(self, path, port=0):
        from PyQt6.QtWidgets import QApplication

        self.app = QApplication.instance() or QApplication([])
        self.transition = threading.RLock()
        self.study_epoch = 0
        self.study, self.title = checked_study(path)
        self.renderer = Renderer()
        self.stopped = threading.Event()
        super().__init__(("127.0.0.1", port), Handler)
        self.host = "127.0.0.1:" + str(self.server_port)
        self.url = "http://" + self.host

    def server_bind(self):
        try:
            super().server_bind()
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
            self.server_address = ("127.0.0.1", 0)
            super().server_bind()

    def active(self):
        with self.transition:
            return self.study, self.study_epoch

    def switch(self, path):
        if not isinstance(path, str) or not Path(path).expanduser().is_absolute():
            raise ValueError("请选择本机论文目录的绝对路径。")
        with self.transition:
            target, title = checked_study(path)
            recent.papers(target, title)
            return self.activate(target, title)

    def activate(self, target, title):
        with self.transition:
            self.study, self.title = target, title
            self.study_epoch += 1
            return self.study_epoch

    def server_close(self):
        self.stopped.set()
        super().server_close()
        with previews.paint_lock:
            self.renderer.close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, raw, kind="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if kind == "image/svg+xml":
            self.send_header(
                "Content-Security-Policy", "sandbox; default-src 'none'; img-src data:"
            )
        if kind.startswith("text/html"):
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                "object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            )
        if raw is not None:
            self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if raw is not None:
            self.wfile.write(raw)

    def events(self):
        server = self.server
        self.send(200, None, "text/event-stream")
        study, epoch = server.active()
        while not server.stopped.is_set():
            with changes(server, study) as wait:
                last = signature(study)
                self.wfile.write(b"data: ready\n\n")
                ticks = 0
                while not wait(0.2):
                    if epoch != server.study_epoch:
                        study, epoch = server.active()
                        self.wfile.write(b"data: switched\n\n")
                        break
                    current = signature(study)
                    ticks += 1
                    if last != current:
                        self.wfile.write(b"data: change\n\n")
                        last = current
                    elif ticks % 50 == 0:
                        self.wfile.write(b": alive\n\n")

    def get(self, route, parts):
        if route in STATIC:
            file, kind = STATIC[route]
            return self.send(200, (UI / file).read_bytes(), kind + "; charset=utf-8")
        if route == "/favicon.ico":
            return self.send(204, b"")
        if route == "/api/events":
            return self.events()
        if route == "/api/recent":
            return self.send(200, encode_json_line(dict(recent=recent.papers())))
        w, epoch = self.server.active()
        if route == "/api/delivery/proof.pdf":
            return self.send(200, preflight.proof(w), "application/pdf")
        if route == "/api/state":
            return self.send(200, encode_json_line(dict(brief(w, sidebar=True), study_epoch=epoch)))
        match parts:
            case ["api", "history", key, "preview", item] if item.endswith(".png"):
                return self.send(
                    200, history.preview(w, key, item[:-4], self.server.renderer), "image/png"
                )
            case ["api", "history", key, "diff", name]:
                return self.send(200, encode_json_line(history.diff(w, key, name)))
            case ["api", "proposal", key, side, item] if item.endswith(".png") and side in (
                "before",
                "after",
            ):
                raw = proposals.artifact(w, proposals.load(w, key), item[:-4], side)
                return self.send(200, raw, "image/png")
            case ["api", "svg", item] if item.endswith(".svg"):
                return self.send(
                    200, previews.svg(w, self.server.renderer, item[:-4]), "image/svg+xml"
                )
            case ["api", "preview", item] if item.endswith(".png"):
                return self.send(
                    200, previews.preview(w, self.server.renderer, item[:-4]), "image/png"
                )
            case ["api", "pdf", item] if item.endswith(".pdf") and len(item) > 4:
                name = item[:-4]
                raw, _ = previews.sync(w, self.server.renderer, name)[name]
                return self.send(200, raw, "application/pdf")
        self.send_error(404)

    def post(self, parts):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 <= size <= 2**20 or self.headers.get_content_type() != "application/json":
            return self.send_error(400)
        data = decode_json(self.rfile.read(size)) if size else {}
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        with self.server.transition:
            if data.pop("study_epoch", 0) != self.server.study_epoch:
                raise project.Conflict("论文已切换，请刷新后重试。")
            result = self.mutate(parts, data)
        self.send(200, encode_json_line(dict(ok=True, **result)))

    def mutate(self, parts, data):
        match parts:
            case ["api", "recent", "remove"]:
                return dict(recent=recent.papers(remove=data["path"]))
            case ["api", "reveal"]:
                target = data["target"]
                if target == "plate":
                    from .state import read

                    stem = data["figure"]
                    study = self.server.study
                    if stem not in read(study.state).get("page_exports", {}):
                        raise ValueError("请先导出本页。")
                    path = study.path(f"{exports.PAGE_DIR}/{stem}.pdf", exports.PAGE_DIR)
                    subprocess.run(["/usr/bin/open", "-R", str(path)], check=True)
                    return {}
                if target == "archive":
                    path = self.server.study.root / "完整工程.zip"
                    if path.is_symlink() or not path.is_file():
                        raise ValueError("请先导出工程包。")
                    subprocess.run(["/usr/bin/open", "-R", str(path)], check=True)
                    return {}
                if target not in ("delivery", "delivery/figures", "figures", "投稿文件"):
                    raise ValueError("请选择交付或分图目录。")
                folder = self.server.study.root / target
                if folder.resolve() != folder or not folder.is_dir():
                    raise ValueError("请选择论文中的现有目录。")
                subprocess.run(["/usr/bin/open", str(folder)], check=True)
                return {}
            case ["api", "switch"]:
                return dict(study_epoch=self.server.switch(data["path"]))
            case ["api", "context"]:
                req = dict(data, op="context")
            case ["api", "lock"]:
                req = dict(op="context")
                if "panel" in data:
                    req["lock" if data["locked"] else "unlock"] = data["panel"]
                else:
                    req.update({k: data[k] for k in ("lock", "unlock") if k in data})
            case ["api", "plate", "export"]:
                return exports.page_export(self.server.study, data, self.server.renderer)
            case ["api", "plate"]:
                return composer.save(self.server.study, data)
            case ["api", "rebuild"]:
                req = dict(op="rebuild")
            case ["api", "theme"]:
                req = dict(
                    op="propose",
                    kind="revise",
                    agent="SciPlot",
                    title="全稿风格 · " + data["theme"],
                    theme=data["theme"],
                    base_generation=data["base_generation"],
                )
            case ["api", "grid"]:
                req = dict(
                    op="propose", kind="grid", agent="SciPlot", title="调整图组", grid=data["grid"]
                )
                req.update({k: data[k] for k in ("base_generation", "base_grid_hash") if k in data})
            case ["api", "proposal", key, op] if op in ("accept", "reject"):
                req = dict(op=op, proposal_id=key, reason=data.get("reason", ""))
            case ["api", "history", key, "rollback"]:
                req = dict(
                    op="rollback",
                    history_id=key,
                    base_generation=data["base_generation"],
                )
                if "base_grid_hash" in data:
                    req["base_grid_hash"] = data["base_grid_hash"]
            case ["api", "export"]:
                req = dict(op="export", formats=data["formats"], archive=data.get("archive", False))
            case ["api", "deliver"]:
                req = dict(data, op="deliver")
            case _:
                raise ValueError("Unknown workbench action.")
        return handle(self.server.study.root, req, renderer=self.server.renderer)

    def mcp(self):
        from . import mcp

        if self.command != "POST":
            self.send_response(405)
            self.send_header("Allow", "POST")
            self.end_headers()
            return
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 2**20 or self.headers.get_content_type() != "application/json":
            return self.send_error(400)
        if self.headers.get("MCP-Protocol-Version", mcp.VERSIONS[0]) not in mcp.VERSIONS:
            return self.send_error(400)
        try:
            msg = decode_json(self.rfile.read(size))
        except ValueError:
            return self.send(
                400,
                encode_json_line(
                    dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="Parse error"))
                ),
            )
        with self.server.transition:
            response = mcp.reply(self.server.study.root, self.server.renderer, msg, self.server)
        return (
            self.send(202, b"") if response is None else self.send(200, encode_json_line(response))
        )

    def dispatch(self):
        if (
            self.headers.get_all("Host") != [self.server.host]
            or self.headers.get_all("Origin", []) not in ([], [self.server.url])
            or self.headers.get("Sec-Fetch-Site") == "cross-site"
        ):
            return self.send_error(403)
        route = urlsplit(self.path).path
        parts = [unquote(s) for s in route[1:].split("/")]
        if parts in (
            ["api", "switch"],
            ["api", "reveal"],
            ["api", "recent", "remove"],
        ) and self.headers.get_all("Origin") != [self.server.url]:
            return self.send_error(403)
        try:
            if route == "/mcp":
                return self.mcp()
            if self.command == "GET":
                self.get(route, parts)
            else:
                self.post(parts)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as exc:
            self.send(
                409 if isinstance(exc, project.Conflict) else 400, encode_json_line(_failure(exc))
            )

    do_GET = do_POST = dispatch


def serve(path=None, port=47120, no_open=False):
    with Sidecar(path if path is not None else recent.latest(), port) as server:
        previews.ensure(server.study, server.renderer)
        recent.papers(server.study, server.title)
        print(server.url, flush=True)
        if not no_open:
            webbrowser.open(server.url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
    return 0
