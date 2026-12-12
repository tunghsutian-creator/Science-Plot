"""Validate required export formats and canonical PDF/TIFF pairing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sciplot_core.delivery.figure_pairing import pairing_report
from sciplot_core.foundation.json_io import read_json_object
from sciplot_core.foundation.artifact_names import canonical_export_format, canonical_figure_stem


def _normalized_export_format(value: object) -> str | None:
    try:
        normalized = canonical_export_format(value, allow_legacy=True)
    except ValueError:
        return None
    return normalized


def _required_export_formats(
    output_dir: Path, profile: dict[str, Any]
) -> tuple[dict[str, Any], set[str]]:
    required = {"pdf"}
    sources = ["qa_pdf_contract"]

    profile_formats = profile.get("required_formats")
    if not isinstance(profile_formats, list):
        formats_value = profile.get("formats")
        formats_block = formats_value if isinstance(formats_value, dict) else {}
        profile_formats = formats_block.get("required")
    if isinstance(profile_formats, list):
        sources.append("publication_profile")
        required.update(
            normalized
            for value in profile_formats
            if (normalized := _normalized_export_format(value)) is not None
        )

    request_payload = read_json_object(output_dir / "request_snapshot.json")
    if request_payload is None:
        manifest = read_json_object(output_dir / "manifest.json")
        request_payload = (
            manifest.get("request") if isinstance(manifest, dict) else None
        )
    requested: set[str] = set()
    if isinstance(request_payload, dict) and isinstance(
        request_payload.get("exports"), list
    ):
        sources.append("request_exports")
        requested = {
            normalized
            for value in request_payload["exports"]
            if (normalized := _normalized_export_format(value)) is not None
        }
        required.update(requested)
    return {"formats": sorted(required), "sources": sources}, requested


def _canonical_pairing_report(
    pdfs: list[dict[str, Any]],
    tiffs: list[dict[str, Any]],
    *,
    required_formats: set[str],
) -> dict[str, Any]:
    def index(reports: list[dict[str, Any]]) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        for report in reports:
            path = str(report["path"])
            result.setdefault(canonical_figure_stem(path), []).append(path)
        return result

    return pairing_report(index(pdfs), index(tiffs), required_formats=required_formats)
