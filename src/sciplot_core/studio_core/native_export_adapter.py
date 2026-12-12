"""Native PDF and TIFF use one document and page."""

from pathlib import Path
from typing import Any


def paint_native_format(interface: Any, fmt: str, destination: Path) -> None:
    """Paint the ordinary export format from an already loaded native document."""
    if fmt == "pdf":
        kwargs = {"pdfdpi": 72}
    elif fmt == "tiff_300":
        kwargs = {"dpi": 300}
    else:
        raise ValueError("Only PDF and 300 dpi TIFF are supported.")
    interface.Export(str(destination), page=[0], **kwargs)
    if not destination.is_file() or destination.stat().st_size <= 0:
        raise RuntimeError(f"Veusz did not create a non-empty {fmt} export.")
