"""Append-only task results. The study service holds the lock and checks generation."""

import hashlib
import json
import os
import re
import stat
import unicodedata
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import indent

from .inventory import hash_entry, name as study_name

_ENTRY = re.compile(r"\d{4}-\d{2}-\d{2}-[0-9a-f]{16}")
WORKSPACE = ".工作区"
_METHOD = {".py", ".ipynb", ".r", ".rmd", ".m", ".jl", ".sh", ".js"}
_PLOT = {".sciplot", ".vsz", ".pdf", ".svg", ".png", ".tif", ".tiff", ".jpg", ".eps"}
_LIMIT = 200
_TEMP = (
    "~",
    ".tmp",
    ".temp",
    ".bak",
    ".swp",
    ".swo",
    ".part",
    ".partial",
    ".crdownload",
    ".download",
    ".pyc",
    ".pyo",
    ".lock",
)


def _name(value):
    if (
        not isinstance(value, str)
        or not value.isprintable()
        or not value.strip()
        or value != value.strip()
        or value.startswith(".")
        or value.endswith(".")
        or any(c in value for c in '/\\:*?"<>|`')
    ):
        raise ValueError(f"不安全的任务或文件名 {value!r}")
    return value


def _relative(name):
    ext = Path(_name(name)).suffix.lower()
    group = "处理方法" if ext in _METHOD else "绘图" if ext in _PLOT else "处理结果"
    return Path(group) / name


PAGE_DIR = "整页交接"


def _attachment(item):
    """Map only the reserved page members. Archive records never supply paths."""
    name = _name(item["name"])
    if "page" not in item:
        return _relative(name)
    if item["page"] is not True:
        raise ValueError("无效的整页附件")
    root = Path(PAGE_DIR)
    if name in {"manifest.json", "source-data.xlsx"}:
        return root / name
    if name in {"Paper.sciplot", "trace.xlsx", "figure.data.json"}:
        return root / "internal" / name
    if re.fullmatch(r"FigS?[1-9][0-9]{0,3}\.pdf", name):
        return root / "figures" / name
    raise ValueError("整页交接包内有未知附件")


def _page_files(paths, pin):
    """Recognize a native page inside a collected workdir, never a loose manifest."""
    manifest = next((f for f in paths if f.name == "manifest.json"), None)
    embedded = next(
        (f for f in paths if f.parts[-2:] == ("internal", "Paper.sciplot")), None
    )
    if manifest is None:
        if (
            pin is not None
            or embedded
            and embedded.with_name("figure.data.json") in paths
        ):
            raise ValueError("整页交接缺少原始清单，请保留工作区并核对。")
        return set()
    root = manifest.parent
    if pin is None and not any(
        f in paths
        for f in (root / "internal/Paper.sciplot", root / "internal/figure.data.json")
    ):
        return set()
    from sciplot_core.current.snapshot import PAGE_FORMAT, read_manifest

    state, _ = read_manifest(root, pin)
    if state.get("format") != PAGE_FORMAT:
        if pin is not None:
            raise ValueError("请提供原生整页的清单摘要。")
        return set()
    members = {p for p in paths if p.is_relative_to(root)}
    listed = state.get("files")
    if (
        not isinstance(listed, dict)
        or "internal/Paper.sciplot" not in listed
        or {p.relative_to(root).as_posix() for p in members}
        != {"manifest.json", *listed}
    ):
        raise ValueError("整页交接文件缺失或清单不符，已保留工作区。")
    for p in members:
        if _attachment(dict(name=p.name, page=True)) != Path(PAGE_DIR) / p.relative_to(
            root
        ):
            raise ValueError("请保留交接包内各文件的原始位置。")
    return members


def _check_links(path):
    path = path.absolute()
    for part in (*reversed(path.parents), path):
        if part.is_symlink():
            # macOS aliases these system directories, including the default temp dir.
            if (
                part in (Path("/tmp"), Path("/var"))
                and part.resolve() == Path("/private") / part.name
            ):
                continue
            raise ValueError(f"归档路径不能经过符号链接 {part}")


