"""Optional loopback view of one study, with a per-session capability URL."""

from collections import OrderedDict
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import secrets
from select import select
import stat
import time
from threading import BoundedSemaphore, Event, Lock
from urllib.parse import quote, unquote
import webbrowser

from sciplot_core.foundation.strict_json import decode_json, encode_json_line
from . import (
    INDEX,
    PAGE,
    _exclusive,
    archive,
    board,
    canvas,
    discuss,
    handle,
    inbox,
    paper,
    redraw,
    view,
)

_IDLE_SECONDS = 3600
_LIVE_INTERVAL = 0.125
_LIVE_HEARTBEAT = 12
_LIVE_LIMIT = 16
_CHANGE_LIMITS = {
    "board": 8192,
    "canvas": 256 * 1024,
    "discussion": 8192,
    "selection": 8192,
    "redraw": 1024,
    "trace": 1024,
    "impact": 32768,
}
_RENDER_SLOTS = BoundedSemaphore(2)
_INLINE = {
    ".md": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


@contextmanager
def _open(path):
    """Open each component relative to its pinned parent, never following links."""
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("无效的资料位置")
    flags = os.O_RDONLY | os.O_NOFOLLOW
    parent = os.open("/", flags | os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent)
            os.close(parent)
            parent = child
        fd = os.open(path.name, flags | os.O_NONBLOCK, dir_fd=parent)
    finally:
        os.close(parent)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o111 or info.st_nlink != 1:
            raise ValueError("仅可读取普通资料文件")
        yield stream, info


def _index(folder):
    with _open(folder / INDEX) as (src, _):
        state = decode_json(src.read())
    if state["format"] != 1:
        raise ValueError("未知课题格式")
    return state


def _decode(value):
    # One encodeURIComponent string, including any slashes in the logical key.
    if not re.fullmatch(r"(?:[a-zA-Z0-9_!~*'().-]|%[0-9a-fA-F]{2})+", value):
        raise ValueError("文件名编码无效")
    return unquote(value, errors="strict")


def _document(folder, state, kind, key):
    parts = key.split("/")
    if (
        len(parts) < 2
        or not key.isprintable()
        or "\\" in key
        or any(not p or p.startswith(".") for p in parts)
        or Path(key).suffix.lower() not in view._DOCUMENTS
    ):
        raise ValueError("资料不可用")
    if kind == "source":
        meta = state["files"][key]
        config = state["config"]
        alias = parts[0]
        if alias == inbox.NAME and config.get("inbox") is True:
            base = folder / inbox.NAME
        else:
            base = Path(config["roots"][alias])
        return base.joinpath(*parts[1:]), meta
    # Verify this snapshot only. Neighbouring files and the internal manifest
    # are not attachments, even when they have a permitted extension.
    if len(parts) == 2 and parts[0] == "绘图数据" and kind == "archive":
        from . import plotdata

        for rec in archive.history(folder):
            if rec["path"] in state["receipts"]:
                for row in rec.get("relay", {}).get("plot_data", []):
                    if row["path"] == key:
                        f = folder / key
                        st = f.lstat()
                        if not plotdata.intact(folder, row):
                            continue
                        return f, dict(
                            size=st.st_size,
                            mtime_ns=st.st_mtime_ns,
                            ctime_ns=st.st_ctime_ns,
                        )
        raise ValueError("绘图表需核对，请刷新后再试")
    entry = Path(*parts[:3])
    if parts[0] == "成果" and str(entry / "回执.md") in state["receipts"]:
        record = archive._read(folder, folder / entry)
        if key == record["path"] or any(f["path"] == key for f in record["files"]):
            return folder / key, None
    raise ValueError("未找到归档资料")


def _stamp(path):
    st = path.lstat()
    return st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size


class _PreviewCache:
    """One session's rendered PNGs only. Authorize and read the source on every GET."""

    def __init__(self, max_bytes=48 * 1024 * 1024, max_entries=32):
        self._max_bytes = max_bytes
        self._max_entries = max_entries
        self._size = 0
        self._items = OrderedDict()
        self._lock = Lock()
        self._miss = Lock()

    def close(self):
        with self._lock:
            self._max_bytes = 0  # No late insertion by a finishing HTTP thread.
            self._items.clear()
            self._size = 0

    def _get(self, key):
        with self._lock:
            if key in self._items:
                self._items.move_to_end(key)
                return self._items[key]
            return None

    def render(self, raw, suffix, expected=None):
        from . import preview

        digest = sha256(raw).hexdigest()
        if expected is not None and digest != expected:
            raise ValueError("素材已变动，请刷新课题")
        key = suffix, digest
        if (cached := self._get(key)) is not None:
            return cached
        # Rasterization is already serialized. Collapse simultaneous misses
        # without making hits wait for an unrelated page to finish drawing.
        with self._miss:
            if (cached := self._get(key)) is not None:
                return cached
            result = preview.render(raw, suffix)
            with self._lock:
                if len(result) <= self._max_bytes and self._max_entries:
                    while (
                        self._size + len(result) > self._max_bytes
                        or len(self._items) >= self._max_entries
                    ):
                        self._size -= len(self._items.popitem(last=False)[1])
                    self._items[key] = result
                    self._size += len(result)
            return result


class _Server(ThreadingHTTPServer):
    def __init__(self, folder):
        folder = Path(folder).expanduser()
        archive._check_links(folder)
        self.folder = folder.resolve(strict=True)
        config = _index(self.folder)["config"]
        self.roots = config["roots"]
        self.directories = {self.folder: self.folder.stat()}
        if config.get("inbox") is True:
            drop = self.folder / inbox.NAME
            self.directories[drop] = drop.lstat()
        self.stopping = Event()
        self.previews = _PreviewCache()
        self.redraws = redraw.Session(self.folder)
        self.live_slots = BoundedSemaphore(_LIVE_LIMIT)
        super().__init__(("127.0.0.1", 0), _Request)
        self.authority = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.authority
        self.prefix = "/" + secrets.token_urlsafe(32) + "/"
        self.url = self.origin + self.prefix
        self.last_access = time.monotonic()

    def server_close(self):
        self.stopping.set()
        self.previews.close()
        self.redraws.close()
        super().server_close()

    def check_directories(self):
        # A URL for an old window must not silently switch to a new study.
        archive._check_links(self.folder)
        for path, expected in self.directories.items():
            if not stat.S_ISDIR(expected.st_mode) or not os.path.samestat(
                expected, path.lstat()
            ):
                raise ValueError("课题目录已被替换，请重新打开课题")


class _Request(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, *args):
        # Access logs would disclose the session URL and file names.
        pass

    def _headers(self, status, mime, length, document=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        if length is None:
            self.close_connection = True
            self.send_header("Connection", "close")
        else:
            self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        policy = "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        if document is not None:
            policy += "; default-src 'none'; sandbox"
            mode = "inline" if document.suffix.lower() in _INLINE else "attachment"
            self.send_header(
                "Content-Disposition",
                f"{mode}; filename*=UTF-8''{quote(document.name, safe='')}",
            )
        self.send_header("Content-Security-Policy", policy)
        self.end_headers()

    def _json(self, value, status=200):
        data = encode_json_line(value)
        self._headers(status, "application/json; charset=utf-8", len(data))
        self.wfile.write(data)

    def send_error(self, code, message=None, explain=None):
        # Do not reflect malformed request lines or protocol errors as HTML.
        self._json(dict(ok=False, message="无效的本机请求"), code)

    def _authorized(self):
        host = self.headers.get_all("Host", [])
        origin = self.headers.get_all("Origin", [])
        site = self.headers.get_all("Sec-Fetch-Site", [])
        return (
            host == [self.server.authority]
            and (
                origin == [self.server.origin] or (not origin and self.command == "GET")
            )
            and site in ([], ["none"], ["same-origin"])
            and self.requestline.split()[1] == self.path
            and self.path.startswith(self.server.prefix)
        )

    def _download(self, folder, state, kind, encoded):
        path, meta = _document(folder, state, kind, _decode(encoded))
        with _open(path) as (src, info):
            if meta is not None and any(
                meta[k] != getattr(info, "st_" + k)
                for k in ("size", "mtime_ns", "ctime_ns")
            ):
                raise ValueError("资料已变化，请先刷新课题")
            size = info.st_size
            mime = _INLINE.get(path.suffix.lower(), "application/octet-stream")
            self._headers(200, mime, size, path)
            while size and (chunk := src.read(min(size, 1024 * 1024))):
                self.wfile.write(chunk)
                size -= len(chunk)

    def _preview(self, folder, state, encoded):
        from . import preview

        key = _decode(encoded)
        match = re.fullmatch(r"@redraw/([0-9a-f]{64})\.png", key)
        if match:
            try:
                png = self.server.redraws.image(match[1], state["generation"])
            except board.Conflict as exc:
                return self._json(dict(ok=False, message=str(exc)), 409)
            self._headers(200, "image/png", len(png))
            return self.wfile.write(png)
        suffix = Path(key).suffix.lower()
        if suffix not in canvas.SUFFIXES:
            raise ValueError("该格式不能用于拼图")
        kind = "archive" if key.startswith("成果/") else "source"
        path, meta = _document(folder, state, kind, key)
        with _RENDER_SLOTS:
            with _open(path) as (stream, info):
                if info.st_size > preview.MAX_BYTES:
                    raise ValueError("素材过大，请先生成轻量预览")
                if meta is not None and any(
                    meta[k] != getattr(info, "st_" + k)
                    for k in ("size", "mtime_ns", "ctime_ns")
                ):
                    raise ValueError("素材已变动，请刷新课题")
                raw = stream.read(preview.MAX_BYTES + 1)
                if (
                    len(raw) != info.st_size
                    or os.fstat(stream.fileno()).st_ctime_ns != info.st_ctime_ns
                ):
                    raise ValueError("素材读取中有改动，请刷新")
            expected = meta.get("sha256") if meta is not None else None
            content = self.server.previews.render(raw, suffix, expected)
            self._headers(200, "image/png", len(content))
            self.wfile.write(content)

    def _change_request(self, length, route):
        types = self.headers.get_all("Content-Type", [])
        if len(types) != 1 or not re.fullmatch(
            r'application/json(?:\s*;\s*charset=(?:utf-8|"utf-8"))?', types[0], re.I
        ):
            raise ValueError("请使用 UTF-8 编码的 JSON 提交")
        body = self.rfile.read(length)
        if len(body) != length:
            raise ValueError("请求不完整，请重新提交")
        try:
            fields = decode_json(body.decode("utf-8"))
        except (ValueError, RecursionError) as exc:
            raise ValueError("请求不是有效的 JSON") from exc
        if route in ("trace", "impact"):
            query = {"number", "panel"} if route == "trace" else {"key"}
            if (
                not isinstance(fields, dict)
                or fields.keys() != query | {"generation"}
                or not all(isinstance(v, str) for v in fields.values())
            ):
                raise ValueError("请检查分图或资料查询参数")
            return dict(op=route, **fields)
        if route == "redraw":
            if not isinstance(fields, dict) or "op" in fields:
                raise ValueError("请检查重绘请求")
            return dict(op="redraw", **fields)
        if route == "selection":
            # WebMCP can preview placements. Only the local confirmation button
            # sends accept. The study revalidates the full selection under lock.
            if (
                not isinstance(fields, dict)
                or fields.keys()
                != {"number", "generation", "labels", "moves", "action"}
                or fields["action"] not in ("preview", "accept")
            ):
                raise ValueError("圈选只接受预览或采纳指定分图的排布")
            return dict(op="selection", **fields)
        if route == "discussion":
            # Posting a question never gives the browser the AI reply capability.
            if not isinstance(fields, dict):
                raise ValueError("请检查画布讨论的字段")
            action = fields.get("action")
            if action not in ("ask", "accept", "dismiss"):
                raise ValueError("仅支持提问、采纳和放弃")
            required = {"number", "generation", "action"}
            required.update({"text", "labels"} if action == "ask" else {"id"})
            if fields.keys() != required:
                raise ValueError("请检查画布讨论的字段")
            return dict(op="discuss", **fields)
        if route == "canvas":
            if (
                not isinstance(fields, dict)
                or "tiles" not in fields
                or fields.keys()
                - {"number", "generation", "aspect", "tiles", "reference"}
            ):
                raise ValueError("请检查拼图草稿的字段")
            return dict(op="canvas", **fields)
        if (
            not isinstance(fields, dict)
            or "action" not in fields
            or fields.keys() - board.FIELDS
        ):
            raise ValueError("请检查待办操作的字段")
        return dict(op="board", **fields)

    def _live_frame(self, number):
        # Index replacement is atomic. Never hold the writer lock while waiting
        # for an event or sending to a potentially slow client.
        folder = self.server.folder
        with _exclusive(folder):
            self.server.check_directories()
            stamp = _stamp(folder / INDEX)
            state = _index(folder)
            config = state["config"]
            if config["roots"] != self.server.roots:
                raise ValueError("资料目录已变化，请重新打开课题")
            with _open(folder / PAGE) as (src, _):
                if sha256(src.read()).hexdigest() != state["outputs"][PAGE]:
                    raise ValueError("请先恢复生成的首页")
        figure = canvas._figure(config, number)
        payload = dict(
            generation=state["generation"],
            number=number,
            canvas=canvas.state(config, number, state["files"]),
            discussion=discuss.state(config, number, state["files"]),
            title=figure["title"],
            panels=figure["panels"] or [dict(label="", text=figure["title"])],
        )
        return stamp, b"data: " + encode_json_line(payload) + b"\n"

    def _live(self, number):
        if not self.server.live_slots.acquire(blocking=False):
            return self.send_error(503)
        try:
            stamp, frame = self._live_frame(number)
            self._headers(200, "text/event-stream; charset=utf-8", None)
            try:
                self.wfile.write(frame)
                due = time.monotonic() + _LIVE_HEARTBEAT
                while not self.server.stopping.wait(_LIVE_INTERVAL):
                    # A closed tab (or unexpected pipelined input) ends this GET.
                    if select([self.connection], [], [], 0)[0]:
                        return
                    self.server.check_directories()
                    if _stamp(self.server.folder / INDEX) != stamp:
                        stamp, frame = self._live_frame(number)
                        self.wfile.write(frame)
                    elif time.monotonic() >= due:
                        self.wfile.write(b": keepalive\n\n")
                    else:
                        continue
                    due = time.monotonic() + _LIVE_HEARTBEAT
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                # After the 200 response, a new HTTP error would corrupt the stream.
                # Let EventSource reconnect and revalidate the session.
                return
        finally:
            self.server.live_slots.release()

    def _dispatch(self):
        if not self._authorized():
            return self.send_error(403)
        route = self.path[len(self.server.prefix) :]
        post = self.command == "POST"
        file = re.fullmatch(r"file/(source|archive)/([^/]+)", route)
        thumb = re.fullmatch(r"preview/([^/]+)", route)
        watch = re.fullmatch(r"live/([Ss]?[1-9][0-9]{0,3})", route)
        if (
            post and route not in ("upload", "refresh") and route not in _CHANGE_LIMITS
        ) or (not post and route and not file and not thumb and not watch):
            return self.send_error(404)
        lengths = self.headers.get_all("Content-Length", [])
        if "Transfer-Encoding" in self.headers or len(lengths) > 1:
            return self.send_error(400)
        if route == "upload" or route in _CHANGE_LIMITS:
            if not lengths:
                return self.send_error(411)
            if not re.fullmatch("[0-9]{1,19}", lengths[0]):
                return self.send_error(400)
            length = int(lengths[0])
            if route in _CHANGE_LIMITS:
                if length > _CHANGE_LIMITS[route]:
                    return self._json(dict(ok=False, message="提交内容过长"), 413)
                request = self._change_request(length, route)
            elif length > inbox.MAX_BYTES:
                return self._json(
                    dict(ok=False, message="单个文件不能超过 512 MiB"), 413
                )
        elif lengths not in ([], ["0"]):
            return self.send_error(400)

        folder = self.server.folder
        self.server.check_directories()
        self.server.last_access = time.monotonic()
        if watch:
            return self._live(paper._number(watch[1]))
        if route in ("", "refresh"):
            reply = handle(folder, {"op": "sync"})
        # Do not race a CLI operation publishing the page and index in sequence.
        with _exclusive(folder):
            state = _index(folder)
            if state["config"]["roots"] != self.server.roots:
                raise ValueError("资料目录已变化，请重新打开课题")
            with _open(folder / PAGE) as (src, _):
                page = src.read()
        if sha256(page).hexdigest() != state["outputs"][PAGE]:
            return self._json(
                dict(ok=False, message="首页已被手动修改，请先恢复生成的首页"), 409
            )
        if thumb:
            return self._preview(folder, state, thumb[1])
        if file:
            return self._download(folder, state, *file.groups())
        if route in _CHANGE_LIMITS:
            try:
                if route == "redraw":
                    reply = handle(
                        folder, request, browser=True, redraws=self.server.redraws
                    )
                else:
                    reply = handle(folder, request, browser=True)
            except board.Conflict as exc:
                return self._json(dict(ok=False, message=str(exc)), 409)
        if route == "upload":
            names = self.headers.get_all("X-Filename", [])
            if state["config"].get("inbox") is not True:
                return self._json(dict(ok=False, message="当前课题未启用收件箱"), 403)
            if len(names) != 1:
                return self.send_error(400)
            reply = inbox.ingest(folder, _decode(names[0]), self.rfile, length)
        if post:
            return self._json(dict(ok=True, **reply))
        self._headers(200, "text/html; charset=utf-8", len(page))
        self.wfile.write(page)

    def do_GET(self):
        try:
            self._dispatch()
        except (ConnectionError, TimeoutError):
            return
        except ValueError as exc:
            message = str(exc)
            if self.path == self.server.prefix + "board" and message.isascii():
                message = "课题校验失败，请检查资料和归档记录后重试"
            self._json(dict(ok=False, message=message), 400)
        except (OSError, KeyError, TypeError, AttributeError):
            self._json(dict(ok=False, message="资料不可用，请检查课题并刷新"), 404)

    do_POST = do_GET


def serve(folder: Path, *, open_browser=True):
    """Print the private launch URL once and close after an hour without use."""
    with _Server(folder) as server:
        print(server.url, flush=True)
        if open_browser:
            webbrowser.open(server.url)
        server.timeout = 10
        try:
            while time.monotonic() - server.last_access < _IDLE_SECONDS:
                server.handle_request()
        except KeyboardInterrupt:
            pass
