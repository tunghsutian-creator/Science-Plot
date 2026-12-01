"""Project archive, headless export command, manifest and preparation packaging."""

from __future__ import annotations

import json
import os as os
import zipfile as zipfile
from pathlib import Path
from typing import Any
from sciplot_core.foundation.json_values import json_safe
from sciplot_core.foundation.path_names import safe_filename
from sciplot_core.assisted_cleanup import (
    CLEANUP_REQUEST_FILENAME,
    write_cleanup_request,
)

from .archive_storage import _write_zip_snapshot_unlocked
from sciplot_core.project_manifest import (
    locked_intake_project_manifest,
)


def _write_zip(project_dir: Path, zip_path: Path) -> None:
    _write_zip_snapshot_unlocked(project_dir.expanduser().resolve(strict=True), zip_path)


def _apply_export_command_to_manifest(
    manifest: dict[str, Any], *, command: dict[str, object],
) -> None:
    """Record a headless tool in an explicitly prepared new manifest only."""
    manifest.pop("launcher", None)
    manifest.pop("launcher_contract", None)
    manifest["headless_export_command"] = json_safe(command)


def refresh_intake_project_zip(project_dir: str | Path) -> Path:
    with locked_intake_project_manifest(Path(project_dir)) as project:
        manifest_path = project / "intake_manifest.json"
        manifest = (
            json.loads(manifest_path.read_text(encoding="utf-8"))
            if manifest_path.exists()
            else {}
        )
        return _refresh_intake_project_zip_unlocked(project, manifest)


def _refresh_intake_project_zip_unlocked(
    project: Path,
    manifest: dict[str, Any],
) -> Path:
    zip_name = f"{manifest.get('project_slug') or project.name}.zip"
    zip_path = project.parent / safe_filename(zip_name)
    _write_zip_snapshot_unlocked(project, zip_path)
    return zip_path


def _read_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.exists() or not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def _write_render_failure_cleanup_request(
    *,
    run_output: Path,
    request: dict[str, Any],
    request_path: Path,
    intervention: Path,
) -> str | None:
    cleanup_request = run_output / CLEANUP_REQUEST_FILENAME
    if cleanup_request.exists():
        return str(cleanup_request)
    input_value = request.get("input")
    if not isinstance(input_value, str) or not input_value.strip():
        return None
    input_path = Path(input_value).expanduser()
    if not input_path.is_absolute():
        input_path = request_path.parent / input_path
    write_cleanup_request(
        run_output,
        _output_namespace=run_output,
        input_path=input_path,
        reason="render_failure",
        request=request,
        intervention_request=intervention if intervention.exists() else None,
        provider="codex",
    )
    return str(cleanup_request)
