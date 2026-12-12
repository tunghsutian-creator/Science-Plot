"""Export one exact-current Studio document and collect its artifacts."""

from __future__ import annotations

import json
from importlib import import_module
import subprocess
import sys
from sciplot_core.foundation.artifact_names import export_suffix
from sciplot_core.native_process import active_worker, run_worker
from pathlib import Path
from typing import Any
from uuid import uuid4
from sciplot_core.foundation.file_hashing import (
    existing_file_sha256,
)
from sciplot_core.delivery.contracts import normalize_export_formats

from sciplot_core.studio_core.runtime import (
    _ensure_veusz_on_path,
    _capture_process_stderr,
)

from sciplot_core.studio_core.launchers import (
    _prefer_offscreen_export_platform,
)

from sciplot_core.studio_core.json_files import (
    _read_json,
)


def _project_studio_document(project_dir: Path) -> Path | None:
    document = project_dir / "studio" / "document.vsz"
    if document.exists() and document.is_file():
        return document.resolve()
    manifest_paths = [
        project_dir / "intake_manifest.json",
        *sorted(project_dir.glob("*.sciplot.json")),
    ]
    for manifest_path in manifest_paths:
        if not manifest_path.exists():
            continue
        try:
            payload = _read_json(manifest_path)
        except Exception:
            continue
        value = payload.get("studio")
        studio = value if isinstance(value, dict) else {}
        document_value = studio.get("document")
        if isinstance(document_value, str) and document_value.strip():
            candidate = Path(document_value).expanduser()
            if not candidate.is_absolute():
                candidate = project_dir / candidate
            if candidate.exists() and candidate.is_file():
                return candidate.resolve()
    return None


def _count_veusz_series(document_path: Path) -> int:
    try:
        text = document_path.read_text(encoding="utf-8")
    except OSError:
        return 0
    count = text.count("Add('xy',")
    return max(count - text.count("Add('xy', name='category_axis_label_provider'"), 0)


def paint_native_format(interface: Any, fmt: str, destination: Path) -> None:
    """Paint the ordinary export format from an already loaded native document."""
    _, dpi = export_suffix(fmt)
    kwargs: dict[str, Any] = {"page": [0]}
    if dpi is not None:
        kwargs["dpi"] = dpi
    if fmt == "pdf":
        kwargs["pdfdpi"] = 72
    interface.Export(str(destination), **kwargs)
    if not destination.is_file() or destination.stat().st_size <= 0:
        raise RuntimeError(f"Veusz did not create a non-empty {fmt} export.")


def export_studio_document(
    document_path: Path,
    *,
    formats: list[str],
    output_dir: Path | None = None,
    audit_spec_path: Path | None = None,
    exact_scalar_grid: bool = False,
) -> dict[str, Any]:
    from sciplot_core.source_coverage.native_file_snapshots import observed_native_document

    arguments = ["export-document", str(document_path), "--formats", ",".join(normalize_export_formats(formats, default=()))]
    if output_dir is not None:
        arguments.extend(["--out", str(output_dir.expanduser().resolve())])
    if audit_spec_path is not None:
        arguments.extend(["--audit-spec", str(audit_spec_path)])
    if exact_scalar_grid:
        arguments.append("--exact-scalar-grid")
    with observed_native_document(arguments, document_path):
        return _export_studio_document(document_path, formats=formats, output_dir=output_dir,
                                       audit_spec_path=audit_spec_path, exact_scalar_grid=exact_scalar_grid)


