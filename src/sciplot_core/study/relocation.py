"""Pinned, local-only relocation. Never rebind or write into the old study."""

import hashlib
import os
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unicodedata

from sciplot_core.delivery.install import install_new_delivery
from sciplot_core.foundation.canonical_paths import paths_overlap, reject_symlink_path
from sciplot_core.foundation.strict_json import decode_json

from . import (
    ENTRY,
    INDEX,
    PAGE,
    _digest,
    _json,
    _publish,
    _study_data,
    _version,
    archive,
    board,
    inventory as inv,
    plotdata,
)

_MANIFEST = "迁移.json"
_ORIGINAL = "课题底本"
_SOURCES = "来源"
_PROJECT = "课题"
_GENERATED = {ENTRY, INDEX, PAGE}


def _fresh(path):
    reject_symlink_path(path)
    if path.exists():
        raise FileExistsError(f"迁移目标已存在，请保留并使用新位置 {path}")


def _transfer(parent, part, st, target):
    if target is None:
        return inv.hash_entry(parent, part, st)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(part, flags, dir_fd=parent), "rb") as src:
        inv._verify(os.fstat(src.fileno()), st)
        digest = hashlib.sha256()
        with target.open("xb") as out:
            os.fchmod(out.fileno(), 0o700 if st.st_mode & 0o111 else 0o600)
            while chunk := src.read(1024 * 1024):
                out.write(chunk)
                digest.update(chunk)
        inv._verify(os.fstat(src.fileno()), st)
        inv._verify(os.stat(part, dir_fd=parent, follow_symlinks=False), st)
    return digest.hexdigest()


def _tree(root, dest=None, *, external=False, original=False):
    """Copy regular files only, including project-local tables and empty inboxes."""
    reject_symlink_path(root)
    if dest is not None:
        dest.mkdir(mode=0o700)
    fd = os.open(root, inv._DIRECTORY)
    result = {}
    try:
        for rel, dirs, names, parent in os.fwalk(".", dir_fd=fd, onerror=inv._fail):
            if external:
                # Match the normal inventory's hidden and Office temporary exclusions.
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                names[:] = [n for n in names if not n.startswith((".", "~$"))]
            for part in dirs + names:
                key = unicodedata.normalize("NFC", str(Path(rel) / part))
                if part == ".DS_Store" and part not in dirs:
                    continue
                st = os.stat(part, dir_fd=parent, follow_symlinks=False)
                if key in result:
                    raise ValueError(f"迁移路径存在歧义 {key}")
                target = dest / key if dest is not None else None
                if stat.S_ISDIR(st.st_mode):
                    if target is not None:
                        target.mkdir(mode=0o700)
                    result[key] = None
                elif not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                    raise ValueError(f"迁移不接受链接或特殊文件 {key}")
                elif not original or key not in _GENERATED:
                    result[key] = _transfer(parent, part, st, target)
        if not os.path.samestat(os.fstat(fd), root.lstat()):
            raise ValueError("迁移期间目录被替换")
    finally:
        os.close(fd)
    return result


def _match(expected, found, label):
    if expected == found:
        return
    missing = object()
    for key in sorted(expected.keys() | found.keys()):
        if expected.get(key, missing) == found.get(key, missing):
            continue
        reason = (
            "缺失"
            if key not in found
            else "新增"
            if key not in expected
            else "内容不符"
        )
        raise ValueError(f"迁移核对失败，{label} {reason} {key}")


def _sources(roots, dest):
    dest.mkdir(mode=0o700)
    return {
        alias: _tree(Path(root), dest / alias, external=True)
        for alias, root in roots.items()
    }


def _check_sources(folder, expected):
    reject_symlink_path(folder)
    aliases = {unicodedata.normalize("NFC", k) for k in os.listdir(folder)}
    if aliases - {".DS_Store"} != {unicodedata.normalize("NFC", k) for k in expected}:
        raise ValueError("迁移来源目录与清单不符")
    roots = {}
    for alias, catalog in expected.items():
        path = folder / inv.name(alias)
        _match(catalog, _tree(path, external=True), alias)
        roots[alias] = str(path)
    return roots


def _state(study, old):
    if old.get("format") != 1 or old["config"].get("active"):
        raise ValueError("请先完成或暂停当前任务，再迁移课题。")
    records = archive.history(study)
    if [r["path"] for r in records] != old["receipts"] or _version(
        old["config"], old["files"], records
    ) != old["generation"]:
        raise board.Conflict("课题快照与归档不符，请核对版本。")
    return records


