"""One publication under the study directory lease. An undo log precedes all swaps."""

from pathlib import Path
import os
import shutil
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from sciplot_core.current import project
from sciplot_core.foundation.strict_json import decode_json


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


def rollback(folder):
    undo = folder / "undo.json"
    if not undo.exists():
        return
    root = folder.parent.parent
    parents = set()
    for index, (relative, existed) in reversed(list(enumerate(decode_json(undo.read_bytes())))):
        target = root / relative
        if (
            not target.is_relative_to(root)
            or target.resolve() != target
            or target == root
            or target.relative_to(root).parts[0] in {"raw", "prepared", "scripts", ".git"}
        ):
            raise ValueError("Invalid study transaction target.")
        backup = folder / f"old-{index}"
        # A hard link to the same inode denotes a swap we never reached.
        if backup.exists() and (not target.exists() or not backup.samefile(target)):
            if target.is_dir():
                os.replace(target, folder / f"new-{index}")
            os.replace(backup, target)
        elif not existed and target.exists():
            os.replace(target, folder / f"new-{index}")
        parents.add(target.parent)
    for parent in parents:
        sync(parent)
    undo.unlink()
    sync(folder)


def recover(meta):
    """Complete any interrupted rollback before exposing a project snapshot."""
    for folder in meta.glob(".commit-*"):
        if not re.fullmatch(r"\.commit-[a-f0-9]{32}", folder.name):
            continue
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("Invalid transaction directory.")
        rollback(folder)
        shutil.rmtree(folder)


def install(root, replacements, *, retire=(), private=False):
    """A single rename is atomic. Multi-file changes require a durable undo record."""
    if not retire and len(replacements) <= 1:
        for target, data in replacements.items():
            if target.is_symlink():
                raise ValueError("Linked state file.")
            if data is None:
                target.unlink(missing_ok=True)
            else:
                with TemporaryDirectory(dir=root) as tmp:
                    new = Path(tmp) / "new"
                    write(new, data, private)
                    os.replace(new, target)
            sync(target.parent)
        return
    folder = root / (".commit-" + uuid4().hex)
    folder.mkdir(mode=0o700)
    undo = folder / "undo.json"
    records = []
    swaps = []
    try:
        for target, data in [*replacements.items(), *((p, None) for p in retire)]:
            index = len(records)
            if target.resolve() != target or target.is_symlink():
                raise ValueError("Linked transaction target.")
            relative = target.relative_to(root.parent)
            exists = target.exists()
            records.append((str(relative), exists))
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
        sync(folder)
    except BaseException:
        rollback(folder)
        raise
    finally:
        if not undo.exists():
            shutil.rmtree(folder)
