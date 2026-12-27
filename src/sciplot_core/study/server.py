"""A loopback-only sidecar. All mutations use the same protocol as the CLI."""

from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import errno
import os
import select
import subprocess
import sys
from pathlib import Path
import threading
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import uuid4
import webbrowser

from sciplot_core.cli.entrypoint import _failure
from sciplot_core.current import project
from sciplot_core.foundation.strict_json import decode_json, encode_json_line
from sciplot_core.plot_backends.managed import Renderer
from . import (
    lineage,
    composer,
    Study,
    brief,
    exports,
    operate,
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
            "i18n",
            "common",
            "print",
            "gallery",
            "app",
            "pins",
            "comparison",
            "vector",
            "probe",
            "viewer",
            "switcher",
            "menu",
            "composer",
        )
    },
}


def signature(w, *, inputs_only=False):
    paths = []
    if not inputs_only:
        paths.extend((w.file, w.state, w.context))
        paths.extend(w.proposals.glob("*/proposal.json"))
    for name in ("raw", "scripts", "prepared"):
        paths.extend((w.root / name).rglob("*"))
    result = {}
    for p in paths:
        try:
            stat = p.lstat()
            result[p] = stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns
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


class Sidebar:
    """One read-only projection per open paper. Writes always recheck actual inputs."""

    def __init__(self):
        self.snapshot = self.decoded = None
        self.lock = threading.Lock()

    def document(self, study):
        """All callers hold the study lease and only read the returned document."""
        if not study.file.exists():
            return study.document()
        stat = study.file.lstat()
        key = stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns
        if self.decoded is None or self.decoded[0] != key:
            self.decoded = key, study.document()
        return self.decoded[1]

    def inputs(self, study, state, doc, gen):
        with self.lock:
            key = (
                study.root,
                gen,
                state["raw_files"],
                state["scripts"],
                state["tables"],
                state.get("equivalent_inputs"),
                state["grid"],
                signature(study, inputs_only=True),
            )
            if not self.snapshot or self.snapshot[0] != key:
                links = lineage.graph(state, doc)
                drift = lineage.detect_drift(study, state, doc, links)
                self.snapshot = (
                    key,
                    (
                        links,
                        drift,
                        lineage.untracked(study, state, links),
                        preflight.contract_errors(doc, gen, drift, state["grid"]),
                    ),
                )
            links, drift, untracked, errors = self.snapshot[1]
            live = [
                dict(
                    d,
                    locked_panels=sorted(
                        set(d["direct_panels"] + d["review_panels"]).intersection(
                            state["locked_panels"]
                        )
                    ),
                )
                if "locked_panels" in d
                else d
                for d in drift
            ]
            return links, live, untracked, errors


def checked_study(path):
    study = Study(path, view=Sidebar())
    state, _, doc, _ = study.snapshot()
    proposals.validate_grid(state["grid"], doc)
    return study, state["title"]


