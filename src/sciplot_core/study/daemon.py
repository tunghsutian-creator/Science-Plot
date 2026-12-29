"""One user-owned, loopback-only workbench. A failed wake never undoes a proposal."""

from contextlib import closing, contextmanager
import fcntl
from http.client import HTTPConnection, HTTPException
import hmac
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlencode
import webbrowser

from sciplot_core import __version__
from sciplot_core.foundation.strict_json import decode_json, encode_json_line
from . import recent
from .state import now, read

HOST = "127.0.0.1"
PORT = 47120
TIMEOUT = 12


def directory():
    root = Path.home() / ".sciplot"
    root.mkdir(mode=0o700, exist_ok=True)
    if root.is_symlink() or root.stat().st_uid != os.getuid():
        raise ValueError("Expected a private local SciPlot directory.")
    return root


@contextmanager
def lease(name, *, block=True):
    # Serialize launchers independently of the child's lifetime lease and the MRU lock.
    fd = os.open(directory() / name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if block else fcntl.LOCK_NB))
        yield
    finally:
        os.close(fd)


def instance():
    path = directory() / "workbench.json"
    try:
        with lease("workbench.lock", block=False):
            # No owner. Never contact a recycled port or signal a PID in a stale file.
            path.unlink(missing_ok=True)
            return None
    except BlockingIOError:
        if not path.exists():
            return None
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Insecure workbench state.")
    cfg = read(path)
    port = cfg["port"]
    if (
        cfg["host"] != HOST
        or type(port) is not int
        or not 0 < port <= 65535
        or cfg["url"] != f"http://{HOST}:{port}"
        or not cfg["token"]
    ):
        raise ValueError("Invalid local workbench state.")
    return cfg


def request(cfg, action, data=None):
    # Direct HTTPConnection deliberately bypasses proxies and never follows redirects.
    conn = HTTPConnection(HOST, cfg["port"], timeout=TIMEOUT)
    try:
        if data is None:
            challenge = secrets.token_hex(16)
            conn.request("GET", "/api/health", headers={"X-SciPlot-Challenge": challenge})
        else:
            conn.request(
                "POST",
                "/api/" + action,
                encode_json_line(data),
                {"Content-Type": "application/json", "Authorization": "Bearer " + cfg["token"]},
            )
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"Workbench {action} failed ({response.status}).")
        result = decode_json(response.read(65536))
        if data is None:
            proof = hmac.digest(cfg["token"].encode(), challenge.encode(), "sha256").hex()
            if (
                result.get("pid") != cfg["pid"]
                or result.get("url") != cfg["url"]
                or not hmac.compare_digest(response.getheader("X-SciPlot-Proof", ""), proof)
            ):
                raise ValueError("Unrecognized workbench instance.")
        return result
    finally:
        conn.close()


def status():
    with lease("workbench.control"):
        cfg = instance()
        if not cfg:
            return dict(running=False)
        return dict(request(cfg, "health"), running=True)


def shutdown(cfg):
    request(cfg, "stop", {})
    end = time.monotonic() + TIMEOUT
    while True:
        try:
            with lease("workbench.lock", block=False):
                return
        except BlockingIOError:
            pass
        if time.monotonic() > end:
            raise TimeoutError("Workbench is still shutting down.")
        time.sleep(0.04)


def stop():
    with lease("workbench.control"):
        if cfg := instance():
            request(cfg, "health")
            shutdown(cfg)
    return dict(running=False)


