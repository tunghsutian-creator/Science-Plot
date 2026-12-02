"""Coordinate one exact-current specification data audit."""

from __future__ import annotations

from hashlib import sha256
import json
from importlib import import_module
from pathlib import Path
from typing import Any

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.studio_core.series_presentation import (
    effective_series_presentation,
)
from sciplot_core.veusz_worker.spec_audit.categorical_axis import (
    audit_categorical_axis,
)
from sciplot_core.veusz_worker.spec_audit.closure import (
    audit_closed_document_inventory,
)
from sciplot_core.veusz_worker.spec_audit.inventory import (
    build_spec_audit_inventory,
)
from sciplot_core.veusz_worker.spec_audit.labels import audit_legends_and_labels
from sciplot_core.veusz_worker.spec_audit.overlays import audit_overlay_inventory
from sciplot_core.veusz_worker.spec_audit.scalar_field import audit_scalar_field
from sciplot_core.veusz_worker.spec_audit.series import audit_axes_and_series


def audit_spec_data(
    document_path: Path, spec_path: Path, *, check_presentation: bool = True
) -> dict[str, Any]:
    """Prove that an exact-current VSZ still consumes its rendered data spec."""

    from PyQt6 import QtWidgets
    from sciplot_core.studio_core.qt_compat import ensure_veusz_loader_compat
    from sciplot_core.studio_core.runtime import ensure_veusz_runtime_path

    resolved_document = document_path.expanduser().resolve()
    resolved_spec = spec_path.expanduser().resolve()
    if not resolved_document.is_file():
        raise FileNotFoundError(f"Veusz document not found: {resolved_document}")
    if not resolved_spec.is_file():
        raise FileNotFoundError(f"Veusz specification not found: {resolved_spec}")
    spec_bytes = resolved_spec.read_bytes()
    spec = json.loads(spec_bytes.decode("utf-8"))
    spec_sha256 = sha256(spec_bytes).hexdigest()
    document_sha256 = file_sha256(resolved_document)
    if not isinstance(spec, dict):
        raise ValueError(f"Expected JSON object: {resolved_spec}")

    ensure_veusz_runtime_path()
    existing_app = QtWidgets.QApplication.instance()
    app = existing_app or QtWidgets.QApplication([])
    try:
        ensure_veusz_loader_compat()
        import_module("veusz.dataimport")
        document = import_module("veusz.document")
        import_module("veusz.widgets")
        loaded_document = document.Document()
        loaded_document.load(str(resolved_document))
        from sciplot_core.studio_core.veusz_numeric_persistence import FLOAT64_ENCODING, NUMERIC_ENCODING_KEY

        encoding = spec.get(NUMERIC_ENCODING_KEY)
        if encoding not in (None, FLOAT64_ENCODING):
            raise ValueError("Unsupported native one-dimensional numeric encoding.")
        loaded_document._sciplot_exact_1d = encoding == FLOAT64_ENCODING
        visible_spec = effective_series_presentation(spec)
        from sciplot_core.studio_core.categorical_display import effective_presentation

        visible_spec = effective_presentation(visible_spec)
        from sciplot_core.veusz_worker.categorical_display import audit_presentation

        audit_presentation(loaded_document, spec)
        from sciplot_core.veusz_worker.annotations import audit_native_annotations

        audit_native_annotations(loaded_document, visible_spec)
        inventory = build_spec_audit_inventory(loaded_document, visible_spec)
        inventory.check_presentation = check_presentation
        series = audit_axes_and_series(inventory, visible_spec)
        audit_legends_and_labels(inventory, visible_spec, series)
        audit_categorical_axis(inventory, visible_spec)
        allowed_scalar_dataset, visual = audit_scalar_field(inventory, visible_spec)
        allowed_polygon_paths = audit_overlay_inventory(
            loaded_document,
            visible_spec,
            visual,
            check_presentation=check_presentation,
        )
        audit_closed_document_inventory(
            inventory,
            allowed_scalar_dataset=allowed_scalar_dataset,
            allowed_polygon_paths=allowed_polygon_paths,
        )
        from sciplot_core.studio_core.current_layout_review import segmented_summary_legend

        layout: dict[str, Any] = {}
        if check_presentation and segmented_summary_legend(visible_spec):
            from sciplot_core.veusz_audit.pages import collect_page_geometry
            from sciplot_core.veusz_audit.segmented_legend_geometry import collect_segmented_legend_geometry
            from sciplot_core.veusz_audit.widget_tree import _iter_widgets

            # Reuse this audited Document and worker. Exact painted geometry is
            # additional evidence; numerical/settings inspection does not paint.
            _widgets, ordered = _iter_widgets(loaded_document)
            states, _pages = collect_page_geometry(loaded_document, import_module("veusz.document.painthelper").PaintHelper)
            layout["segmented_legend_geometry"] = collect_segmented_legend_geometry(ordered, states)
        if file_sha256(resolved_document) != document_sha256:
            raise ValueError("The Veusz document changed during its data audit.")
        if file_sha256(resolved_spec) != spec_sha256:
            raise ValueError("The Veusz specification changed during its data audit.")
        return {
            "kind": "sciplot_veusz_spec_data_audit",
            "version": 1,
            "status": "passed",
            "audit_scope": "generated_contract"
            if check_presentation
            else "current_scientific_data",
            "document": {
                "path": str(resolved_document),
                "sha256": document_sha256,
            },
            "spec": {
                "path": str(resolved_spec),
                "sha256": spec_sha256,
            },
            "units": inventory.units,
            "unit_count": len(inventory.units),
            "series_encodings": inventory.series_encoding_evidence,
            "series_encoding_count": len(inventory.series_encoding_evidence),
            **layout,
        }
    finally:
        if existing_app is None:
            app.quit()
