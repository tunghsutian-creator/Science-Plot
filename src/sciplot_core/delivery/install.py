"""Atomically install a new validated delivery, excluding existing outputs."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import ctypes
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from sciplot_core.foundation.canonical_paths import reject_symlink_path


@contextmanager
def figure_stage(output: Path, *, prefix: str) -> Iterator[Path]:
    """Keep the private figure on the destination filesystem until its owner finishes."""
    with TemporaryDirectory(prefix=prefix, dir=output.parent) as workspace:
        stage = Path(workspace) / "figure"
        stage.mkdir()
        yield stage


def install_new_delivery(candidate: Path, delivery: Path) -> None:
    """Atomically rename a new file or directory without replacing an existing target."""
    reject_symlink_path(candidate)
    reject_symlink_path(delivery)
    library = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin" and hasattr(library, "renamex_np"):
        rename = library.renamex_np
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        result = rename(os.fsencode(candidate), os.fsencode(delivery), 0x00000004)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(library, "renameat2"):
        rename = library.renameat2
        rename.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        rename.restype = ctypes.c_int
        result = rename(
            -100, os.fsencode(candidate), -100, os.fsencode(delivery), 1
        )  # RENAME_NOREPLACE
    else:
        raise RuntimeError(
            "Atomic non-replacing delivery installation is unavailable on this platform."
        )
    if result:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(delivery))
