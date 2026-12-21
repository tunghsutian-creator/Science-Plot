"""One per-user MRU list shared by CLI and workbench processes."""

from pathlib import Path

from sciplot_core.current import project
from .state import install, now, read


def papers(study=None, title=None):
    root = Path.home() / ".sciplot"
    root.mkdir(mode=0o700, exist_ok=True)
    path = root / "recent.json"
    with project.directory_lock(root):
        old = read(path) if path.exists() else []
        rows = []
        if study:
            rows.append(dict(path=str(study.root), title=title, last_opened=now()))
        for item in old:
            folder = Path(item["path"])
            if study and folder == study.root:
                continue
            if (folder / ".sciplot/study.json").is_file():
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
