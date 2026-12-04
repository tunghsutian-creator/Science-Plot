"""Short-lived private files for a cross-process native page review."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import shutil
from stat import S_ISDIR, S_ISREG
from time import time
from typing import Any, Literal, overload

from platformdirs import user_cache_path

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.foundation.writer_lease import WriterLeaseBusy, WriterLeaseChanged, exclusive_directory_lease
from sciplot_core.studio_core.source_update_files import reject_symlink_path

from .errors import AssemblyError

_PRIVATE_AGE = 12 * 3600


def _directory(path: Path) -> None:
    info = path.lstat()
    if not S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise AssemblyError("assembly_review_changed", "The private review directory is not held by this user.")


def review_root(*, create: bool = False, family: str = "page-reviews") -> Path:
    root = user_cache_path("SciPlot") / family
    reject_symlink_path(root)
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.exists():
        _directory(root)
    return root


def expire_reviews(root: Path) -> None:
    # Temporary native files never become a project or long-term preview cache.
    limit = time() - _PRIVATE_AGE
    for item in root.iterdir():
        if re.fullmatch(r"(?:[0-9a-f]{64}|\.review-[a-z0-9_]+)", item.name) is None:
            continue
        try:
            if item.lstat().st_mtime >= limit:
                continue
            _directory(item)
            with exclusive_directory_lease(item):
                if item.lstat().st_mtime < limit:
                    shutil.rmtree(item)
        except (OSError, ValueError, WriterLeaseBusy, WriterLeaseChanged):
            continue


def review_digest(record: dict[str, Any]) -> str:
    return canonical_json_sha256(record, allow_nan=False)


def stage_review_bytes(stage: Path, data: bytes) -> str:
    """Store bytes under their digest in the caller's private review stage."""
    digest = sha256(data).hexdigest()
    path = stage / digest
    if not path.exists():
        path.write_bytes(data)
    return digest


@overload
def read_review_file(path: Path, *, expected: str | None = None, contents: Literal[True]) -> bytes: ...


@overload
def read_review_file(path: Path, *, expected: str | None = None, contents: Literal[False] = False) -> None: ...


@overload
def read_review_file(path: Path, *, expected: str | None = None, contents: bool) -> bytes | None: ...


def read_review_file(path: Path, *, expected: str | None = None, contents: bool = False) -> bytes | None:
    try:
        before = path.lstat()
        if not S_ISREG(before.st_mode) or before.st_uid != os.getuid() or before.st_mode & 0o022:
            raise ValueError("Not a trusted review file.")
        if contents:
            data = path.read_bytes()
            if expected is not None:
                if sha256(data).hexdigest() != expected:
                    raise ValueError("The prepared review bytes changed.")
        else:
            data = None
            if expected is not None and file_sha256(path) != expected:
                raise ValueError("The prepared review bytes changed.")
        after = path.lstat()
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError("The prepared file was replaced while reading.")
        return data
    except (OSError, ValueError) as exc:
        raise AssemblyError("assembly_review_changed", "The prepared review or its audited artifacts changed. Review the page again.") from exc


def stage_review_writes(stage: Path, writes: Mapping[str, bytes | None]) -> dict[str, str | None]:
    """Freeze each replacement by digest and preserve explicit deletions."""
    return {name: stage_review_bytes(stage, data) if data is not None else None for name, data in writes.items()}


def read_review_writes(stage: Path, writes: Mapping[str, str | None]) -> dict[str, bytes | None]:
    return {name: read_review_file(stage / digest, expected=digest, contents=True) if digest is not None else None
            for name, digest in writes.items()}


def read_record(path: Path) -> dict[str, Any]:
    try:
        data = read_review_file(path, contents=True)
        record = json.loads(data)
        if not isinstance(record, dict):
            raise ValueError("Not an object.")
        return record
    except (ValueError, TypeError) as exc:
        raise AssemblyError("assembly_review_changed", "The private review receipt changed. Review the page again.") from exc


@contextmanager
def held_review(review_id: str, *, allow_absent: bool = False, family: str = "page-reviews",
                kind: str = "sciplot_private_archive_page_review"):
    root = review_root(family=family) / review_id
    if not root.exists() and not root.is_symlink():
        if allow_absent:
            yield None
            return
        raise AssemblyError("assembly_review_missing", "This private review expired or was discarded. Review the page again.")
    try:
        _directory(root)
        with exclusive_directory_lease(root) as lease:
            lease.verify()
            if root.lstat().st_mtime < time() - _PRIVATE_AGE:
                if allow_absent:
                    yield None
                    return
                raise AssemblyError("assembly_review_missing", "This private review expired. Review the page again.")
            record = read_record(root / "review.json")
            if record.get("kind") != kind or review_digest(record) != review_id:
                raise AssemblyError("assembly_review_changed", "The private review receipt changed. Review the page again.")
            yield root, record
    except (WriterLeaseBusy, WriterLeaseChanged) as exc:
        raise AssemblyError("assembly_review_busy", "This review is already in use. Look up its current result.") from exc
    except FileNotFoundError as exc:
        raise AssemblyError("assembly_review_missing", "This private review expired or was discarded. Review the page again.") from exc
