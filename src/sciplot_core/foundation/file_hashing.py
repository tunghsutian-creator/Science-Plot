from __future__ import annotations

import hashlib
from pathlib import Path


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def existing_file_sha256(path: Path) -> str | None:
    return file_sha256(path) if path.is_file() else None


def package_sha256(root: Path) -> str:
    """Match the installed code, renderer, skills and data to the build inventory."""
    digest = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        relative = p.relative_to(root)
        if p.name == ".DS_Store" or "__pycache__" in relative.parts:
            continue
        if p.is_symlink():
            raise ValueError("Unexpected link in SciPlot package.")
        if p.is_file() and relative != Path("INSTALL.json"):
            digest.update(relative.as_posix().encode() + b"\0")
            digest.update(bytes.fromhex(file_sha256(p)))
    return digest.hexdigest()


__all__ = ["existing_file_sha256", "file_sha256", "package_sha256"]
