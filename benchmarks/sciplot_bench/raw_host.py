"""External preprocessing for synthetic work only. Nothing here ships with SciPlot."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from sciplot_core.study import daemon, recent

PYTHON = {
    "name": "python",
    "description": (
        "Run your own external Python 3 script (standard library and NumPy) from the study root. "
        "Provide the complete code. The host saves it at scripts/<name>.py. "
        "Each invocation starts with read-only raw/ and empty prepared/. "
        "Write plain CSV and JSON files directly in prepared/. Only a successful run replaces "
        "the previous outputs. No network, shell, user files or study metadata."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]{0,30}$"},
            "code": {"type": "string", "maxLength": 65536},
        },
        "required": ["name", "code"],
        "additionalProperties": False,
    },
}


def sandbox(folder, script):
    """Allow the interpreter and its libraries, with no checkout, credentials or subprocesses."""
    runtime = {str(Path(k).resolve()) for k in (sys.prefix, sys.base_prefix)}
    framework = Path(sys.base_prefix).parents[1]
    executable = str(Path(sys.executable).resolve())
    rules = [
        "(version 1)",
        "(deny default)",
        '(import "system.sb")',
        "(deny network* process-fork)",
        "(allow sysctl-read mach-lookup file-read-metadata signal (target self))",
        '(allow file-read* file-map-executable (literal "/usr/bin/env") (subpath "/System") (subpath "/usr/lib") (subpath "/usr/share") (subpath "/dev") (subpath "/private/var/db/dyld"))',
        '(allow file-write* (literal "/dev/null"))',
        f'(allow process-exec (literal "/usr/bin/env") (literal {json.dumps(executable)}) (literal {json.dumps(sys.base_prefix + "/Resources/Python.app/Contents/MacOS/Python")}))',
        f"(allow file-write* (subpath {json.dumps(str(folder / 'prepared'))}))",
    ]
    for path in sorted({*runtime, str(folder), str(framework)}):
        rules.append(f"(allow file-read* file-map-executable (subpath {json.dumps(path)}))")
        for parent in Path(path).parents:
            rules.append(f"(allow file-read* (literal {json.dumps(str(parent))}))")
    return [
        "/usr/bin/sandbox-exec",
        "-p",
        "\n".join(rules),
        "/usr/bin/env",
        "DYLD_FRAMEWORK_PATH=" + str(framework.parent),
        sys.executable,
        "-I",
        "-B",
        script,
    ]


def execute(root, name, code, *, trusted=False):
    if not (
        isinstance(name, str)
        and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,30}", name)
        and isinstance(code, str)
        and 0 < len(code) <= 65536
    ):
        raise ValueError("Supply a short script name without extension and complete Python code.")
    script = f"scripts/{name}.py"
    with TemporaryDirectory(dir=root.parent) as temp:
        folder = Path(temp).resolve()
        shutil.copytree(root / "raw", folder / "raw")
        (folder / "scripts").mkdir()
        out = folder / "prepared"
        out.mkdir()
        (folder / script).write_text(code)
        # Only the checked-in reference script runs without the macOS host sandbox.
        args = [sys.executable, "-I", "-B", script] if trusted else sandbox(folder, script)
        env = dict(
            PATH=os.defpath,
            HOME=str(folder),
            TMPDIR=str(folder),
            LANG="en_US.UTF-8",
            DYLD_FRAMEWORK_PATH=os.environ.get("DYLD_FRAMEWORK_PATH", ""),
        )
        proc = subprocess.run(
            args, cwd=folder, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=30
        )
        if proc.returncode:
            raise ValueError(
                f"Python exit {proc.returncode}: "
                + (proc.stderr or proc.stdout)[-2400:].decode(errors="replace")
            )
        files = sorted(out.iterdir())
        if (
            any(
                p.suffix.lower() not in {".csv", ".json"}
                or p.is_symlink()
                or not p.is_file()
                or p.stat().st_nlink != 1
                for p in files
            )
            or sum(p.stat().st_size for p in files) > 8 * 1024 * 1024
        ):
            raise ValueError("Use regular CSV/JSON files only (8 MiB total).")
        for existing in (root / "prepared").iterdir():
            existing.unlink()
        shutil.copyfile(folder / script, root / script)
        for p in files:
            shutil.copyfile(p, root / "prepared" / p.name)
        return dict(
            script=script,
            outputs=["prepared/" + p.name for p in files],
            stdout=proc.stdout[-3500:].decode(errors="replace"),
        )


def python_reply(trial, message, args):
    try:
        if trial.pending or trial.rejected or args.keys() != {"name", "code"}:
            raise ValueError("Supply name and code before submitting a proposal.")
        result = execute(trial.root, **args)
        failed = False
    except (ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
        result = {"message": str(exc)}
        failed = True
    return dict(
        jsonrpc="2.0",
        id=message["id"],
        result=dict(
            isError=failed,
            structuredContent=result,
            content=[dict(type="text", text=json.dumps(result, ensure_ascii=False))],
        ),
    )


def browser(url):
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1":
        raise ValueError("Only an isolated loopback workbench may open.")
    subprocess.run(
        ["node", str(Path(__file__).with_name("raw_browser.cjs")), url],
        check=True,
        timeout=30,
        stdout=subprocess.DEVNULL,
    )
    return True


@contextmanager
def workbench(root):
    """Treat one temporary paper as persistent. Only redirect the browser to Chromium."""
    if Path.home().resolve() != root.parent.resolve() or not recent.temporary(root):
        raise ValueError("Require an isolated synthetic HOME.")
    launch = daemon.ensure_running
    with (
        patch.dict(os.environ, SCIPLOT_NO_DAEMON="", SCIPLOT_NO_BROWSER="", SCIPLOT_NO_RECENT=""),
        patch.object(recent, "temporary", lambda p: Path(p).resolve() != root.resolve()),
        patch.object(daemon, "ensure_running", lambda *a, **kw: launch(*a, port=0, **kw)),
        patch.object(daemon.webbrowser, "open", browser),
    ):
        try:
            yield
        finally:
            daemon.stop()
            assert not daemon.status()["running"]


if __name__ == "__main__":
    from sciplot_core.study import mcp

    study = Path(sys.argv[1])
    with workbench(study):
        mcp.serve(study)
