"""One per-user MRU list shared by CLI and workbench processes."""

from contextlib import contextmanager
import os
from pathlib import Path
import tempfile

from sciplot_core.current import project
from .state import install, now, read


def temporary(folder):
    """Match path components, including the resolved macOS /private aliases."""
    root = Path(folder).expanduser().resolve()
    return ".tmp_verify" in root.parts or any(
        root.is_relative_to(Path(base).resolve())
        for base in (tempfile.gettempdir(), "/tmp", "/private/tmp", "/var/folders", "/var/tmp")
    )


def tracked(folder):
    return os.environ.get("SCIPLOT_NO_RECENT") != "1" and not temporary(folder)


def _active(rows):
    return [r for r in rows if (Path(r["path"]) / ".sciplot/study.json").is_file()]


def papers(study=None, title=None, *, remove=None):
    # Skip temporary opens before even creating the lock or reading other papers.
    if os.environ.get("SCIPLOT_NO_RECENT") == "1" or study and not tracked(study.root):
        return []
    root = Path.home() / ".sciplot"
    path = root / "recent.json"
    if study is None and remove is None:
        return _active(read(path)) if path.is_file() else []
    root.mkdir(mode=0o700, exist_ok=True)
    with project.directory_lock(root):
        old = read(path) if path.exists() else []
        rows = []
        if study:
            rows.append(dict(path=str(study.root), title=title, last_opened=now()))
        for item in _active(old):
            if item["path"] == remove or study and Path(item["path"]) == study.root:
                continue
            rows.append(item)
            if len(rows) == 10:
                break
        if rows != old:
            install(root, {path: rows})
        return rows


def latest():
    rows = papers()
    if not rows:
        raise ValueError("请用 sciplot serve 指定已有论文目录。")
    return rows[0]["path"]


def bound():
    """Pin an implicit stdio request to one selection, including A → B → A."""
    from .state import Study

    rows = papers()
    if not rows:
        raise ValueError("请用 sciplot serve 指定已有论文目录。")
    selection = rows[0]
    root = Path.home() / ".sciplot"

    @contextmanager
    def publish():
        with project.directory_lock(root):
            if papers()[:1] != [selection]:
                raise project.Conflict("论文已切换，请刷新后重试。")
            yield

    return Study(selection["path"], publish=publish)


def read_only_path(selector):
    """Never acquire a lock, repair stale entries or create an MRU file during preflight."""
    if selector and Path(selector).expanduser().is_absolute():
        return resolve(selector)
    active = papers()
    if not selector and active:
        return active[0]["path"]
    return _match(active, selector)


def resolve(selector):
    if not selector:
        return latest()
    path = Path(selector).expanduser()
    if path.is_absolute():
        return str(path.resolve())
    return _match(papers(), selector)


def _match(rows, selector):
    matches = [r["path"] for r in rows if selector in (r["title"], Path(r["path"]).name)]
    if len(matches) != 1:
        raise ValueError("Choose one recent title, folder name or absolute paper path.")
    return matches[0]