def collect(folder: Path, workdir: str) -> list[str]:
    """Collect only this run's deliverables, with unique names even across categories."""
    if not isinstance(workdir, str) or not re.fullmatch(
        r"\.?工作区/[0-9a-f]{16}", workdir
    ):
        raise ValueError("工作区路径无效")
    root = folder.absolute() / workdir
    _check_links(root)
    if not root.is_dir():
        raise ValueError(f"工作区不存在 {root}")
    pending = [root]
    found = {}
    while pending:
        directory = pending.pop()
        _check_links(directory)
        with os.scandir(directory) as entries:
            for item in entries:
                if item.is_symlink():
                    raise ValueError(f"工作区不能含符号链接 {item.path}")
                name = item.name.casefold()
                if (
                    name == "__pycache__"
                    or name.startswith((".", "~$"))
                    or name.endswith(_TEMP)
                ):
                    continue
                if item.is_dir(follow_symlinks=False):
                    if name not in {"tmp", "temp"}:
                        pending.append(Path(item.path))
                elif item.is_file(follow_symlinks=False):
                    key = unicodedata.normalize("NFC", _name(item.name).casefold())
                    if key in found:
                        raise ValueError(
                            f"工作区有重名文件 {found[key]} 和 {item.path}"
                        )
                    found[key] = item.path
                    if len(found) > _LIMIT:
                        raise ValueError(f"一次自动归档最多收集 {_LIMIT} 个文件")
    return sorted(found.values())


def _open(path):
    _check_links(path)
    if not path.is_file():
        raise ValueError(f"归档需要普通文件 {path}")
    return os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb")


def _copy(src, dest):
    digest = hashlib.sha256()
    with _open(src) as stream, dest.open("xb") as out:
        initial = os.fstat(stream.fileno())
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
            out.write(chunk)
        final = os.fstat(stream.fileno())
        if (initial.st_size, initial.st_mtime_ns) != (final.st_size, final.st_mtime_ns):
            raise ValueError(f"复制期间文件发生变化 {src}")
    return digest.hexdigest()


def _digest(path):
    with _open(path) as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _fields(data):
    topic = study_name(data.get("topic"))
    summary, todo, generation = (
        data.get("summary"),
        data.get("next", ""),
        data.get("generation"),
    )
    if (
        not all(isinstance(s, str) for s in (summary, todo, generation))
        or not summary.strip()
        or not generation.strip()
    ):
        raise ValueError("归档需要有效的 summary、generation 和可选的 next 文本")
    result = dict(topic=topic, summary=summary, next=todo, generation=generation)
    if "relay" in data:
        if not isinstance(data["relay"], dict):
            raise ValueError("relay 必须为对象")
        result["relay"] = data["relay"]
    return result


def _cell(value):
    """Keep multiline notes, links and pipes from changing the Markdown table."""
    text = re.sub(r"([\\|`*_[\]])", r"\\\1", escape(value, quote=False))
    return "<br>".join(text.splitlines())


