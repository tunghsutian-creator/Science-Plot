"""Install staged file bytes relative to a verified Store parent."""
import ctypes
import os
import sys
from uuid import uuid4

from .errors import ProjectStoreError


def _publish_new_member(parent: int, temporary: str, name: str) -> None:
    """Give an absent owned target its only link in a single namespace operation."""
    library = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin" and hasattr(library, "renameatx_np"):
        rename, flag = library.renameatx_np, 4  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(library, "renameat2"):
        rename, flag = library.renameat2, 1  # RENAME_NOREPLACE
    else:
        raise ProjectStoreError("Atomic exclusive installation is unavailable for this output.")
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(parent, os.fsencode(temporary), parent, os.fsencode(name), flag):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), name)


def install(fd: int, name: str, data: bytes, *, mode: int = 0o600, exclusive: bool = False,
            owned_projection: bool = False) -> None:
    if owned_projection and (not name or name in {".", ".."} or "/" in name or "\x00" in name):
        raise ProjectStoreError("An owned output must be one filename in its verified parent.")
    if type(mode) is not int or not 0 <= mode <= 0o777:
        raise ProjectStoreError("Project outputs require explicit ordinary permission bits.")
    temporary = ".sciplot-write-" + uuid4().hex
    descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                         mode, dir_fd=fd)
    temporary_named = True
    try:
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if exclusive and owned_projection:
            _publish_new_member(fd, temporary, name)
            temporary_named = False
        elif exclusive:
            os.link(temporary, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        else:
            os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
            temporary_named = False
        os.fsync(fd)
    finally:
        if temporary_named:
            try:
                os.unlink(temporary, dir_fd=fd)
            except FileNotFoundError:
                pass
