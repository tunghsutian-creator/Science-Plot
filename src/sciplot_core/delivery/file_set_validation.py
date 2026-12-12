"""Validate recorded delivery files against live paths and hashes."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from stat import S_ISREG
from typing import Any, TypedDict
from sciplot_core.foundation.canonical_paths import directory_identity, reject_symlink_path
from sciplot_core.studio_core.source_update_files import file_inventory
from sciplot_core.foundation.file_hashing import existing_file_sha256, file_sha256
from sciplot_core.project_store.runtime import projected_runtime_artifact


class FigureInstall(TypedDict):
    """Persisted witness for one selected revision and the directory that was staged."""
    directory_identity: list[int]
    revision_token: dict[str, Any]
    result: dict[str, Any]


def figure_install_receipt(stage: Path, token: dict[str, Any], result: dict[str, Any]) -> FigureInstall:
    return {"directory_identity": directory_identity(stage, error="The selected output is no longer a real directory."),
            "revision_token": token, "result": result}


def figure_export_hashes(exports: Iterable[Mapping[str, str]]) -> dict[str, str]:
    return {Path(item["path"]).name: item["sha256"] for item in exports}


def installed_figure_matches(out: Path, token: dict[str, Any], result: dict[str, Any], receipt: FigureInstall) -> bool:
    from sciplot_core.delivery.filesystem_metadata import is_delivery_finder_metadata

    if receipt["revision_token"] != token or receipt["result"] != result:
        return False
    try:
        reject_symlink_path(out)
        if directory_identity(out) != receipt["directory_identity"]:
            return False
        expected = figure_export_hashes(result["exports"])
        actual = {path.name: path for path in out.iterdir() if not is_delivery_finder_metadata(path)}
        return (actual.keys() == expected.keys()
                and all(S_ISREG(path.lstat().st_mode) and file_sha256(path) == expected[name]
                        for name, path in actual.items()))
    except (OSError, ValueError):
        return False


def _recorded_file_set(
    records: object,
    *,
    directory: Path,
    suffixes: set[str],
    hash_field: str,
    required: bool = True,
) -> dict[str, Any]:
    directory = directory.resolve()
    live_files = (
        {
            path.resolve()
            for path in directory.iterdir()
            if path.suffix.casefold() in suffixes and path.is_file()
        }
        if directory.is_dir()
        else set()
    )
    recorded_files: set[Path] = set()
    invalid: list[dict[str, Any]] = []
    if not isinstance(records, list):
        return {
            "passed": False,
            "live_files": sorted(str(path) for path in live_files),
            "recorded_files": [],
            "invalid": [{"reason": "records_missing"}],
        }
    for record in records:
        if not isinstance(record, dict):
            invalid.append({"reason": "record_not_object"})
            continue
        path_value = record.get("path")
        if not isinstance(path_value, str) or not path_value.strip():
            invalid.append({"reason": "path_missing", "record": record})
            continue
        expected_hash = str(record.get(hash_field) or "").strip()
        declared = Path(path_value).expanduser()
        if (declared.suffix.casefold() not in suffixes or len(expected_hash) != 64
                or any(char not in "0123456789abcdef" for char in expected_hash)):
            invalid.append({"reason": "file_or_hash_invalid", "path": str(declared)})
            continue
        path = projected_runtime_artifact(declared).resolve()
        in_scope = path.parent == directory and path.suffix.casefold() in suffixes
        actual_hash = existing_file_sha256(path) if in_scope else None
        valid = actual_hash == expected_hash and path.stat().st_size > 0
        if not valid:
            invalid.append(
                {
                    "reason": "file_or_hash_invalid",
                    "path": str(path),
                    "expected_sha256": expected_hash or None,
                    "actual_sha256": actual_hash,
                }
            )
        if path in recorded_files:
            invalid.append(
                {
                    "reason": "duplicate_record_path",
                    "path": str(path),
                }
            )
        recorded_files.add(path)
    return {
        "passed": (bool(live_files) or not required) and not invalid and live_files == recorded_files,
        "live_files": sorted(str(path) for path in live_files),
        "recorded_files": sorted(str(path) for path in recorded_files),
        "invalid": invalid,
    }


def rendered_file_sets(records: object, *, directory: Path) -> dict[str, dict[str, Any]]:
    """The finite supported figure formats share one exact file-set owner."""
    from sciplot_core.delivery.filesystem_metadata import is_delivery_finder_metadata
    from sciplot_core.foundation.artifact_names import canonical_export_format
    from sciplot_core.foundation.artifact_names import export_format_from_path

    result: dict[str, dict[str, Any]] = {}
    for kind, suffixes in (("pdf", {".pdf"}), ("tiff", {".tif", ".tiff"}), ("png", {".png"}), ("svg", {".svg"})):
        rows = ([item for item in records if isinstance(item, dict)
                 and Path(str(item.get("path") or "")).suffix.casefold() in suffixes]
                if isinstance(records, list) else None)
        result[kind] = _recorded_file_set(rows, directory=directory, suffixes=suffixes,
            hash_field="delivery_sha256", required=kind in {"pdf", "tiff"})
    actual = {path.resolve() for path in directory.iterdir() if not is_delivery_finder_metadata(path)} if directory.is_dir() else set()
    declared = {projected_runtime_artifact(str(item["path"])).resolve() for item in records
                if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"].strip()} if isinstance(records, list) else set()
    def format_matches(item: dict[str, Any]) -> bool:
        value = item.get("export_format") or item.get("format")
        if not value:
            return True
        try:
            return canonical_export_format(value) == export_format_from_path(item.get("path", ""))
        except ValueError:
            return False

    declared_formats = all(format_matches(item) for item in records if isinstance(item, dict)) if isinstance(records, list) else False
    result["all_formats"] = {"passed": bool(declared_formats and isinstance(records, list)
        and all(isinstance(item, dict) and export_format_from_path(str(item.get("path") or "")) is not None for item in records)
        and actual == declared), "live_files": sorted(str(path) for path in actual),
        "recorded_files": sorted(str(path) for path in declared)}
    return result


def additional_figure_contract_current(records: object, manifest: dict[str, Any]) -> bool:
    """Requested extra formats cannot disappear with their entire record/file."""
    from sciplot_core.delivery.plan_binding import figure_artifact_hashes_current
    from sciplot_core.figure_plan.artifact_locations import artifact_path_key
    from sciplot_core.foundation.artifact_names import export_format_from_path

    def extra(path: object) -> bool:
        return isinstance(path, str) and export_format_from_path(path) in {"png_300", "png_600", "svg"}

    expected: set[str] = set()
    result = manifest.get("result")
    if isinstance(result, dict) and isinstance(result.get("exports"), list):
        expected.update(item["path"] for item in result["exports"] if isinstance(item, dict) and extra(item.get("path")))
    if isinstance(manifest.get("figures"), list):
        expected.update(path for path in manifest["figures"] if extra(path))
    plan = manifest.get("resolved_figure_plan")
    if isinstance(plan, dict):
        for outcome in plan.get("outcomes", []):
            if isinstance(outcome, dict):
                expected.update(path for path in outcome.get("artifacts", []) if extra(path))
    rows = [item for item in records if isinstance(item, dict) and extra(item.get("path"))] if isinstance(records, list) else []
    actual: list[str] = []
    for row in rows:
        source = row.get("source")
        if not isinstance(source, str) or not source.strip():
            return False
        actual.append(source)
    if {artifact_path_key(path) for path in expected} != {artifact_path_key(path) for path in actual}:
        return False
    return not rows or figure_artifact_hashes_current(rows)


def installed_snapshot_matches(
    destination: Path, files: Mapping[str, str], *, pending_candidate: Path | None,
    inventory: Callable[[Path], dict[str, str]] = file_inventory,
) -> bool:
    """A pending candidate can only recover an install that consumed its stage."""
    if pending_candidate is not None and (pending_candidate.exists() or pending_candidate.is_symlink()):
        return False
    return bool(files) and inventory(destination) == files


def installed_paper_matches(out: Path, witness: dict[str, Any] | None, *, flat: bool = False) -> bool:
    try:
        return bool(witness and directory_identity(out) == witness["directory_identity"]
                    and (not flat or {entry.name for entry in out.iterdir()} == set(witness["files"]))
                    and installed_snapshot_matches(out, witness["files"],
                                                                    pending_candidate=Path(witness["path"])))
    except (OSError, ValueError):
        return False