def _export_studio_document(
    document_path: Path, *, formats: list[str], output_dir: Path | None,
    audit_spec_path: Path | None, exact_scalar_grid: bool = False,
) -> dict[str, Any]:
    from sciplot_core.veusz_runtime import (
        needs_veusz_worker_process,
        veusz_worker_environment,
    )

    normalized_formats = list(normalize_export_formats(formats, default=()))
    if not normalized_formats:
        raise ValueError("At least one export format is required.")
    resolved_output_dir = (
        output_dir.expanduser().resolve() if output_dir is not None else None
    )
    if active_worker() is not None or needs_veusz_worker_process():
        command = [
            sys.executable,
            "-m",
            "sciplot_core.veusz_worker",
            "export-document",
            str(document_path),
            "--formats",
            ",".join(normalized_formats),
        ]
        if resolved_output_dir is not None:
            command.extend(["--out", str(resolved_output_dir)])
        if audit_spec_path is not None:
            command.extend(["--audit-spec", str(audit_spec_path)])
        if exact_scalar_grid:
            command.append("--exact-scalar-grid")
        result = run_worker(
            command,
            text=True,
            capture_output=True,
            check=True,
            env=veusz_worker_environment(), cold_runner=subprocess.run,
        )
        worker_payload = json.loads(result.stdout)
        if not isinstance(worker_payload, dict):
            raise ValueError("The native export worker returned no result object")
        return worker_payload
    export_dir = resolved_output_dir or document_path.parent / "exports"
    log_root = (
        export_dir.parent if resolved_output_dir is not None else document_path.parent
    )
    stderr_log = log_root / "logs" / "veusz_export_stderr.log"
    exports: list[dict[str, Any]] = []
    pending_exports: list[dict[str, Any]] = []
    cleanup_warnings: list[str] = []
    document_sha256_before = existing_file_sha256(document_path)
    document_sha256_after = document_sha256_before
    try:
        with _capture_process_stderr(stderr_log):
            _prefer_offscreen_export_platform()
            _ensure_veusz_on_path()
            from sciplot_core.studio_core.qt_compat import ensure_veusz_loader_compat

            ensure_veusz_loader_compat()
            from PyQt6 import QtWidgets
            document = import_module("veusz.document")
            import_module("veusz.dataimport")
            import_module("veusz.widgets")
            CommandInterface = document.CommandInterface
            existing_app = QtWidgets.QApplication.instance()
            app = existing_app or QtWidgets.QApplication([])
            try:
                doc = document.Document()
                doc._sciplot_exact_scalar_grid = exact_scalar_grid
                doc.load(str(document_path))
                interface = CommandInterface(doc)
                export_dir.mkdir(parents=True, exist_ok=True)
                for fmt in normalized_formats:
                    suffix, _ = export_suffix(fmt)
                    output_path = export_dir / f"{document_path.stem}{suffix}"
                    temporary_path = export_dir / (
                        f".{document_path.stem}.{uuid4().hex}{suffix}"
                    )
                    paint_native_format(interface, fmt, temporary_path)
                    pending_exports.append(
                        {
                            "format": fmt,
                            "temporary_path": temporary_path,
                            "output_path": output_path,
                            "sha256": existing_file_sha256(temporary_path),
                        }
                    )
            finally:
                if existing_app is None:
                    app.quit()
        document_sha256_after = existing_file_sha256(document_path)
        if document_sha256_before != document_sha256_after:
            raise RuntimeError(
                "The Veusz document changed while SciPlot was exporting it; "
                "the generated files were not accepted as exact-current evidence."
            )
        replacements: list[dict[str, Any]] = []
        try:
            for pending in pending_exports:
                temporary_path = pending["temporary_path"]
                output_path = pending["output_path"]
                backup_path = (
                    export_dir / f".{output_path.name}.{uuid4().hex}.previous"
                    if output_path.exists()
                    else None
                )
                replacement = {
                    "output_path": output_path,
                    "backup_path": backup_path,
                    "installed": False,
                }
                replacements.append(replacement)
                if backup_path is not None:
                    output_path.replace(backup_path)
                temporary_path.replace(output_path)
                replacement["installed"] = True
                actual_hash = existing_file_sha256(output_path)
                if (
                    not output_path.is_file()
                    or output_path.stat().st_size <= 0
                    or actual_hash != pending["sha256"]
                ):
                    raise RuntimeError(
                        f"Installed {pending['format']} export failed its "
                        "post-replacement hash check."
                    )
                exports.append(
                    {
                        "format": pending["format"],
                        "path": str(output_path),
                        "exists": True,
                        "size_bytes": output_path.stat().st_size,
                        "sha256": actual_hash,
                    }
                )
            if existing_file_sha256(document_path) != document_sha256_before:
                raise RuntimeError(
                    "The Veusz document changed while SciPlot was publishing "
                    "the export set; the prior canonical files were restored."
                )
        except Exception:
            exports.clear()
            for replacement in reversed(replacements):
                output_path = replacement["output_path"]
                backup_path = replacement["backup_path"]
                if replacement["installed"] and output_path.exists():
                    output_path.unlink()
                if backup_path is not None and backup_path.exists():
                    backup_path.replace(output_path)
            raise
        else:
            for replacement in replacements:
                backup_path = replacement["backup_path"]
                if backup_path is not None and backup_path.exists():
                    try:
                        backup_path.unlink()
                    except OSError as exc:
                        cleanup_warnings.append(
                            f"Could not remove committed export backup "
                            f"{backup_path}: {exc}"
                        )
    finally:
        for pending in pending_exports:
            temporary_path = pending["temporary_path"]
            if temporary_path.exists():
                try:
                    temporary_path.unlink()
                except OSError as exc:
                    cleanup_warnings.append(
                        f"Could not remove uncommitted export temporary file "
                        f"{temporary_path}: {exc}"
                    )
    payload: dict[str, Any] = {
        "kind": "sciplot_studio_export",
        "document": str(document_path),
        "document_sha256": document_sha256_after,
        "export_dir": str(export_dir),
        "exports": exports,
    }
    if stderr_log.exists():
        payload["stderr_log"] = str(stderr_log)
    if cleanup_warnings:
        payload["cleanup_warnings"] = cleanup_warnings
    if audit_spec_path is not None:
        from sciplot_core.source_coverage.document_audit import _audit_exact_document_data
        from sciplot_core.veusz_worker.spec_audit import audit_spec_data

        payload["document_audit"], _ = _audit_exact_document_data(
            document_path=document_path, spec_path=audit_spec_path,
            check_presentation=False, audit_runner=audit_spec_data,
        )
        if payload["document_audit"]["document"]["sha256"] != document_sha256_after:
            raise RuntimeError("The Veusz document changed between export and scientific audit.")
    return payload
