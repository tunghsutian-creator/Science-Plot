"""Atomic study metadata shared by CLI, sidecar and stdio clients."""

from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from copy import deepcopy
from math import isfinite
import os
from sciplot_core.current.addresses import catalog
from pathlib import Path
from .regions import validate_box, validate_segment
from .transaction import install as install, recover
from uuid import uuid4

from sciplot_core.current import project
from sciplot_core.foundation.strict_json import decode_json

GUIDE = """<!-- sciplot-study-3 -->
# SciPlot 论文课题

在课题根目录先运行 `sciplot study . --request '{"op":"brief"}' --json`。
查看当前选中的图、样品、上次驳回意见、置顶决策与 locked_panels。
从 context.panel_notes 读整图批注，context.panel_pins 按图列出点选与框选批注。框选的 data_box 是数据区间，view_relative_box.box 可用于插图 placement.box。
target 标识样品、坐标轴、图例或放大窗。x、y 为相对整张分图的 0–1 坐标，从左上向右、向下。用 scope=revision_queue 汇总全稿。待审图按 proposal_id 分组。图名唯一时可直接返修。歧义时按 repair 选定待审 ID 或审定代次，更新后用新 ID 继续待审。采纳修订后默认归档该图已审阅的批注，部分处理用 resolve_pins 指定 ID。
检查 drift 和 untracked_files。改表前用 impact 查询影响及定稿锁。
干净 CSV/XLSX 可直接引用课题内相对路径。保留原件和 raw/。将清洗脚本和输出分别放在 scripts/ 和 prepared/，用 register 登记。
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


def edit_notes(ctx, req, figures):
    panels = {f["name"] for f in figures}
    notes = dict(req.get("panel_notes", {}))
    if "note" in req:
        current = ctx["panel_notes"].get(ctx["selected_panel"], "")
        if req.get("base_note", current) != current and req["note"] != current:
            raise project.Conflict("整图批注已更新，请刷新后重试。")
        notes[ctx["selected_panel"]] = req["note"]
    if not set(notes) <= panels or (ctx["selected_panel"] and ctx["selected_panel"] not in panels):
        raise ValueError("Unknown panel.")
    if not all(isinstance(text, str) for text in notes.values()):
        raise ValueError("Use text for panel notes.")
    for name, text in notes.items():
        if text.strip():
            ctx["panel_notes"][name] = text
        else:
            ctx["panel_notes"].pop(name, None)
    ctx.setdefault("panel_pins", {})
    edit_pins(ctx, req, figures)


def edit_pins(ctx, req, figures):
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
        if action == "add_pin" and isinstance(data, dict):
            figure = next(f for f in figures if f["name"] == name)
            ast = figure["declaration"]
            target = data.get("target", "panel")
            objects = catalog(ast)
            if not isinstance(target, str) or target not in objects:
                raise ValueError("Unknown SVG pin target.")
            fields.update(data.keys() & {"target", "at_mm", "kind"})
            if data.get("kind", "point") == "box":
                validate_box(data, objects, ast["layout"])
                fields.update(
                    data.keys()
                    & {"box", "box_mm", "targets_in_box", "view_relative_box", "data_box"}
                )
                if "label_row" in data or "data_at" in data:
                    raise ValueError("Use data_box for a region.")
            elif data.get("kind", "point") == "point":
                fields.update(data.keys() & {"data_at"})
            else:
                raise ValueError("Use point or box for pin kind.")

            if "label_row" in data:
                row = data["label_row"]
                labels = objects[target].get("point_labels", {}).get("labels", [])
                if type(row) is not int or not 0 <= row < len(labels):
                    raise ValueError("Unknown point label row.")
                fields.add("label_row")

            def numeric(v):
                return type(v) in (int, float) and isfinite(v)

            if "at_mm" in data:
                coords = data["at_mm"]
                if (
                    not isinstance(coords, list)
                    or len(coords) != 2
                    or not all(numeric(x) for x in coords)
                    or any(
                        not numeric(data.get(k))
                        or abs(coords[i] - data[k] * ast["layout"][size]) > 0.01
                        for i, (k, size) in enumerate((("x", "width_mm"), ("y", "height_mm")))
                    )
                ):
                    raise ValueError("Pin millimetres must match panel coordinates.")
            if "data_at" in data:
                point = data["data_at"]
                if (
                    not isinstance(point, dict)
                    or point.keys() != {"x", "y", "view_id"}
                    or not all(numeric(point[k]) for k in "xy")
                    or not any(
                        v["id"] == point["view_id"]
                        and not {"coordinate", "media", "waterfall", "record_plot"} & v.keys()
                        for v in ast["views"]
                    )
                ):
                    raise ValueError("Expected finite Cartesian data coordinates.")
            if coords := data.get("data_at", data.get("data_box")):
                if "axis_break" in objects["view:" + coords["view_id"]]:
                    validate_segment(figure, data, coords)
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
    if req.get("base_pin_text", pin["text"]) != pin["text"]:
        raise project.Conflict("定点批注已更新，请刷新后重试。")
    if action == "update_pin":
        pin["text"] = text
    else:
        rows.remove(pin)
        if not rows:
            del pins[name]


def initial_context(state):
    return dict(
        selected_group=state["grid"][0]["id"],
        selected_panel=None,
        selected_sample=None,
        selected_proposal=None,
        panel_notes={},
        panel_pins={},
        updated_at=now(),
    )


def direct_table(value):
    """Only ordinary relative data files outside the managed input tree."""
    path = Path(value)
    if (
        not path.parts
        or path.is_absolute()
        or "\x00" in str(value)
        or "\\" in str(value)
        or any(part.startswith(".") for part in path.parts)
        or path.parts[0].casefold() in {"prepared", "scripts", "figures", "delivery", "exports"}
        or path.suffix.casefold() not in {".csv", ".xlsx"}
    ):
        raise ValueError("Choose a relative CSV/XLSX in this study, or a file under prepared/.")
    return path


class Study:
    def __init__(self, path, *, publish=nullcontext, view=None):
        self.view = view
        self.publish = publish
        self.requested_root = Path(path).expanduser().absolute()
        self.root = self.requested_root.resolve()
        self.explicit = True
        self.source_stamps = None
        self.meta = self.root / ".sciplot"
        self.file = self.root / "Paper.sciplot"
        self.state = self.meta / "study.json"
        self.context = self.meta / "context.json"
        self.proposals = self.meta / "proposals"

    def initial_state(self, title, names):
        return dict(
            format="sciplot-study-3",
            study_id=uuid4().hex,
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

    def check_root(self):
        if (
            self.requested_root != self.root
            or self.root.is_symlink()
            or self.root.resolve() != self.root
        ):
            raise ValueError("Choose the study directory directly, without links or traversal.")

    def uninitialized(self):
        """Called with the root lease. An incomplete managed folder is never a new study."""
        self.check_root()
        if self.meta.is_symlink():
            raise ValueError("Linked study directory.")
        if self.meta.exists():
            return False
        if not self.explicit:
            raise ValueError("Choose the absolute study directory explicitly.")
        if any(p.exists() or p.is_symlink() for p in (self.file, self.root / "composition.json")):
            raise ValueError("Open or repair the existing project before creating a proposal.")
        for name in FOLDERS:
            folder = self.root / name
            if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
                raise ValueError(f"Invalid study directory: {name}")
        return True

    def fresh_identity(self):
        self.check_root()
        with project.directory_lock(self.root) as fd:
            return os.fstat(fd) if self.uninitialized() else None

    def check_inspection(self):
        return {} if self.fresh_identity() else self.snapshot(readonly=True)[2]

    def table_path(self, value, *, exists=True):
        path = Path(value)
        if path.parts[:1] == ("prepared",):
            return self.path(path, "prepared", exists=exists)
        self.check_root()
        return self.path(direct_table(value), None, exists=exists)

    def sidecar_path(self, name):
        if name.startswith("prepared/"):
            return self.path(name, "prepared", exists=False)
        if not name.endswith(".derivation.json"):
            raise ValueError("Expected a derivation manifest.")
        direct_table(name.removesuffix(".derivation.json") + ".csv")
        return self.path(name, None, exists=False)

    def source(self, value):
        from sciplot_core.current.tables import ScopedSource, file_stamp

        if Path(value).is_absolute():
            raise ValueError("Provide a relative source.")
        path = self.table_path(value)
        rel = path.relative_to(self.root)
        if rel.parts[0] != "prepared":
            if not self.explicit:
                raise ValueError("Set paper to the absolute study directory for a direct table.")
            if self.sidecar_path(rel.with_suffix(".derivation.json").as_posix()).exists():
                raise ValueError("Use a registered prepared/ table for a derivation manifest.")
        stamp = file_stamp(path.lstat())
        if self.source_stamps is not None:
            stamp = self.source_stamps.setdefault(rel.as_posix(), stamp)
        return ScopedSource(self.root, path, stamp)

    def path(self, value, folder, *, exists=True):
        """Never follow symlinks, even through an intermediate directory."""
        path = Path(value)
        if path.is_absolute():
            path = path.relative_to(self.root)
        if ".." in path.parts or (
            folder is not None and (len(path.parts) < 2 or path.parts[0] != folder)
        ):
            raise ValueError(f"Expected a file inside {folder}/")
        full = self.root
        for part in path.parts:
            full /= part
            if full.is_symlink():
                raise ValueError(f"Linked paths are not allowed: {path}")
        if (exists or full.exists()) and not full.is_file():
            raise ValueError(f"Expected a regular file: {path}")
        return full

    def review_document(self, key, name, expected=None):
        from .proposals import candidate_document, pending

        record = pending(self, key, name, expected)
        if self.view:
            return self.view.review_document(self, record), record
        doc, _ = candidate_document(self, record)
        return doc, record

    def view_document(self, expected=None):
        doc, generation = self.view.document(self) if self.view else self.document()
        if expected is not None and expected != generation:
            raise project.Conflict("分图已更新，请刷新后重试。")
        return doc, generation

    def document(self):
        if self.file.is_symlink():
            raise ValueError("Paper.sciplot must be local.")
        if self.file.exists():
            return project.read(self.file)
        if self.state.exists() and any(group["panels"] for group in read(self.state)["grid"]):
            raise project.Conflict("Paper.sciplot is missing. Restore the project before syncing.")
        return project.new(), None

    @contextmanager
    def locked(self, *, init=False, readonly=False):
        if init:
            self.root.mkdir(exist_ok=True, parents=True)
        with project.directory_lock(self.root):
            if self.meta.is_dir() and not self.meta.is_symlink():
                if readonly or self.view:
                    if any(self.meta.glob(".commit-*/undo.json")):
                        raise project.Conflict("课题有未完成的保存，请先执行事务恢复。")
                else:
                    recover(self.meta)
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
                from . import lineage, previews, proposals

                doc, generation = self.document()
                names = [f["name"] for f in doc["figures"]]
                composition = self.root / "composition.json"
                files[self.state] = self.initial_state(title, names)
                if generation and composition.exists():
                    if composition.is_symlink():
                        raise ValueError("Linked composition file.")
                    saved = read(composition)
                    if saved["generation"] != generation:
                        raise project.Conflict(
                            "Composition belongs to a different project version."
                        )
                    proposals.validate_grid(saved["grid"], doc)
                    bound = lineage.tables(doc, saved.get("paths", {}))
                    for table in bound.values():
                        self.table_path(table["path"], exists=False)
                    renders = saved.get("renders", {})
                    if renders:
                        for fig in doc["figures"]:
                            previews.check_receipt(fig, renders[fig["name"]])
                    files[self.state].update(
                        grid=saved["grid"],
                        tables=bound,
                        renders=renders,
                        equivalent_inputs=saved.get("equivalent_inputs", {}),
                    )
                    lineage.restore_sources(self, files[self.state], saved)
                elif names:
                    files[self.state]["tables"] = lineage.tables(doc, {})
            elif read(self.state).get("format") != "sciplot-study-3":
                raise ValueError("Use a new paper directory for a 3.0 study.")
            if not self.context.exists():
                state = files[self.state] if self.state in files else read(self.state)
                files[self.context] = initial_context(state)
            guide = self.root / "AGENTS.md"
            if not guide.exists() and not guide.is_symlink():
                files[guide] = GUIDE.encode()
            if files:
                install(self.meta, files)
        from . import recent

        title = read(self.state)["title"]
        recent.papers(self, title)
        return dict(project_file=str(self.file), title=title)

    def publish_first(self, state, ctx, folder, key, identity, verify):
        """Stage the complete managed tree. A single directory rename makes it visible."""
        from .transaction import sync, write

        stage = folder.parent / ".sciplot"
        stage.mkdir()
        (stage / "cache").mkdir()
        (stage / "proposals").mkdir()
        write(stage / "study.json", state)
        write(stage / "context.json", ctx)
        os.replace(folder, stage / "proposals" / key)
        sync(stage / "proposals")
        sync(stage)
        staged = stage.lstat()
        guide = self.root / "AGENTS.md"
        draft = folder.parent / "guide"
        write(draft, GUIDE.encode())
        with project.directory_lock(self.root) as fd, self.publish():
            if not os.path.samestat(identity, os.fstat(fd)) or not self.uninitialized():
                raise project.Conflict("Study changed during initialization.")
            created = []
            linked = False
            try:
                for name in FOLDERS:
                    if name.startswith(".sciplot"):
                        continue
                    dest = self.root / name
                    if not dest.exists():
                        dest.mkdir()
                        created.append((dest, dest.lstat()))
                if not guide.exists() and not guide.is_symlink():
                    os.link(draft, guide)
                    linked = True
                verify()
                if not os.path.samestat(identity, self.root.lstat()) or not self.uninitialized():
                    raise project.Conflict("Study changed during initialization.")
                os.rename(stage, self.meta)
            except BaseException as exc:
                if self.meta.exists() and os.path.samestat(staged, self.meta.lstat()):
                    # A transport may report failure after committing the directory swap.
                    raise project.SyncFailed(None) from exc
                if linked and guide.exists() and draft.samefile(guide):
                    guide.unlink()
                for dest, info in reversed(created):
                    try:
                        if os.path.samestat(info, dest.lstat()):
                            dest.rmdir()
                    except OSError:
                        pass  # A concurrent writer may already own content here.
                raise
            try:
                sync(self.root)
            except OSError as exc:
                raise project.SyncFailed(None) from exc

    def commit(self, files, *, retire=(), generation=None):
        """Save a user edit under the existing directory lease, with a single undo log."""
        if self.state in files:
            from .manuscript_ledger import preserve

            preserve(self, files)
        install(self.meta, files, retire=retire, generation=generation)
        return generation

    def snapshot(self, *, readonly=False):
        with self.locked(readonly=readonly):
            return read(self.state), read(self.context), *self.document()

    def annotate_candidate(self, req, state, ctx):
        key, name = req["proposal_id"], req.get("selected_panel")
        if not name or req.keys() & {"lock", "unlock", "decisions", "panel_notes"}:
            raise ValueError("Choose one candidate panel for annotation.")
        doc, _ = self.review_document(key, name, req.get("base_generation"))
        by_id = ctx.setdefault("proposal_annotations", {})
        notes = by_id.setdefault(key, dict(panel_notes={}, panel_pins={}))
        edit_notes(dict(notes, selected_panel=name), req, doc["figures"])
        if not any(notes.values()):
            del by_id[key]
        if not by_id:
            del ctx["proposal_annotations"]
        ctx["updated_at"] = now()
        with self.publish():
            self.commit({self.context: ctx})
        return dict(context=ctx, locked_panels=state["locked_panels"], decisions=state["decisions"])

    def focus(self, req):
        with self.locked():
            state, ctx = read(self.state), read(self.context)
            if "proposal_id" in req:
                return self.annotate_candidate(req, state, ctx)
            doc, generation = self.view_document()
            original = deepcopy(ctx)
            if req.get("base_generation", generation) != generation:
                raise project.Conflict("分图已更新，请刷新后重试。")
            panels = {f["name"] for f in doc["figures"]}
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
            # A panel without a proposal still targets the accepted paper for older clients.
            if "selected_panel" in req and "selected_proposal" not in req:
                ctx["selected_proposal"] = None
            elif (
                ctx["selected_proposal"] != original["selected_proposal"]
                and "selected_panel" not in req
            ):
                ctx["selected_panel"] = None
            if req.get("selected_proposal") is not None:
                from .proposals import pending

                pending(self, ctx["selected_proposal"], ctx["selected_panel"])
            if ctx["selected_proposal"] is None:
                edit_notes(ctx, req, doc["figures"])
            elif req.keys() & {"note", "add_pin", "update_pin", "remove_pin", "clear_pins"}:
                raise ValueError("Supply proposal_id for candidate annotations.")
            elif "panel_notes" in req:
                edit_notes(dict(ctx, selected_panel=None), req, doc["figures"])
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
                    focus = (
                        "selected_group",
                        "selected_panel",
                        "selected_sample",
                        "selected_proposal",
                    )
                    if req.keys() <= {"op", "base_generation", *focus}:
                        install(self.meta, files)
                    else:
                        self.commit(files)
            return dict(
                context=ctx, locked_panels=state["locked_panels"], decisions=state["decisions"]
            )
