"""Validate every path component before installing a delivery."""
from pathlib import Path








def reject_symlink_path(path: Path, *, error: str | None = None) -> None:
    """Check the selected path as well as every parent."""
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ValueError(error or f"Source update cannot follow symbolic links: {part}")
