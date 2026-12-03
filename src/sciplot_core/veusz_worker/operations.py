"""Run export, document audit, state inspection, and label migration operations."""

from __future__ import annotations

from pathlib import Path
from importlib import import_module
from typing import Any

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.terminal_source_binding_wire import (
    consume_terminal_source_binding_environment,
    consume_terminal_source_prepared_environment,
)
from sciplot_core.veusz_worker.widget_bindings import (
    _settings_snapshot,
)


def export_request(request_path: Path, *, formats: list[str]) -> dict[str, Any]:
    """Compile one request to VSZ, then export through the production renderer."""

    from sciplot_core.studio_core.export_execution import export_studio_document
    from sciplot_core.studio_core.studio_prepare import prepare_studio_document

    resolved_request = request_path.expanduser().resolve()
    terminal_source_binding = consume_terminal_source_binding_environment(
        resolved_request
    )
    terminal_source_prepared = consume_terminal_source_prepared_environment()
    from sciplot_core.studio_core.preparation_artifacts import export_private_request

    private = export_private_request(resolved_request, formats=formats,
        terminal_source_binding=terminal_source_binding,
        terminal_source_prepared=terminal_source_prepared)
    if private is not None:
        return private
    payload = prepare_studio_document(
        resolved_request,
        _terminal_source_binding=terminal_source_binding,
        _terminal_source_prepared=terminal_source_prepared,
    )
    document_path = Path(str(payload["document"]))
    export_payload = export_studio_document(document_path, formats=formats)
    payload["exports"] = export_payload["exports"]
    return payload


def export_document(
    document_path: Path,
    *,
    formats: list[str],
    output_dir: Path | None = None,
    audit_spec_path: Path | None = None,
    exact_scalar_grid: bool = False,
) -> dict[str, Any]:
    """Export the exact current VSZ without regenerating it."""

    from sciplot_core.studio_core.export_execution import export_studio_document

    return export_studio_document(
        document_path.expanduser().resolve(),
        formats=formats,
        output_dir=output_dir.expanduser().resolve()
        if output_dir is not None
        else None,
        **({"audit_spec_path": audit_spec_path} if audit_spec_path is not None else {}),
        **({"exact_scalar_grid": True} if exact_scalar_grid else {}),
    )


def audit_documents(document_paths: list[Path]) -> dict[str, Any]:
    """Inspect exact current VSZ state through Veusz without rewriting it."""

    from PyQt6 import QtWidgets

    from sciplot_core.studio_core.qt_compat import ensure_veusz_loader_compat
    from sciplot_core.studio_core.runtime import ensure_veusz_runtime_path

    ensure_veusz_runtime_path()
    import_module("veusz.dataimport")
    import_module("veusz.document")
    import_module("veusz.widgets")
    ensure_veusz_loader_compat()
    existing_app = QtWidgets.QApplication.instance()
    app = existing_app or QtWidgets.QApplication([])
    try:
        from sciplot_core.veusz_audit import audit_veusz_documents

        return audit_veusz_documents(
            [path.expanduser().resolve() for path in document_paths]
        )
    finally:
        if existing_app is None:
            app.quit()


def inspect_document_state(
    document_path: Path, *, include_font_evidence: bool = False, legacy_custody: bool = False,
) -> dict[str, Any]:
    """Reopen exact saved state and advertise the shared safe setting subset."""
    from sciplot_core.native_settings import editable_fields
    from sciplot_core.veusz_worker.document_edit import loaded_native_document

    resolved_document = document_path.expanduser().resolve()
    before = file_sha256(resolved_document)
    with loaded_native_document(resolved_document,strict_legacy_imports=legacy_custody) as loaded_document:
        if legacy_custody:
            from .legacy_dependencies import legacy_dependencies

            dependencies = legacy_dependencies(loaded_document)
        materialized_widgets: dict[str, dict[str, Any]] = {}

        def collect(path: str, node: Any) -> None:
            materialized_widgets[str(path)] = {
                "name": str(getattr(node, "name", "")),
                "type": str(getattr(node, "typename", "")),
                "settings": _settings_snapshot(getattr(node, "settings", None)),
                "editable_fields": editable_fields(loaded_document, node, safe_only=True),
            }

        loaded_document.walkNodes(collect, nodetypes=("widget",))
        datasets = sorted(str(name) for name in loaded_document.data)
        pages = [str(page.name) for page in loaded_document.basewidget.children]
        linked_files = sorted(
            str(link.filename) for link in loaded_document.getLinkedFiles()
        )
        if include_font_evidence:
            from sciplot_core.veusz_worker.font_evidence import collect_font_preflight

            font_evidence = collect_font_preflight(loaded_document, materialized_widgets)
    if file_sha256(resolved_document) != before:
        raise ValueError("The source document changed during native inspection.")
    result = {
        "kind": "sciplot_veusz_document_state", "version": 1, "status": "passed",
        "document": {"path": str(resolved_document), "sha256": before},
        "widgets": materialized_widgets, "widget_count": len(materialized_widgets),
        "datasets": datasets, "pages": pages, "linked_files": linked_files,
    }
    if include_font_evidence:
        result["font_evidence"] = font_evidence
    if legacy_custody:
        result["legacy_dependencies"] = dependencies
    return result


def migrate_unit_labels(document_path: Path) -> dict[str, Any]:
    """Apply the global unit-expression contract to one exact-current VSZ."""

    from sciplot_core.studio_core.persistence import (
        migrate_studio_document_unit_labels,
    )

    return migrate_studio_document_unit_labels(document_path.expanduser().resolve())
