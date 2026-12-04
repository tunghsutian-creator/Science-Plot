"""Identity and platform metadata for standalone archive publication."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import fcntl
import hashlib
import os
from pathlib import Path
import stat
import sys
from tempfile import mkstemp
from typing import BinaryIO, IO, NamedTuple

from sciplot_core.foundation.writer_lease import WriterLeaseBusy
from sciplot_core.project_store.errors import ProjectConflict, ProjectStoreError
from sciplot_core.project_store.io import directory


class _FileIdentity(NamedTuple):
    device: int
    inode: int
    mode: int
    uid: int
    gid: int
    size: int
    mtime_ns: int
    ctime_ns: int


def _identity(info: os.stat_result) -> _FileIdentity:
    return _FileIdentity(
        info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
        info.st_size, info.st_mtime_ns, info.st_ctime_ns,
    )


@dataclass(frozen=True)
class _FileVersion:
    identity: _FileIdentity
    sha256: str

    def matches_published(self, candidate: "_FileVersion") -> bool:
        # A rename can change ctime; it does not change the inode or file bytes.
        return self.identity[:2] == candidate.identity[:2] and self.sha256 == candidate.sha256


@contextmanager
def _review_parent(path: Path) -> Iterator[int]:
    fd = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        with directory(fd, path.parent.parts[1:]) as parent:
            yield parent
    finally:
        os.close(fd)


_ObjectInstance = tuple[int, int, str]


# An inode number from a parked review may later be recycled. Use a
# filesystem-reported creation time or generation, never ctime or mtime.
def _object_instance(info: os.stat_result) -> _ObjectInstance | None:
    if (birth_ns := getattr(info, "st_birthtime_ns", 0)) > 0:
        proof = f"birth-ns:{birth_ns}"
    elif (birth := getattr(info, "st_birthtime", 0.0)) > 0:
        proof = f"birth:{birth.hex()}"
    elif (generation := getattr(info, "st_gen", 0)) > 0:
        proof = f"generation:{generation}"
    else:
        return None
    return (info.st_dev, info.st_ino, proof)


def _review_object(path: Path, version: _FileVersion, opened: _ObjectInstance | None) -> list[int | str] | None:
    if opened is None:
        return None
    try:
        with _review_parent(path) as parent:
            link = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            target_instance = _object_instance(link)
            parent_instance = _object_instance(os.fstat(parent))
            if link.st_nlink == 1 and _identity(link) == version.identity and target_instance == opened and parent_instance:
                return [*opened, *parent_instance]
    except OSError:
        pass
    return None


def _origin_absent(path: Path, witness: list[int | str]) -> bool:
    try:
        with _review_parent(path) as parent:
            if _object_instance(os.fstat(parent)) != tuple(witness[3:]):
                return False
            try:
                os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                return True
    except OSError:
        pass
    return False


def _copy_hash(incoming: IO[bytes], output: BinaryIO | None = None) -> str:
    digest = hashlib.sha256()
    while chunk := incoming.read(1024 * 1024):
        digest.update(chunk)
        if output is not None:
            output.write(chunk)
    return digest.hexdigest()


def _path(path: Path) -> Path:
    value = path.expanduser()
    if value.suffix != ".sciplot":
        raise ProjectStoreError("Expected an ordinary .sciplot project file.")
    return value.parent.resolve(strict=True) / value.name


@contextmanager
def _regular_file(path: str | Path, *, dir_fd: int | None = None, save_lease: bool = False) -> Iterator[BinaryIO]:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ProjectStoreError("A .sciplot document must be an ordinary file.")
        if save_lease:
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise WriterLeaseBusy("Another writer owns this .sciplot file's save lease.") from exc
        yield stream


@contextmanager
def _save_stage(target: Path) -> Iterator[tuple[Path, BinaryIO]]:
    fd, name = mkstemp(prefix=".sciplot-save-", dir=target.parent)
    stage = Path(name)
    try:
        with os.fdopen(fd, "w+b") as output:
            yield stage, output
    finally:
        stage.unlink(missing_ok=True)


def _fingerprint(stream: BinaryIO) -> _FileVersion:
    info = _identity(os.fstat(stream.fileno()))
    stream.seek(0)
    sha = _copy_hash(stream)
    if info != _identity(os.fstat(stream.fileno())):
        raise ProjectConflict("The .sciplot file changed while it was being read.")
    stream.seek(0)
    return _FileVersion(info, sha)


def _preserve_permissions(fd: int, existing: _FileIdentity, staged: _FileIdentity) -> _FileIdentity:
    mode = existing.mode & 0o777
    if (staged.uid, staged.gid, staged.mode & 0o777) == (existing.uid, existing.gid, mode):
        return staged
    try:
        if (staged.uid, staged.gid) != (existing.uid, existing.gid):
            os.fchown(fd, existing.uid, existing.gid)
        os.fchmod(fd, mode)
        os.fsync(fd)
        adjusted = _identity(os.fstat(fd))
    except OSError as exc:
        raise ProjectStoreError("Could not preserve the existing .sciplot file permissions.") from exc
    if (adjusted.uid, adjusted.gid, adjusted.mode & 0o777) != (existing.uid, existing.gid, mode):
        raise ProjectStoreError("Could not preserve the existing .sciplot file permissions.")
    if (adjusted.device, adjusted.inode, adjusted.size, adjusted.mtime_ns) != (
        staged.device, staged.inode, staged.size, staged.mtime_ns
    ):
        raise ProjectConflict("The staged .sciplot candidate changed before save.")
    return adjusted


def _preserve_finder_tags(source_fd: int, destination_fd: int) -> bool:
    """Keep only Finder tags on the incoming inode, never quarantine or other xattrs."""
    if sys.platform == "darwin":
        return _preserve_darwin_finder_tags(source_fd, destination_fd)
    else:
        return False


def _preserve_darwin_finder_tags(source_fd: int, destination_fd: int) -> bool:
    from ctypes import CDLL, c_char_p, c_int, c_size_t, c_ssize_t, c_uint32, c_void_p, create_string_buffer, get_errno

    attrs = CDLL(None, use_errno=True)
    get = attrs.fgetxattr
    get.argtypes = [c_int, c_char_p, c_void_p, c_size_t, c_uint32, c_int]
    get.restype = c_ssize_t
    set_attr = attrs.fsetxattr
    set_attr.argtypes = get.argtypes
    set_attr.restype = c_int
    key = b"com.apple.metadata:_kMDItemUserTags"
    size = get(source_fd, key, None, 0, 0, 0)
    if size == -1 and get_errno() in {getattr(errno, 'ENOATTR', 93), errno.ENOTSUP}:
        return False
    if size < 0:
        raise OSError(get_errno(), "Could not read Finder tags from the existing project.")
    value = create_string_buffer(size)
    count = get(source_fd, key, value, size, 0, 0)
    if count != size:
        raise ProjectConflict("The existing .sciplot Finder tags changed before save.")
    if set_attr(destination_fd, key, value, size, 0, 0) != 0:
        raise OSError(get_errno(), "Could not preserve Finder tags in the saved project.")
    os.fsync(destination_fd)
    return True
