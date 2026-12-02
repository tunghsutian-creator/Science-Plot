"""Filesystem locator validation, independent of Studio project discovery."""
from pathlib import Path


def is_standalone_project(path: Path) -> bool:
    """Route .sciplot files to archive admission, including aliases it must reject."""
    return path.suffix == ".sciplot" and (path.is_symlink() or not path.is_dir())
