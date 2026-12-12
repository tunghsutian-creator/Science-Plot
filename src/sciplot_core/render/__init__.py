"""Public render API. File copying and format selection are backend independent."""

from pathlib import Path
from typing import TYPE_CHECKING, Any

from sciplot_core.foundation.json_values import json_safe as json_safe
from .export_files import _copy_veusz_exports as _copy_veusz_exports
from .formats import DEFAULT_EXPORT_FORMATS, DEFAULT_RENDER_ENGINE, _normalize_export_formats as _normalize_export_formats

if TYPE_CHECKING:
    from sciplot_core.semantic import classify_source as classify_source
    from sciplot_core.source_inspection import inspect_input_file as inspect_input_file
    from .public_api import render_to_dir


def __getattr__(name: str) -> Any:
    if name == "render_to_dir":
        from .public_api import render_to_dir

        return render_to_dir
    if name in {"inspect_input_file", "classify_source"}:
        from . import inspection

        return getattr(inspection, name)
    raise AttributeError(name)


def inspect_payload(input_path: Path, *, sheet: str | int = 0) -> dict[str, Any]:
    """Keep the two injectable source readers on the public inspection API."""
    from .inspection import inspect_payload as inspect

    from . import classify_source, inspect_input_file

    return inspect(input_path, sheet=sheet, inspect_source=inspect_input_file, classify=classify_source)


__all__ = ["DEFAULT_EXPORT_FORMATS", "DEFAULT_RENDER_ENGINE", "inspect_payload", "json_safe", "render_to_dir"]
