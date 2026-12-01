"""Identity and platform metadata for standalone archive publication."""

import errno
import os
import sys
from typing import NamedTuple

from sciplot_core.project_store.errors import ProjectConflict, ProjectStoreError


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