def launch(root, port):
    child = subprocess.Popen(
        [
            sys.executable,
            "-B",
            "-P",
            *(["-S"] if sys.flags.no_site else []),
            "-m",
            "sciplot_core.study.daemon",
            str(root),
            str(port),
        ],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    threading.Thread(target=child.wait, daemon=True).start()
    end = time.monotonic() + TIMEOUT
    while child.poll() is None:
        if cfg := instance():
            return cfg
        if time.monotonic() > end:
            # This is the child just spawned by this process, never a PID read from disk.
            child.terminate()
            raise TimeoutError("Workbench startup timed out.")
        time.sleep(0.04)
    raise OSError("Workbench could not start. Check the study and local port.")


def ensure_running(root, proposal_id=None, panel=None, *, port=PORT):
    if os.environ.get("SCIPLOT_NO_DAEMON") == "1":
        raise ValueError("SCIPLOT_NO_DAEMON=1 disables background workbenches.")
    paper = str(Path(root).expanduser().resolve())
    with lease("workbench.control"):
        cfg = instance()
        if cfg:
            health = request(cfg, "health")
            if tuple(map(int, health["version"].split("."))) < tuple(
                map(int, __version__.split("."))
            ):
                shutdown(cfg)
                cfg = None
        started = not cfg
        if started:
            cfg = launch(paper, port)
        try:
            if started:
                request(cfg, "health")
            focused = request(cfg, "focus", dict(paper=paper, proposal_id=proposal_id, panel=panel))
        except Exception:
            if started:
                shutdown(cfg)
            raise
        params = dict(paper=paper)
        if proposal_id:
            params["proposal"] = proposal_id
        if panel:
            params["panel"] = panel
        return dict(
            running=True,
            pid=cfg["pid"],
            url=cfg["url"],
            started=started,
            first=focused["first"],
            workbench_url=cfg["url"] + "/?" + urlencode(params),
        )


def wake(study, data, *, explicit=False):
    # Enrich the caller's receipt only. Never change the sealed private proposal.
    key = data.get("proposal_id")
    panels = data.get("panels", ())
    if explicit and data.get("reviews"):
        key = data["reviews"][0]["proposal_id"]
        panels = data["reviews"][0]["panels"]
    if key and not study.file.exists() and not (study.meta / "history/index.json").exists():
        data["first_review_guide"] = True
    if os.environ.get("SCIPLOT_NO_DAEMON") == "1" or not recent.tracked(study.root):
        return
    try:
        current = recent.papers()
        if not current or current[0]["path"] != str(study.root):
            recent.papers(study, read(study.state)["title"])
        result = ensure_running(
            study.root, proposal_id=key, panel=data.get("focus_panel") or next(iter(panels), None)
        )
        data.update(workbench_url=result["workbench_url"], workbench_opened=False)
        if (explicit or result["started"] or result["first"]) and os.environ.get(
            "SCIPLOT_NO_BROWSER"
        ) != "1":
            data["workbench_opened"] = bool(webbrowser.open(result["workbench_url"]))
    except (
        OSError,
        HTTPException,
        ValueError,
        KeyError,
        TypeError,
        webbrowser.Error,
        subprocess.SubprocessError,
    ):
        data["workbench_error"] = "Open the study with sciplot serve."


def manage(mode, path=None, port=PORT, no_open=False):
    if mode == "status":
        return status()
    if mode == "stop":
        return stop()
    from .server import checked_study

    study, title = checked_study(path or recent.latest())
    if os.environ.get("SCIPLOT_NO_DAEMON") != "1":
        recent.papers(study, title)
    receipt = ensure_running(study.root, port=port)
    if not no_open and os.environ.get("SCIPLOT_NO_BROWSER") != "1":
        webbrowser.open(receipt["workbench_url"])
    return receipt


def run(root, port):
    from .server import Sidecar

    if os.environ.get("SCIPLOT_NO_DAEMON") == "1":
        raise ValueError("Background workbenches disabled.")
    os.umask(0o077)
    path = directory() / "workbench.json"
    with lease("workbench.lock", block=False):
        logfile = path.with_suffix(".log")
        if logfile.is_symlink():
            raise ValueError("Linked workbench log.")
        with closing(RotatingFileHandler(logfile, maxBytes=256 * 1024, backupCount=2)) as out:
            logger = logging.getLogger("sciplot.workbench")
            logger.addHandler(out)
            logger.setLevel(logging.INFO)
            out.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            token = secrets.token_urlsafe(32)
            with Sidecar(root, port, token=token) as server:
                cfg = dict(
                    pid=os.getpid(),
                    host=HOST,
                    port=server.server_port,
                    url=server.url,
                    token=token,
                    started_at=now(),
                )
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
                    f.write(encode_json_line(cfg))
                os.replace(f.name, path)
                logger.info("started on %s", server.url)
                try:
                    server.run()
                finally:
                    path.unlink(missing_ok=True)
                    logger.info("stopped")


if __name__ == "__main__":
    run(sys.argv[1], int(sys.argv[2]))
