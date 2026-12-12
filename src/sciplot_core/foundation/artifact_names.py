"""File identities shared by writers, discovery, pairing and historical readers."""

from __future__ import annotations

import re
from pathlib import Path


_EXPORT_SUFFIXES: dict[str, tuple[str, int | None]] = {
    "pdf": (".pdf", None), "svg": (".svg", None),
    "png_300": ("_300dpi.png", 300), "png_600": ("_600dpi.png", 600),
    "tiff_300": ("_300dpi.tiff", 300),
}


CANONICAL_EXPORT_FORMATS = frozenset(_EXPORT_SUFFIXES)
_ALIASES = {"png": "png_300", "tif_300": "tiff_300", "tiff": "tiff_300"}
_RECORDED = {"tif": "tiff_300", "tiff300": "tiff_300", "tiff_300dpi": "tiff_300"}
SUPPORTED_EXPORT_FORMATS = CANONICAL_EXPORT_FORMATS.union(_ALIASES)


def canonical_export_format(value: object, *, allow_legacy: bool = False) -> str:
    name = str(value or "").strip().casefold().replace("-", "_")
    if name in CANONICAL_EXPORT_FORMATS:
        return name
    if name in _ALIASES:
        return _ALIASES[name]
    if allow_legacy and name in _RECORDED:
        return _RECORDED[name]
    supported = ", ".join(sorted(SUPPORTED_EXPORT_FORMATS))
    raise ValueError(f"Unsupported export format {value!r}. Supported formats: {supported}.")


def canonical_figure_stem(path_value: object) -> str:
    """Use the same pairing key for a figure at every recorded resolution."""
    return re.sub(r"_\d+dpi$", "", Path(str(path_value)).stem, flags=re.IGNORECASE).casefold()


def export_suffix(value: str) -> tuple[str, int | None]:
    """One native export filename/DPI contract for every supported format."""
    return _EXPORT_SUFFIXES[canonical_export_format(value)]


def export_format_from_path(value: str | Path) -> str | None:
    """Recognize only the exact existing native export filename forms."""
    name = Path(value).name.casefold()
    return next((fmt for fmt, (suffix, _dpi) in _EXPORT_SUFFIXES.items() if name.endswith(suffix)), None)
