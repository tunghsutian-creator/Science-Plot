"""Public Studio commands. Internal clients import their implementation directly."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sciplot_core.studio_render.models import (
    IMPACT_POINT_LINE_MARKER_KIND as IMPACT_POINT_LINE_MARKER_KIND,
    IMPACT_POINT_LINE_RAW_KIND as IMPACT_POINT_LINE_RAW_KIND,
    IMPACT_POINT_LINE_SUMMARY_KIND as IMPACT_POINT_LINE_SUMMARY_KIND,
    StudioPreparationBlocked as StudioPreparationBlocked,
    StudioSeries as StudioSeries,
    StudioSourceFrame as StudioSourceFrame,
)
from sciplot_core.studio_render.series_options import resolve_series_encodings
from sciplot_core.studio_core.qt_compat import ensure_veusz_qsettings_compat
from sciplot_core.studio_core.runtime import (
    _split_formats as _split_formats,
    maybe_reexec_with_qt_runtime,
    upstream_status,
)
from sciplot_core.studio_core.project_export import export_project_document, verify_project_delivery
from sciplot_core.studio_core.delivery_recovery import preview_delivery_recovery, apply_delivery_recovery
from sciplot_core.studio_core.source_content_observation import (
    CurrentMappingObservationUnavailable,
    observe_studio_source_content,
    resolve_studio_mapping_application,
)
from sciplot_core.studio_core.source_update import preview_project_source_update, apply_project_source_update
from sciplot_core.studio_core.impact_series import (
    _impact_point_line_series_from_source as _impact_point_line_series_from_source,
)
from sciplot_core.studio_core.figure_set_state import (
    _read_studio_figure_set,
    _replace_studio_figure_set_path,
    _studio_figure_set_export_scope as _studio_figure_set_export_scope,
    build_studio_figure_set_export_scope,
)
from sciplot_core.studio_render.series_transforms import (
    _apply_template_series_transforms as _apply_template_series_transforms,
)
from sciplot_core.studio_core.persistence import (
    _validate_staged_veusz_document,
    atomic_save_veusz_document as _atomic_save_veusz_document,
    migrate_studio_document_unit_labels,
)
from sciplot_core.studio_render.terminal_contract import (
    derive_terminal_render_data_contract as derive_terminal_render_data_contract,
)
from sciplot_core.studio_core.native_export_commands import export_native_document_artifacts
from sciplot_core.studio_core.export_execution import export_studio_document
from sciplot_core.studio_core.studio_prepare import prepare_studio_document as _prepare_studio_document
from sciplot_core.studio_core.standalone_receipt import publish_standalone_export_receipt
from sciplot_core.studio_core.publish_run import publish_studio_export_run
from sciplot_core.studio_core.context import resolve_studio_project_context
from sciplot_core.studio_core.studio_command import run_studio_command
from sciplot_core.studio_core.veusz_series_revision import (
    VeuszSeriesRevisionError,
    apply_veusz_series_revision,
    can_revert_veusz_series_revision,
    has_pending_veusz_series_revision,
    inspect_veusz_series_revision,
    preview_veusz_series_revision,
    revert_veusz_series_revision,
)
from sciplot_core.studio_core.series_revision_persistence import commit_project_series_revision


def atomic_save_veusz_document(document: Any, target: Path) -> dict[str, Any]:
    """Save through the split persistence module while preserving patch seams."""

    return _atomic_save_veusz_document(
        document,
        target,
        staged_validator=_validate_staged_veusz_document,
    )


def prepare_studio_document(
    target: str | Path,
    *,
    output_root: Path | None = None,
    delivery_root: Path | None = None,
    rule_id: str | None = None,
    template: str | None = None,
    project_name: str | None = None,
    regenerate_generated: bool = False,
    _new_creation: bool = False,
) -> dict[str, Any]:
    """Prepare through the split core while preserving transaction patch seams."""

    creation_option: dict[str, Any] = {"_new_creation": True} if _new_creation else {}
    return _prepare_studio_document(
        target,
        output_root=output_root,
        delivery_root=delivery_root,
        rule_id=rule_id,
        template=template,
        project_name=project_name,
        regenerate_generated=regenerate_generated,
        figure_set_path_replacer=_replace_studio_figure_set_path,
        **creation_option,
    )


def read_studio_figure_set(project_dir: Path) -> dict[str, Any] | None:
    """Return the validated, canonical-path Studio figure-set registry."""

    return _read_studio_figure_set(project_dir.expanduser().resolve())


__all__ = [
    "preview_delivery_recovery",
    "apply_delivery_recovery",
    "preview_project_source_update",
    "apply_project_source_update",
    "export_project_document",
    "verify_project_delivery",
    "atomic_save_veusz_document",
    "apply_veusz_series_revision",
    "build_studio_figure_set_export_scope",
    "can_revert_veusz_series_revision",
    "commit_project_series_revision",
    "has_pending_veusz_series_revision",
    "ensure_veusz_qsettings_compat",
    "export_studio_document",
    "export_native_document_artifacts",
    "maybe_reexec_with_qt_runtime",
    "migrate_studio_document_unit_labels",
    "prepare_studio_document",
    "observe_studio_source_content",
    "CurrentMappingObservationUnavailable",
    "resolve_studio_mapping_application",
    "preview_veusz_series_revision",
    "publish_standalone_export_receipt",
    "publish_studio_export_run",
    "read_studio_figure_set",
    "revert_veusz_series_revision",
    "resolve_series_encodings",
    "resolve_studio_project_context",
    "run_studio_command",
    "inspect_veusz_series_revision",
    "upstream_status",
    "VeuszSeriesRevisionError",
]
