"""Pure NoFollow canonical path validation shared by host composition."""
from pathlib import Path
from stat import S_ISDIR


def canonical_path(value: Path) -> Path:
    path = value.expanduser().absolute()
    reject_symlink_path(path, error=f"Managed project queries cannot follow a symlink: {path}")
    return path.resolve()


def directory_identity(path: Path, *, error: str = "The selected output is not its original directory.") -> list[int]:
    info = path.lstat()
    if not S_ISDIR(info.st_mode):
        raise ValueError(error)
    return [info.st_dev, info.st_ino]


def paths_overlap(left: Path, right: Path) -> bool:
    return left.is_relative_to(right) or right.is_relative_to(left)


def reject_symlink_path(path: Path, *, error: str | None = None) -> None:
    """Check every component. The historical Studio writer retains its pinned function."""
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ValueError(error or f"Source update cannot follow symbolic links: {part}")
