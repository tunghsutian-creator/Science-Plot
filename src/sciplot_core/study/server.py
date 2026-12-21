"""A loopback-only sidecar. All mutations use the same protocol as the CLI."""

from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import select
from pathlib import Path
import threading
from urllib.parse import unquote, urlsplit
import webbrowser

from sciplot_core.cli.entrypoint import _failure
from sciplot_core.current import project
from sciplot_core.foundation.strict_json import decode_json, encode_json_line
from sciplot_core.plot_backends.managed import Renderer
from . import Study, brief, handle, previews, proposals

UI = Path(__file__).with_name("ui")
STATIC = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/viewer.js": ("viewer.js", "text/javascript"),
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
            pass
    return result


@contextmanager
def changes(server):
    """Wake immediately on a new proposal on macOS, poll other file signatures at 200 ms."""
    if not hasattr(select, "kqueue"):
        yield server.stopped.wait
        return
    fd = os.open(server.study.proposals, os.O_RDONLY | os.O_DIRECTORY)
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


class Sidecar(ThreadingHTTPServer):
    def __init__(self, path, port=0):
        from PyQt6.QtWidgets import QApplication

        self.app = QApplication.instance() or QApplication([])
        self.study = Study(path)
        self.study.snapshot()
        self.renderer = Renderer()
        self.stopped = threading.Event()
        super().__init__(("127.0.0.1", port), Handler)
        self.host = "127.0.0.1:" + str(self.server_port)
        self.url = "http://" + self.host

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
        if kind.startswith("text/html"):
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                "object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            )
        if raw is not None:
            self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if raw is not None:
            self.wfile.write(raw)

    def events(self):
        server = self.server
        with changes(server) as wait:
            self.stream(server, wait)

    def stream(self, server, wait):
        last = signature(server.study)
        self.send(200, None, "text/event-stream")
        self.wfile.write(b"data: ready\n\n")
        ticks = 0
        while not wait(0.2):
            current = signature(server.study)
            ticks += 1
            if last != current:
                self.wfile.write(b"data: change\n\n")
                last = current
            elif ticks % 50 == 0:
                self.wfile.write(b": alive\n\n")

    def get(self, route, parts):
        w = self.server.study
        if route in STATIC:
            file, kind = STATIC[route]
            return self.send(200, (UI / file).read_bytes(), kind + "; charset=utf-8")
        if route == "/favicon.ico":
            return self.send(204, b"")
        if route == "/api/events":
            return self.events()
        if route == "/api/state":
            return self.send(200, encode_json_line(brief(w, sidebar=True)))
        match parts:
            case ["api", "proposal", key, side, item] if item.endswith(".png") and side in (
                "before",
                "after",
            ):
                raw = proposals.artifact(w, proposals.load(w, key), item[:-4], side)
                return self.send(200, raw, "image/png")
            case ["api", view, item] if view in ("pdf", "preview", "detail"):
                pdf = view == "pdf"
                if item.endswith(".pdf" if pdf else ".png") and len(item) > 4:
                    name = item[:-4]
                    data = previews.sync(w, self.server.renderer, name, hd=view == "detail")[name]
                    return self.send(
                        200, data[0 if pdf else 1], "application/pdf" if pdf else "image/png"
                    )
        self.send_error(404)

    def post(self, parts):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 <= size <= 2**20 or self.headers.get_content_type() != "application/json":
            return self.send_error(400)
        data = decode_json(self.rfile.read(size)) if size else {}
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        match parts:
            case ["api", "context"]:
                req = dict(data, op="context")
            case ["api", "lock"]:
                req = dict(op="context")
                if "panel" in data:
                    req["lock" if data["locked"] else "unlock"] = data["panel"]
                else:
                    req.update({k: data[k] for k in ("lock", "unlock") if k in data})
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
            case ["api", "deliver"]:
                req = dict(data, op="deliver")
            case _:
                return self.send_error(404)
        result = handle(self.server.study.root, req, renderer=self.server.renderer)
        self.send(200, encode_json_line(dict(ok=True, **result)))

    def dispatch(self):
        if (
            self.headers.get_all("Host") != [self.server.host]
            or self.headers.get_all("Origin", []) not in ([], [self.server.url])
            or self.headers.get("Sec-Fetch-Site") == "cross-site"
        ):
            return self.send_error(403)
        route = urlsplit(self.path).path
        parts = [unquote(s) for s in route[1:].split("/")]
        try:
            if self.command == "GET":
                self.get(route, parts)
            else:
                self.post(parts)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:
            self.send(
                409 if isinstance(exc, project.Conflict) else 400, encode_json_line(_failure(exc))
            )

    do_GET = do_POST = dispatch


def serve(path, port=0, no_open=False):
    with Sidecar(path, port) as server:
        previews.sync(server.study, server.renderer)
        print(server.url, flush=True)
        if not no_open:
            webbrowser.open(server.url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