class Sidecar(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self, path, port=0):
        self.transition = threading.RLock()
        self.study_epoch = uuid4().hex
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

    @contextmanager
    def publishing(self, epoch):
        with self.transition:
            if epoch != self.study_epoch:
                raise project.Conflict("论文已切换，请刷新后重试。")
            yield

    def bound(self, expected=None):
        with self.transition:
            epoch = self.study_epoch
            if expected is not None and expected != epoch:
                raise project.Conflict("论文已切换，请刷新后重试。")
            return Study(
                self.study.root, publish=lambda: self.publishing(epoch), view=self.study.view
            )

    def switch(self, path, expected=None):
        if not isinstance(path, str) or not Path(path).expanduser().is_absolute():
            raise ValueError("请选择本机论文目录的绝对路径。")
        target, title = checked_study(path)
        with self.transition:
            if expected is not None and expected != self.study_epoch:
                raise project.Conflict("论文已切换，请刷新后重试。")
            recent.papers(target, title)
            return self.activate(target, title), title

    def activate(self, target, title):
        with self.transition:
            self.study, self.title = target, title
            self.study_epoch = uuid4().hex
            return self.study_epoch

    def run(self):
        # Keep loopback interactions responsive while CPU-heavy plotting lanes run.
        previous = sys.getswitchinterval()
        sys.setswitchinterval(0.0005)
        try:
            self.serve_forever()
        finally:
            sys.setswitchinterval(previous)

    def server_close(self):
        self.stopped.set()
        super().server_close()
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
        query = parse_qs(urlsplit(self.path).query)
        if "epoch" in query and query["epoch"] != [epoch]:
            raise project.Conflict("论文已切换，请刷新后重试。")
        (expected,) = query.get("v", [None])
        if route == "/api/panel_points":
            from .panel_points import panel_points

            (panel,) = query["panel"]
            (offset,) = query.get("offset", ["0"])
            return self.send(200, encode_json_line(panel_points(w, panel, expected, int(offset))))
        if route == "/api/derivation":
            from .derivation import cards

            (panel,) = query["panel"]
            (target,) = query["target"]
            return self.send(200, encode_json_line(cards(w, panel, target, expected)))
        if route == "/api/statistical-summary.md":
            from .statistical_report import summary

            (grid_hash,) = query.get("grid", [None])
            raw = summary(w, expected, grid_hash)["markdown"].encode()
            return self.send(200, raw, "text/markdown; charset=utf-8")
        if route == "/api/source-data.xlsx":
            from .source_data import download

            (grid_hash,) = query.get("grid", [None])
            return self.send(
                200,
                download(w, expected, grid_hash),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        if route == "/api/delivery/proof.pdf":
            return self.send(200, preflight.proof(w), "application/pdf")
        if route == "/api/state":
            return self.send(
                200,
                encode_json_line(dict(brief(w, sidebar=True, cache=w.view), study_epoch=epoch)),
            )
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
                raw = previews.svg(
                    w, self.server.renderer, item[:-4], expected, viewer="viewer" in query
                )
                if raw is None:
                    return self.send(204, b"")
                return self.send(200, raw, "image/svg+xml")
            case ["api", "preview", item] if item.endswith(".png"):
                return self.send(
                    200, previews.preview(w, self.server.renderer, item[:-4], expected), "image/png"
                )
            case ["api", "pdf", item] if item.endswith(".pdf") and len(item) > 4:
                raw = exports.panel_pdf(w, item[:-4], expected)
                if "viewport" in query:
                    (region,) = query["viewport"]
                    viewport = [int(n) for n in region.split(",")]
                    return self.send(200, self.server.renderer.pdf_view(raw, viewport), "image/png")
                return self.send(200, raw, "application/pdf")
        self.send_error(404)

    def post(self, parts):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 <= size <= 2**20 or self.headers.get_content_type() != "application/json":
            return self.send_error(400)
        data = decode_json(self.rfile.read(size)) if size else {}
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        epoch = data.pop("study_epoch", None)
        if not isinstance(epoch, str):
            raise project.Conflict("论文已切换，请刷新后重试。")
        if parts == ["api", "switch"]:
            result = dict(study_epoch=self.server.switch(data["path"], epoch)[0])
        else:
            result = self.mutate(self.server.bound(epoch), parts, data)
        self.send(200, encode_json_line(dict(ok=True, **result)))

    def mutate(self, study, parts, data):
        match parts:
            case ["api", "recent", "remove"]:
                return dict(recent=recent.papers(remove=data["path"]))
            case ["api", "milestone"]:
                req = dict(data, op="milestone")
            case ["api", "link"]:
                if data["format"] not in ("pdf", "svg"):
                    raise ValueError("Choose SVG or PDF.")
                with study.locked():
                    study.view_document(data["base_generation"])
                    path = exports.reveal(study, "link_" + data["format"], data["panel"])
                return dict(path=str(path))
            case ["api", "sync"]:
                req = dict(
                    op="sync",
                    base_generation=data["base_generation"],
                    restore_outputs=data.get("restore_outputs") is True,
                )
            case ["api", "reveal"]:
                path = exports.reveal(study, data["target"], data.get("figure"))
                command = ["/usr/bin/open"]
                if path.is_file():
                    command.append("-R")
                subprocess.run([*command, str(path)], check=True)
                return {}
            case ["api", "context"]:
                req = dict(data, op="context")
            case ["api", "lock"]:
                req = dict(op="context")
                if "base_generation" in data:
                    req["base_generation"] = data["base_generation"]
                if "panel" in data:
                    req["lock" if data["locked"] else "unlock"] = data["panel"]
                else:
                    req.update({k: data[k] for k in ("lock", "unlock") if k in data})
            case ["api", "plate", "export"]:
                return exports.page_export(study, data, self.server.renderer)
            case ["api", "plate"]:
                return composer.save(study, data)
            case ["api", "rebuild"]:
                req = dict(op="rebuild")
            case ["api", "preferences"]:
                if data.get("action") not in ("reset", "undo"):
                    raise ValueError("Use reset or undo.")
                req = dict(
                    op="propose",
                    kind="preference",
                    title="绘图偏好",
                    agent="SciPlot",
                    base_generation=data["base_generation"],
                    preference=dict(level=data["level"], action=data["action"]),
                )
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
                req = dict(
                    op=op,
                    proposal_id=key,
                    reason=data.get("reason", ""),
                    restore_missing=data.get("restore_missing"),
                )
            case ["api", "history", key, "rollback"]:
                req = dict(
                    op="rollback",
                    history_id=key,
                    base_generation=data["base_generation"],
                )
                if "base_grid_hash" in data:
                    req["base_grid_hash"] = data["base_grid_hash"]
            case ["api", "export_rebuttal"]:
                req = dict(data, op="export_rebuttal")
            case ["api", "export"]:
                req = dict(
                    op="export",
                    formats=data["formats"],
                    **{k: data[k] for k in ("base_generation", "base_grid_hash") if k in data},
                    archive=data.get("archive", False),
                    restore_missing=data.get("restore_missing"),
                )
            case ["api", "deliver"]:
                req = dict(data, op="deliver")
            case _:
                raise ValueError("Unknown workbench action.")
        return operate(study, req, renderer=self.server.renderer, interactive=True)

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
        response = mcp.reply(None, self.server.renderer, msg, self.server)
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
            ["api", "link"],
            ["api", "sync"],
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
        recent.papers(server.study, server.title)
        print(server.url, flush=True)
        if not no_open:
            webbrowser.open(server.url)
        try:
            server.run()
        except KeyboardInterrupt:
            return 0
    return 0