def _prepare(folder, req):
    inv.fields(req, {"op", "action", "generation", "out"})
    raw = Path(inv.text(req.get("out"), 4096)).expanduser()
    if not raw.is_absolute() or ".." in raw.parts:
        raise ValueError("请给出新的迁移目录绝对路径")
    _fresh(raw)
    dest = raw.resolve()
    with archive._open(folder / INDEX) as stream:
        old = decode_json(stream.read())
    if old["generation"] != req.get("generation"):
        raise board.Conflict("课题版本已变化，请重新接手后迁移。")
    config = old["config"]
    roots = inv.roots(folder, config["roots"], inbox=config.get("inbox", False))
    if roots != config["roots"]:
        raise ValueError("迁移来源路径已变化，请先核对。")
    for path in roots.values():
        reject_symlink_path(Path(path))
    if any(
        paths_overlap(dest, p) or any(p.samefile(parent) for parent in dest.parents)
        for p in (folder, *map(Path, roots.values()))
    ):
        raise ValueError("迁移目录必须与课题和来源分开")
    _state(folder, old)
    for name in (PAGE, ENTRY):
        if archive._digest(folder / name) != old["outputs"].get(name):
            raise ValueError(f"本地入口有改动，请先保留并核对 {name}")
    with TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "pack"
        stage.mkdir(mode=0o700)
        project = _tree(folder, stage / _ORIGINAL, original=True)
        packed = _sources(roots, stage / _SOURCES)
        _match(project, _tree(stage / _ORIGINAL), _ORIGINAL)
        _check_sources(stage / _SOURCES, packed)
        _match(project, _tree(folder, original=True), _ORIGINAL)
        files = inv.scan(folder, config, {})
        plotdata.project(folder, config, files, _state(folder, old))
        with archive._open(folder / INDEX) as stream:
            unchanged = decode_json(stream.read()) == old
        if not unchanged or files != old["files"]:
            raise board.Conflict("迁移前资料有变动，请先重新核对课题。")
        body = _json(dict(format=1, snapshot=old, project=project, sources=packed))
        (stage / _MANIFEST).write_bytes(body)
        install_new_delivery(stage, dest)
    return dict(
        generation=old["generation"],
        folder=str(dest),
        files=len(files),
        manifest_sha256=_digest(body),
    )


def _evidence(files):
    return {
        key: {k: v for k, v in meta.items() if k not in ("mtime_ns", "ctime_ns")}
        for key, meta in files.items()
    }


def _restore(folder, req):
    inv.fields(req, {"op", "action", "manifest_sha256"})
    dest = folder / _PROJECT
    _fresh(dest)
    with archive._open(folder / _MANIFEST) as stream:
        body = stream.read()
    digest = _digest(body)
    if req.get("manifest_sha256") != digest:
        raise ValueError("迁移清单与搬迁前保留的摘要不符")
    manifest = decode_json(body)
    if manifest.get("format") != 1:
        raise ValueError("未知迁移格式")
    old = manifest["snapshot"]
    expected = manifest["sources"]
    if old["config"]["roots"].keys() != expected.keys():
        raise ValueError("迁移来源代号与课题不符")
    roots = _check_sources(folder / _SOURCES, expected)
    with TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp) / "study"
        _match(manifest["project"], _tree(folder / _ORIGINAL, stage), _ORIGINAL)
        records = _state(stage, old)
        # The old absolute paths are never probed. Only directory bindings change.
        config = dict(old["config"], roots=roots)
        files = inv.scan(stage, config, {})
        topics, pending = plotdata.project(stage, config, files, records)
        _match(_evidence(old["files"]), _evidence(files), "资料")
        generation = _version(config, files, records)
        data = _study_data(
            stage, config, files, records, topics, pending, generation, dest
        )
        if old.get("table_status", []) != [r["outdated"] for r in data["plot_data"]]:
            raise ValueError("迁移前后绘图表状态不一致")
        _publish(stage, {}, data, config, dest)
        # Recheck before the non-replacing rename, including files absent from pins.
        _check_sources(folder / _SOURCES, expected)
        _match(manifest["project"], _tree(stage, original=True), _PROJECT)
        final = inv.scan(stage, config, {})
        plotdata.project(stage, config, final, records)
        if final != files or archive._digest(folder / _MANIFEST) != digest:
            raise board.Conflict("迁移期间资料发生变化，已停止发布。")
        install_new_delivery(stage, dest)
    return dict(
        generation=data["generation"],
        folder=str(dest),
        manifest_sha256=digest,
        files=len(files),
        archives=len(records),
        review=[key for key, value in topics.items() if value["stale"]],
        links_pending=len(pending),
    )


def handle(folder, req):
    if req.get("action") == "prepare":
        return _prepare(folder, req)
    if req.get("action") == "restore":
        return _restore(folder, req)
    raise ValueError("请先 prepare，再到新位置 restore。")
