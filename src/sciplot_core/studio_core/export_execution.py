"""Select the project command or the standalone native export adapter."""
from pathlib import Path
from typing import Any, TypedDict
from sciplot_core.studio_core.native_export_adapter import (
    _project_studio_document as _project_studio_document, _count_veusz_series as _count_veusz_series,
)


class _OptionalExportArguments(TypedDict, total=False):
    audit_spec_path: Path
    exact_scalar_grid: bool


def optional_export_arguments(*, audit_spec_path: Path | None = None, exact_scalar_grid: bool = False) -> _OptionalExportArguments:
    """Legacy native exporters receive only requested audit or exact-grid extensions."""
    arguments: _OptionalExportArguments = {}
    if audit_spec_path is not None:
        arguments["audit_spec_path"] = audit_spec_path
    if exact_scalar_grid:
        arguments["exact_scalar_grid"] = True
    return arguments


def export_studio_document(document_path: Path, *, formats: list[str], output_dir: Path | None = None,
                           audit_spec_path: Path | None = None, exact_scalar_grid: bool = False) -> dict[str, Any]:
    from sciplot_core.studio_core.context import _project_context_for_document
    if output_dir is None and not exact_scalar_grid and _project_context_for_document(document_path) is not None:
        from sciplot_core.studio_core.native_export_commands import export_saved_native
        return export_saved_native(document_path, formats=formats, audit_spec_path=audit_spec_path)
    from sciplot_core.studio_core.native_export_adapter import export_studio_document as export_private
    return export_private(document_path, formats=formats, output_dir=output_dir, audit_spec_path=audit_spec_path,
                          **({"exact_scalar_grid": True} if exact_scalar_grid else {}))