def _relay_lines(relay):
    status = relay["status"]
    label = {"paused": "已暂停", "done": "已完成", "abandoned": "已放弃"}[status]
    lines = [
        "",
        "## 任务目标",
        "",
        indent(relay["goal"], "    "),
        "",
        f"状态　{label}（{status}）",
    ]
    if relay.get("decisions"):
        lines.extend(
            [
                "",
                "## 决策记录",
                "",
                "| 标识 | 决策 | 理由 | 状态 | 依据 |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for decision in relay["decisions"]:
            row = [decision[key] for key in ("key", "text", "reason", "state")]
            row.append(decision.get("basis", ""))
            lines.append("| " + " | ".join(map(_cell, row)) + " |")
    return lines


def _receipt(record):
    title = record["topic"]
    if title != _directory(title):
        title = _cell(title).replace("`", "&#96;")
    lines = [
        f"# 任务归档 · `{title}`",
        "",
        record["at"],
        "",
        "## 本次工作",
        "",
        indent(record["summary"], "    "),
    ]
    if record["next"]:
        lines.extend(["", "## 下一步", "", indent(record["next"], "    ")])
    if "relay" in record:
        lines.extend(_relay_lines(record["relay"]))
    for t in record.get("relay", {}).get("plot_data", []):
        lines.extend(
            [
                "",
                f"## 图 {_cell(t['figure'])} · {_cell(t['title'])}",
                "",
                f"课题内路径　`{t['path']}`",
                "",
                f"SHA-256　`{t['sha256']}`",
            ]
        )
        if t["included"]:
            lines.append("入图试样　" + "、".join(_cell(n) for n in t["included"]))
        for r in t["excluded"]:
            lines.append(f"- 排除 {_cell(r['specimen'])}　{_cell(r['reason'])}")
    if record["files"]:
        lines.extend(["", "## 附件与 SHA-256", ""])
        for item in record["files"]:
            lines.append(f"- `{_attachment(item)}`  `{item['sha256']}`")
    lines.extend(["", "## 依据版本", "", indent(record["generation"], "    "), ""])
    return "\n".join(lines).encode("utf-8")


def _location(record, raw):
    stamp = datetime.fromisoformat(record["at"])
    if stamp.tzinfo is None:
        raise ValueError("归档时间缺少时区")
    return f"{stamp.date()}-{hashlib.sha256(raw).hexdigest()[:16]}"


def _result(record, relative):
    files = [
        dict(path=str(relative / _attachment(f)), sha256=f["sha256"])
        for f in record["files"]
    ]
    return dict(
        **_fields(record), at=record["at"], path=str(relative / "回执.md"), files=files
    )


def _directory(name):
    # Display names like G* are scientific notation. Never treat them as path syntax.
    study_name(name)
    try:
        return _name(name)
    except ValueError:
        safe = re.sub(r'[*?"<>|`]', "_", name).rstrip(". ")[:40]
        return _name(f"{safe}-{hashlib.sha256(name.encode()).hexdigest()[:16]}")


def check_topic(folder, name):
    topic = folder / "成果" / _directory(name)
    _check_links(topic)
    if topic.parent.exists() and not topic.parent.is_dir():
        raise ValueError("成果路径必须是目录")
    if topic.exists() and (not topic.is_dir() or topic not in topic.parent.iterdir()):
        raise ValueError(f"任务目录与已有名称冲突 {topic.name}")
    return topic


def plot_stem(record):
    """Readable filenames for the standard, self-contained drawing pair."""
    topic = _directory(record["topic"])[:40].rstrip(". ")
    stamp = datetime.fromisoformat(record["at"]).strftime("%Y-%m-%d %H.%M.%S")
    return f"{topic} · {stamp}"


def _plot_names(record, paths):
    workdir = record.get("relay", {}).get("workdir", "")
    if not re.fullmatch(r"\.工作区/[0-9a-f]{16}", workdir):
        return {}
    projects = [p for p in paths if p.suffix.lower() == ".sciplot"]
    if len(projects) != 1 or projects[0].name != "Paper.sciplot":
        return {}
    project = projects[0]
    default_pdf = project.with_name("01.pdf")
    if default_pdf not in paths:
        return {}
    # Only rename a complete standard export in this run, not custom filenames.
    pair = [project, default_pdf]
    if project.with_name("01.png") in paths:
        pair.append(project.with_name("01.png"))
    if any(p.suffix.lower() == ".pdf" and p != default_pdf for p in paths):
        return {}
    stem = plot_stem(record)
    return {p.name: stem + p.suffix for p in pair}


def write(folder: Path, request: dict) -> dict:
    """Publish one complete snapshot. Returned paths are relative to the study."""
    record = dict(
        **_fields(request),
        at=datetime.now(UTC).astimezone().isoformat(timespec="microseconds"),
        files=[],
    )
    files = request.get("files", [])
    if not isinstance(files, list) or not all(isinstance(p, str) and p for p in files):
        raise ValueError("files 必须是文件路径列表")
    topic = check_topic(folder, record["topic"])
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder, prefix=".归档-") as stage:
        temp = Path(stage)
        seen = {}
        paths = [Path(source) for source in files]
        names = _plot_names(record, paths)
        relay = record.get("relay", {})
        pin = relay.get("manifest_sha256")
        members = _page_files(paths, pin) if relay.get("workdir") else set()
        for source in files:
            src = Path(source).expanduser()
            name = names.get(src.name, src.name)
            entry = dict(name=name)
            if src in members:
                entry["page"] = True
            dest = temp / _attachment(entry)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                raise ValueError(f"同次归档中有重名文件 {src.name}")
            digest = _copy(src, dest)
            if record.get("relay", {}).get("workdir"):
                key = (dest.parent.name, digest)
                if key in seen:
                    raise ValueError(
                        f"本轮{key[0]}中 {seen[key]} 和 {src.name} 内容重复。"
                        "请核对并只在工作区保留一份，再提交 finish。"
                    )
                seen[key] = src.name
            record["files"].append(dict(**entry, sha256=digest))
        if members:
            from sciplot_core.current.manuscript import verify_release

            # Check the staged copy before committing or retiring any draft.
            verify_release(temp / PAGE_DIR, pin)
        raw = json.dumps(record, ensure_ascii=False, indent=2).encode("utf-8")
        (temp / "记录.json").write_bytes(raw)
        (temp / "回执.md").write_bytes(_receipt(record))
        check_topic(folder, record["topic"])
        topic.mkdir(parents=True, exist_ok=True)
        target = topic / _location(record, raw)
        if target.is_symlink() or target.exists():
            raise ValueError(f"归档已存在 {target}")
        temp.rename(target)
    return _result(record, target.relative_to(folder))


class _ArchiveIssue(ValueError):
    """Report only a validated path relative to the study, never an OS error."""


@contextmanager
def _part(folder, relative):
    path = folder / relative
    try:
        with _open(path) as stream:
            yield stream
    except _ArchiveIssue:
        raise
    except (OSError, ValueError) as exc:
        reason = "无法安全读取"
        try:
            _check_links(path)
            path.lstat()
        except FileNotFoundError:
            reason = "缺失"
        except (OSError, ValueError):
            pass
        raise _ArchiveIssue(f"归档校验失败，文件{reason} {relative}") from exc


def _read(folder, entry):
    relative = entry.relative_to(folder)
    meta = relative / "记录.json"
    with _part(folder, meta) as stream:
        raw = stream.read()
    record = json.loads(raw)
    if (
        _location(record, raw) != entry.name
        or _directory(record["topic"]) != entry.parent.name
    ):
        raise ValueError("记录与目录不一致")
    result = _result(record, relative)
    expected = _receipt(record)
    receipt = relative / "回执.md"
    with _part(folder, receipt) as stream:
        if stream.read() != expected:
            raise _ArchiveIssue(f"归档校验失败，回执与记录不一致 {receipt}")
    for item in result["files"]:
        name = item["path"]
        with _part(folder, name) as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != item["sha256"]:
            raise _ArchiveIssue(f"归档校验失败，附件摘要不符 {name}")
    return result


@contextmanager
def _directory_fd(folder, relative):
    """Pin every parent of a draft. Never follow a replaced directory."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(folder, flags)
    try:
        for part in relative.parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def release(folder, record, drafts):
    """Retire only the verified copies from a newly managed run after publication."""
    meta = record["relay"]
    run = Path(meta["workdir"])
    if meta["status"] not in ("done", "paused") or not re.fullmatch(
        r"\.工作区/[0-9a-f]{16}", meta["workdir"]
    ):
        return []
    if _read(folder, (folder / record["path"]).parent) != record:
        raise ValueError("归档校验失败，已保留工作区")
    digests = {Path(f["path"]).name: f["sha256"] for f in record["files"]}
    from .plotdata import intact

    for item in meta.get("plot_data", []):
        if intact(folder, item):
            digests[item["draft"]] = item["sha256"]
    names = _plot_names(record, list(drafts))
    kept = []
    directories = {run}
    for src, original in drafts.items():
        rel = src.relative_to(folder)
        if not rel.is_relative_to(run) or ".." in rel.parts:
            raise ValueError("工作区路径无效")
        try:
            with _directory_fd(folder, rel.parent) as fd:
                if (
                    stat.S_ISREG(original.st_mode)
                    and original.st_nlink == 1
                    and hash_entry(fd, rel.name, original)
                    == digests.get(names.get(rel.name, rel.name))
                ):
                    os.unlink(rel.name, dir_fd=fd)
                    directories.update(d for d in rel.parents if d.is_relative_to(run))
                    continue
        except (OSError, ValueError):
            # A changed draft or link belongs to the user, even after a valid commit.
            pass
        kept.append(str(rel))
    for path in sorted(directories, key=lambda p: len(p.parts), reverse=True):
        with suppress(OSError), _directory_fd(folder, path.parent) as fd:
            os.rmdir(path.name, dir_fd=fd)
    return kept


def history(folder: Path) -> list[dict]:
    """Read newest first, rejecting any recognized snapshot that fails verification."""
    root = folder / "成果"
    _check_links(root)
    if not root.exists():
        return []
    results = []
    for topic in root.iterdir():
        if topic.is_symlink():
            raise ValueError(f"任务目录不能是符号链接 {topic}")
        if not topic.is_dir() or topic.name.startswith("."):
            continue
        for entry in topic.iterdir():
            if not _ENTRY.fullmatch(entry.name):
                continue
            try:
                results.append(_read(folder, entry))
            except _ArchiveIssue:
                raise
            except (ValueError, OSError, TypeError, KeyError, AttributeError) as exc:
                meta = entry.relative_to(folder) / "记录.json"
                raise ValueError(
                    f"归档校验失败，记录与目录不符或格式无效 {meta}"
                ) from exc
    return sorted(
        results, key=lambda item: datetime.fromisoformat(item["at"]), reverse=True
    )
