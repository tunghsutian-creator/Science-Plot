"""Evaluate fixture and authorization evidence states."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sciplot_core.evidence.json_sources import (
    DATA_SUFFIXES,
    HASH_PATTERN,
)

from sciplot_core.evidence.provenance import (
    _expected_fixture_hashes,
)


def _fixture_hash_status(
    fixture: Path,
    inventory: list[dict[str, str]],
    metadata: dict[str, Any],
    provenance: dict[str, Any],
) -> tuple[str, list[dict[str, str]]]:
    expected = _expected_fixture_hashes(provenance)
    if fixture.is_file():
        direct = (
            provenance.get("fixture_sha256")
            or metadata.get("sha256")
            or metadata.get("fixture_sha256")
        )
        if isinstance(direct, str) and HASH_PATTERN.fullmatch(direct):
            expected.setdefault(fixture.name, direct.casefold())
    checks: list[dict[str, str]] = []
    for item in inventory:
        expected_hash = expected.get(Path(item["path"]).name)
        checks.append(
            {
                **item,
                "expected_sha256": expected_hash or "",
                "status": (
                    "verified"
                    if expected_hash and expected_hash == item["sha256"]
                    else ("mismatch" if expected_hash else "computed_unregistered")
                ),
            }
        )
    # Only a directory fixture owns the explicit fixture members of its manifest.
    # Upstream files and sibling single-file fixtures are not its required inputs.
    entries = provenance.get("entries")
    if fixture.is_dir() and isinstance(entries, list):
        observed = {item["path"] for item in inventory}
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("optional") is True or entry.get("required") is False:
                continue
            name, digest = entry.get("fixture_file"), entry.get("fixture_sha256")
            if (isinstance(name, str) and name not in observed and not Path(name).is_absolute()
                    and ".." not in Path(name).parts and Path(name).suffix.casefold() in DATA_SUFFIXES
                    and isinstance(digest, str) and len(digest) == 64 and HASH_PATTERN.fullmatch(digest)):
                checks.append({"path": name, "sha256": "", "expected_sha256": digest.casefold(), "status": "missing"})
    if any(item["status"] == "mismatch" for item in checks):
        return "mismatch", checks
    if not checks or any(item["status"] == "missing" for item in checks):
        return "missing", checks
    if all(item["status"] == "verified" for item in checks):
        return "verified", checks
    return "computed_unregistered", checks


def _authorization_status(
    evidence: dict[str, Any],
    metadata: dict[str, Any],
    provenance: dict[str, Any],
) -> str:
    explicit = metadata.get("authorization_status") or provenance.get(
        "authorization_status"
    )
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    if not evidence.get("real_data_evidence"):
        return "rejected_as_real_data"
    tier = str(evidence.get("tier") or "")
    license_value = str(evidence.get("license") or provenance.get("license") or "")
    if license_value and "not asserted" not in license_value.casefold():
        return "license_recorded"
    if tier.startswith("user_authorized"):
        return "user_authorized"
    if tier == "archived_project_data":
        return "user_authorized_archive"
    return "authorization_not_registered"


def _first_mapping(*values: object) -> dict[str, Any]:
    for value in values:
        if isinstance(value, dict) and value:
            return {str(key): item for key, item in value.items()}
    return {}
