"""Atomic study metadata shared by CLI, sidecar and stdio clients."""

from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from copy import deepcopy
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from sciplot_core.current import project
from sciplot_core.foundation.strict_json import decode_json

GUIDE = """<!-- sciplot-study-3 -->
# SciPlot 论文课题

在课题根目录先运行 `sciplot study . --request '{"op":"brief"}' --json`。
查看当前选中的图、样品、上次驳回意见、置顶决策与 locked_panels。
从 context.panel_notes 读整图批注，context.panel_pins 按图列出定点批注。
target 标识样品、坐标轴、图例或放大窗。x、y 为相对整张分图的 0–1 坐标，从左上向右、向下。采纳后更新分图的批注会自动消解。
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


def install(root, replacements, *, retire=(), private=False):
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
                    if private:
                        os.fchmod(out.fileno(), 0o600)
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
            for folder in retire:
                backup = Path(tmp) / folder.name
                os.replace(folder, backup)
                done.append((folder, backup))
            for parent in {p.parent for p, _ in done}:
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


def edit_pins(ctx, req):
    actions = req.keys() & {"add_pin", "update_pin", "remove_pin", "clear_pins"}
    if not actions:
        return
    name = ctx["selected_panel"]
    if not name or len(actions) != 1:
        raise ValueError("Select one panel and one pin operation.")
    action = actions.pop()
    data = req[action]
    pins = ctx["panel_pins"]
    rows = pins.setdefault(name, [])
    if action == "clear_pins":
        if data is not True:
            raise ValueError("Use clear_pins=true.")
        del pins[name]
        return
    if action in {"add_pin", "update_pin"}:
        fields = {"x", "y", "text"} if action == "add_pin" else {"id", "text"}
        if action == "add_pin" and isinstance(data, dict) and "target" in data:
            target = data["target"]
            if not isinstance(target, str) or not re.fullmatch(
                r"series-[\w.-]+|legend|axes|inset", target
            ):
                raise ValueError("Unknown SVG pin target.")
            fields.add("target")
        if not isinstance(data, dict) or data.keys() != fields:
            raise ValueError(f"Expected pin fields: {sorted(fields)}")
        text = data["text"]
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Supply pin text.")
    if action == "add_pin":
        if any(type(v) not in (int, float) or not 0 <= v <= 1 for v in (data["x"], data["y"])):
            raise ValueError("Pin coordinates must be within [0, 1].")
        rows.append(dict(data, id=uuid4().hex, created_at=now()))
        return
    key = data["id"] if action == "update_pin" else data
    pin = next((row for row in rows if row["id"] == key), None)
    if pin is None:
        raise ValueError("Unknown pin.")
    if action == "update_pin":
        pin["text"] = text
    else:
        rows.remove(pin)
        if not rows:
            del pins[name]


class Study:
    def __init__(self, path, *, publish=nullcontext, view=None):
        self.view = view
        self.publish = publish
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

    def view_document(self):
        return self.view.document(self) if self.view else self.document()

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
                    output_layout="exports-v1",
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
                    panel_pins={},
                    updated_at=now(),
                )
            guide = self.root / "AGENTS.md"
            if not guide.is_symlink():
                existing = guide.read_bytes() if guide.exists() else None
                if existing is None or (
                    existing.startswith(b"<!-- sciplot-study-3 -->") and existing != GUIDE.encode()
                ):
                    files[guide] = GUIDE.encode()
            if files:
                install(self.root, files)
        from . import recent

        title = read(self.state)["title"]
        recent.papers(self, title)
        return dict(project_file=str(self.file), title=title)

    def snapshot(self):
        with self.locked():
            return read(self.state), read(self.context), *self.document()

    def focus(self, req):
        with self.locked():
            state, ctx = read(self.state), read(self.context)
            original = deepcopy(ctx)
            panels = {f["name"] for f in self.view_document()[0]["figures"]}
            locks = set(state["locked_panels"])
            for action in ("lock", "unlock"):
                if action in req:
                    names = req[action] if isinstance(req[action], list) else [req[action]]
                    if not set(names) <= panels:
                        raise ValueError("Select existing panels.")
                    (locks.update if action == "lock" else locks.difference_update)(names)
            new_locks = sorted(locks)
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
            ctx.setdefault("panel_pins", {})
            edit_pins(ctx, req)
            decisions = {d["id"]: d for d in state["decisions"]}
            for item in req.get("decisions", []):
                key = item.get("id") or uuid4().hex
                text = item.get("text", decisions.get(key, {}).get("text"))
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("Supply decision text.")
                decisions[key] = dict(id=key, text=text, pinned=item.get("pinned", True))
            new_decisions = list(decisions.values())
            files = {}
            if ctx != original:
                ctx["updated_at"] = now()
                files[self.context] = ctx
            if new_locks != state["locked_panels"] or new_decisions != state["decisions"]:
                state.update(locked_panels=new_locks, decisions=new_decisions)
                files[self.state] = state
            if files:
                with self.publish():
                    install(self.meta, files)
            return dict(
                context=ctx, locked_panels=state["locked_panels"], decisions=state["decisions"]
            )
