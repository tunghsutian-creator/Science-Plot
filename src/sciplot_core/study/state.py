"""Atomic study metadata shared by CLI, sidecar and stdio clients."""

from contextlib import contextmanager
from datetime import UTC, datetime
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from sciplot_core.current import project
from sciplot_core.foundation.strict_json import decode_json

GUIDE = """<!-- sciplot-study-3 -->
# SciPlot 论文课题

在课题根目录先运行 `sciplot study . --request '{"op":"brief"}' --json`。
查看当前选中的图、样品、批注、上次驳回意见、置顶决策与 locked_panels。
检查 drift 和 untracked_files。改表前用 impact 查询影响及定稿锁。
保留 raw/ 原件。将清洗脚本和输出分别放在 scripts/ 和 prepared/，用 register 登记。
所有建图、改图、刷新和图组调整通过 propose 提交，等待用户在侧边栏比较并采纳。
不要代替用户解锁或采纳。不得直接改写 Paper.sciplot、figures/ 或 .sciplot/。
可用 sciplot mcp . 通过标准输入输出接入其他 AI 客户端。
"""
FOLDERS = (
    "raw",
    "scripts",
    "prepared",
    "figures",
    "delivery",
    ".sciplot",
    ".sciplot/proposals",
    ".sciplot/cache",
)


def now():
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or linked state file: {path.name}")
    return decode_json(path.read_bytes())


def install(root, replacements):
    """Caller holds the project lease. Restore earlier files on any failed swap."""
    staged, done = [], []
    with TemporaryDirectory(dir=root) as tmp:
        # Prepare every file before changing the first public path.
        for index, (target, data) in enumerate(replacements.items()):
            if target.is_symlink() or target.exists() and not target.is_file():
                raise ValueError(f"Expected a regular file: {target.name}")
            backup = Path(tmp) / f"old-{index}"
            if target.exists():
                os.link(target, backup)
            new = None
            if data is not None:
                new = Path(tmp) / f"new-{index}"
                raw = data if isinstance(data, bytes) else project.encode(data)
                with new.open("xb") as out:
                    if out.write(raw) != len(raw):
                        raise OSError("Incomplete study write.")
                    out.flush()
                    os.fsync(out.fileno())
            staged.append((target, new, backup))
        try:
            for target, new, backup in staged:
                if new is None:
                    target.unlink()
                else:
                    os.replace(new, target)
                done.append((target, backup))
            for parent in {p.parent for p in replacements}:
                fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        except BaseException:
            for target, backup in reversed(done):
                if backup.exists():
                    os.replace(backup, target)
                else:
                    target.unlink(missing_ok=True)
            raise


class Study:
    def __init__(self, path):
        self.root = Path(path).expanduser().resolve()
        self.meta = self.root / ".sciplot"
        self.file = self.root / "Paper.sciplot"
        self.state = self.meta / "study.json"
        self.context = self.meta / "context.json"
        self.proposals = self.meta / "proposals"

    def path(self, value, folder, *, exists=True):
        """Never follow symlinks, even through an intermediate directory."""
        path = Path(value)
        if path.is_absolute():
            path = path.relative_to(self.root)
        if len(path.parts) < 2 or path.parts[0] != folder or ".." in path.parts:
            raise ValueError(f"Expected a file inside {folder}/")
        full = self.root
        for part in path.parts:
            full /= part
            if full.is_symlink():
                raise ValueError(f"Linked paths are not allowed: {path}")
        if (exists or full.exists()) and not full.is_file():
            raise ValueError(f"Expected a regular file: {path}")
        return full

    def document(self):
        if self.file.is_symlink():
            raise ValueError("Paper.sciplot must be local.")
        return project.read(self.file) if self.file.exists() else (project.new(), None)

    @contextmanager
    def locked(self, *, init=False):
        if init:
            self.root.mkdir(exist_ok=True, parents=True)
        with project.directory_lock(self.root):
            if (
                not init
                and not self.meta.is_symlink()
                and read(self.state).get("format") != "sciplot-study-3"
            ):
                raise ValueError("Unsupported study format.")
            for name in FOLDERS:
                folder = self.root / name
                if folder.is_symlink():
                    raise ValueError(f"Linked study directory: {name}")
                if init:
                    folder.mkdir(exist_ok=True)
                if not folder.is_dir():
                    raise ValueError("Initialize the study first.")
            yield

    def init(self, title=None):
        with self.locked(init=True):
            files = {}
            if not self.state.exists():
                doc, _ = self.document()
                names = [f["name"] for f in doc["figures"]]
                files[self.state] = dict(
                    format="sciplot-study-3",
                    title=title or self.root.name,
                    raw_files={},
                    scripts={},
                    tables={},
                    locked_panels=[],
                    decisions=[],
                    grid=[
                        dict(id="Fig1", title="Figure 1", panels=names),
                        dict(id="SI", title="Supporting Information", panels=[]),
                    ],
                )
            elif read(self.state).get("format") != "sciplot-study-3":
                raise ValueError("Use a new paper directory for a 3.0 study.")
            if not self.context.exists():
                files[self.context] = dict(
                    selected_group="Fig1",
                    selected_panel=None,
                    selected_sample=None,
                    selected_proposal=None,
                    panel_notes={},
                    updated_at=now(),
                )
            guide = self.root / "AGENTS.md"
            if not guide.is_symlink() and (
                not guide.exists() or guide.read_bytes().startswith(b"<!-- sciplot-study-3 -->")
            ):
                files[guide] = GUIDE.encode()
            install(self.root, files)
        return dict(project_file=str(self.file), title=read(self.state)["title"])

    def snapshot(self):
        with self.locked():
            return read(self.state), read(self.context), *self.document()

    def focus(self, req):
        with self.locked():
            state, ctx = read(self.state), read(self.context)
            panels = {f["name"] for f in self.document()[0]["figures"]}
            locks = set(state["locked_panels"])
            for action in ("lock", "unlock"):
                if action in req:
                    names = req[action] if isinstance(req[action], list) else [req[action]]
                    if not set(names) <= panels:
                        raise ValueError("Select existing panels.")
                    (locks.update if action == "lock" else locks.difference_update)(names)
            state["locked_panels"] = sorted(locks)
            for key in ("selected_group", "selected_panel", "selected_sample", "selected_proposal"):
                if key in req:
                    if req[key] is not None and not isinstance(req[key], str):
                        raise ValueError("Use a name or null for focus.")
                    ctx[key] = req[key]
            notes = dict(req.get("panel_notes", {}))
            if "note" in req:
                notes[ctx["selected_panel"]] = req["note"]
            if not set(notes) <= panels or (
                ctx["selected_panel"] and ctx["selected_panel"] not in panels
            ):
                raise ValueError("Unknown panel.")
            if not all(isinstance(text, str) for text in notes.values()):
                raise ValueError("Use text for panel notes.")
            for name, text in notes.items():
                if text.strip():
                    ctx["panel_notes"][name] = text
                else:
                    ctx["panel_notes"].pop(name, None)
            decisions = {d["id"]: d for d in state["decisions"]}
            for item in req.get("decisions", []):
                key = item.get("id") or uuid4().hex
                text = item.get("text", decisions.get(key, {}).get("text"))
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("Supply decision text.")
                decisions[key] = dict(id=key, text=text, pinned=item.get("pinned", True))
            state["decisions"] = list(decisions.values())
            if req.keys() - {"op"}:
                ctx["updated_at"] = now()
                install(self.root, {self.state: state, self.context: ctx})
            return dict(
                context=ctx, locked_panels=state["locked_panels"], decisions=state["decisions"]
            )
