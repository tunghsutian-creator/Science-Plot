"""One publication under the study directory lease. An undo log precedes all swaps."""

from pathlib import Path
import os
import shutil
import re
from uuid import uuid4

from sciplot_core.current import project
from sciplot_core.foundation.strict_json import decode_json


class CleanupFailed(OSError):
    """Published changes are durable. Only the retired files remain."""

    reason_code = "cleanup_failed"
    state = "installed"

    def __init__(self, generation):
        super().__init__("修改已生效，临时文件未清理。请检查目录权限，勿重复提交。")
        self.generation = generation


def sync(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write(path, value, private=False):
    raw = value if isinstance(value, bytes) else project.encode(value)
    with path.open("xb") as out:
        if private:
            os.fchmod(out.fileno(), 0o600)
        if out.write(raw) != len(raw):
            raise OSError("Incomplete study write.")
        out.flush()
        os.fsync(out.fileno())


def stamp(path):
    """A rename preserves identity and modification time, even for a staged delivery."""

    def identity(item):
        stat = item.lstat()
        return [stat.st_ino, stat.st_mtime_ns, stat.st_size]

    if path.is_dir():
        return project.digest({str(p.relative_to(path)): identity(p) for p in path.rglob("*")})
    return identity(path)


class InputTree(dict):
    """New import subtree published as one rename. Never replace user inputs."""

    def stage(self, path):
        path.mkdir()
        for name, data in self.items():
            target = path / name
            if not target.is_relative_to(path) or ".." in name.parts:
                raise ValueError("Invalid import member.")
            target.parent.mkdir(parents=True, exist_ok=True)
            write(target, data, True)
        for parent in sorted((f for f in path.rglob("*") if f.is_dir()), reverse=True):
            sync(parent)
        sync(path)


def rollback(folder):
    undo = folder / "undo.json"
    if not undo.exists():
        return
    root = folder.parent.parent
    parents = set()
    records = decode_json(undo.read_bytes())
    for index, (relative, existed, *published) in reversed(list(enumerate(records))):
        target = root / relative
        if (
            not target.is_relative_to(root)
            or target.resolve() != target
            or target == root
            or target.relative_to(root).parts[0] == ".git"
            or (
                target.relative_to(root).parts[0] in {"raw", "prepared", "scripts"}
                and (
                    existed or not published or target.relative_to(root).parts[1:2] != ("imports",)
                )
            )
        ):
            raise ValueError("Invalid study transaction target.")
        backup = folder / f"old-{index}"
        # A hard link to the same inode denotes a swap we never reached.
        if existed and (not backup.exists() or target.exists() and backup.samefile(target)):
            continue
        if target.exists():
            if folder.parent not in target.parents:
                if not published or published[0] != stamp(target):
                    raise project.Conflict(
                        f"恢复时发现外部修改。请先将 {relative} 移到工程外保留，再重试。"
                    )
            if not existed or target.is_dir():
                os.replace(target, folder / f"new-{index}")
        if existed:
            os.replace(backup, target)
        parents.add(target.parent)
    for parent in parents:
        sync(parent)
    undo.unlink()
    sync(folder)


def recover(meta):
    """Complete any interrupted rollback before exposing a project snapshot."""
    for folder in meta.iterdir():
        if re.fullmatch(r"\.write-[a-f0-9]{32}", folder.name):
            folder.unlink()
            continue
        if not re.fullmatch(r"\.commit-[a-f0-9]{32}", folder.name):
            continue
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("Invalid transaction directory.")
        rollback(folder)
        shutil.rmtree(folder)


def install(root, replacements, *, retire=(), private=False, generation=None):
    """A single rename is atomic. Multi-file changes require a durable undo record."""
    if not retire and len(replacements) <= 1:
        for target, data in replacements.items():
            if target.is_symlink():
                raise ValueError("Linked state file.")
            if data is None:
                target.unlink(missing_ok=True)
            else:
                new = root / (".write-" + uuid4().hex)
                try:
                    write(new, data, private)
                    os.replace(new, target)
                except BaseException:
                    new.unlink(missing_ok=True)
                    raise
            try:
                sync(target.parent)
            except OSError as exc:
                raise project.SyncFailed(generation) from exc
        return
    folder = root / (".commit-" + uuid4().hex)
    folder.mkdir(mode=0o700)
    undo = folder / "undo.json"
    records = []
    swaps = []
    try:
        for target, content in [*replacements.items(), *((p, None) for p in retire)]:
            data = content
            index = len(records)
            if target.resolve() != target or target.is_symlink():
                raise ValueError("Linked transaction target.")
            relative = target.relative_to(root.parent)
            exists = target.exists()
            record = [str(relative), exists]
            records.append(record)
            if isinstance(data, InputTree):
                if (
                    exists
                    or relative.parts[0] not in {"raw", "prepared", "scripts"}
                    or relative.parts[1:2] != ("imports",)
                ):
                    raise project.Conflict("Import destination occupied.")
                tree = folder / f"tree-{index}"
                data.stage(tree)
                data = tree
            directory = target in retire or isinstance(data, Path)
            backup = folder / f"old-{index}"
            if exists:
                if directory and target.is_dir():
                    swaps.append((target, backup))
                elif not directory and target.is_file():
                    os.link(target, backup)
                else:
                    raise ValueError(f"Unexpected transaction target: {target.name}")
            if target in retire:
                continue
            if data is None:
                swaps.append((None, target))
            elif directory:
                swaps.append((data, target))
            else:
                new = folder / f"new-{index}"
                write(new, data, private)
                swaps.append((new, target))
            if data is not None and root not in target.parents:
                record.append(stamp(swaps[-1][0]))
        write(folder / "intent", records, True)
        os.replace(folder / "intent", undo)
        sync(folder)
        sync(root)
        for source, target in swaps:
            if source is None:
                target.unlink(missing_ok=True)
            else:
                os.replace(source, target)
        for parent in {p.parent for p in (*replacements, *retire)}:
            sync(parent)
        undo.unlink()
    except BaseException:
        rollback(folder)
        shutil.rmtree(folder)
        raise
    # The undo record is gone. Failures below cannot roll the publication back.
    try:
        sync(folder)
    except OSError as exc:
        raise project.SyncFailed(generation) from exc
    try:
        shutil.rmtree(folder)
    except OSError as exc:
        raise CleanupFailed(generation) from exc
