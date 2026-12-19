"""Study-owned originals. Finder drops are indexed in place, uploads never replace files."""

import fcntl
import hashlib
from itertools import count
import os
from pathlib import Path
import secrets
from typing import BinaryIO
import unicodedata

from . import inventory as inv

NAME = inv.INBOX
MAX_BYTES = 512 * 1024 * 1024
EXTENSIONS = frozenset(inv.INBOX_TYPES)


def ensure(folder: Path) -> Path:
    folder = Path(folder)
    with inv.inbox_directory(folder, create=True):
        return folder / NAME


def _filename(raw):
    if (
        not isinstance(raw, str)
        or not raw.isprintable()
        or raw != raw.strip()
        or raw.startswith((".", "~$"))
        or any(c in raw for c in '/\\:*?"<>|`')
    ):
        raise ValueError("请选择单个文件，文件名不能包含路径或特殊字符")
    name = unicodedata.normalize("NFC", raw)
    if len(name.encode()) > 255:
        raise ValueError("文件名过长")
    if Path(name).suffix.lower() not in EXTENSIONS:
        raise ValueError(
            "网页仅接收常用数据、图像、文档和绘图工程格式。其他原件可直接放入收件箱目录"
        )
    return name


def _receive(stream, length, out):
    digest = hashlib.sha256()
    remaining = length
    while remaining:
        size = min(remaining, 1024 * 1024)
        chunk = stream.read(size)
        if not chunk or len(chunk) > size:
            raise ValueError("文件长度与声明不符，请重新上传")
        out.write(chunk)
        digest.update(chunk)
        remaining -= len(chunk)
    out.flush()
    os.fsync(out.fileno())
    return digest.hexdigest()


def _publish(folder, directory, temp, upload, filename):
    path = Path(filename)
    for i in count(1):
        name = filename
        if i > 1:
            suffix = f" ({i}){path.suffix}"
            stem = path.stem.encode()[: 255 - len(suffix.encode())].decode(
                errors="ignore"
            )
            name = stem + suffix
        inv.check_inbox(folder, directory)
        st = os.stat(temp, dir_fd=directory, follow_symlinks=False)
        if (
            st.st_nlink != 1
            or not os.path.samestat(st, upload)
            or st.st_ctime_ns != upload.st_ctime_ns
        ):
            raise ValueError("上传期间临时文件发生变化")
        try:
            # link(2) commits a complete file only if the destination does not exist.
            os.link(
                temp,
                name,
                src_dir_fd=directory,
                dst_dir_fd=directory,
                follow_symlinks=False,
            )
        except FileExistsError:
            continue
        try:
            inv.check_inbox(folder, directory)
        except (ValueError, OSError):
            # A renamed inbox is still reachable by descriptor. Undo only our link.
            if os.path.samestat(
                upload, os.stat(name, dir_fd=directory, follow_symlinks=False)
            ):
                os.unlink(name, dir_fd=directory)
            raise
        return {"key": f"{NAME}/{name}", "duplicate": False}


def ingest(folder: Path, filename: str, stream: BinaryIO, length: int) -> dict:
    """Receive one bounded HTTP body. Do not read beyond Content-Length."""
    filename = _filename(filename)
    if type(length) is not int or not 0 < length <= MAX_BYTES:
        raise ValueError("请上传非空文件，单个文件最多 512 MiB")
    folder = Path(folder)
    with inv.inbox_directory(folder) as directory:
        temp = ".上传-" + secrets.token_hex(16)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(temp, flags, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as out:
                digest = _receive(stream, length, out)
                upload = os.fstat(out.fileno())
            # Serialize only deduplication and publication, never a slow client.
            fcntl.flock(directory, fcntl.LOCK_EX)
            inv.check_inbox(folder, directory)
            for key, parent, part, st in inv.entries(NAME, directory, owned=True):
                if st.st_size == length and inv.hash_entry(parent, part, st) == digest:
                    return {"key": key, "duplicate": True}
            return _publish(folder, directory, temp, upload, filename)
        finally:
            os.unlink(temp, dir_fd=directory)


def _organized(config, files):
    done = set()
    invalid_related = set()
    for key, link in config["links"].items():
        pins = link["pins"]
        related = link.get("related")
        if related and (
            not pins.get(related)
            or pins[related] != files.get(related, {}).get("sha256")
        ):
            invalid_related.add(key)
        elif pins.get(key) and not inv.stale(pins, files):
            done.add(key)
    for topic in config["topics"].values():
        pins = topic["pins"]
        for key in topic["sources"]:
            if (
                key not in invalid_related
                and key not in topic.get("relinked", ())
                and pins.get(key)
                and pins[key] == files.get(key, {}).get("sha256")
            ):
                done.add(key)
    return done


def queue(config, files) -> list[dict]:
    """List only unreviewed originals. Identical bytes never transfer a sample label."""
    if config.get("inbox") is not True:
        return []
    done = _organized(config, files)
    keys = [key for key in files if key.startswith(NAME + "/")]
    # Prefer a reviewed copy, then the oldest, with a stable tie-break by name.
    canonical = {}
    for key in sorted(keys, key=lambda k: (k not in done, files[k]["mtime_ns"], k)):
        canonical.setdefault(files[key]["sha256"], key)
    result = []
    for key in sorted(set(keys) - done, key=lambda k: (-files[k]["mtime_ns"], k)):
        info = files[key]
        row = dict(key=key, category=info["category"], size=info["size"])
        if info.get("experiment"):
            row["experiment"] = info["experiment"]
        original = canonical[info["sha256"]]
        if original != key:
            row["duplicate_of"] = original
        result.append(row)
    return result
