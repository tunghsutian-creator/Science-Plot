"""One canonical-path expectation for each current scientific input file."""

from pathlib import Path
from typing import Any

from sciplot_core.foundation.source_locations import resolve_source_path
from sciplot_core.project_lifecycle.errors import EngineError


def physical_path(path: str) -> str:
    """The existing filesystem-path identity, never an equal-content identity."""
    return str(Path(path).resolve())


def source_groups(document: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for source in document["scientific"]["data_sources"]:
        groups.setdefault(physical_path(source["path"]), []).append(source)
    return groups


def input_role(groups: dict[str, list[dict[str, Any]]], name: str, host_files: set[str]) -> str | None:
    """Match declared literals/host pins before an exact projected-source lookup."""
    from sciplot_core.foundation.source_locations import selected_source_resolver
    from sciplot_core.project_store.runtime import ProjectSourceResolver
    from sciplot_core.project_store.errors import ProjectStoreError

    key = physical_path(name)
    if key in groups or key in host_files:
        return key
    resolver = selected_source_resolver()
    if isinstance(resolver, ProjectSourceResolver):
        try:
            key = physical_path(resolver.literal_path(Path(name)))
        except (OSError, ProjectStoreError):
            return None
        if key in groups:
            return key
    return None


def source_input_path(document: dict[str, Any], path: str, sha256: str) -> Path:
    """Resolve each declared source identity; host pins retain their literal path."""
    return matched_source_path(source_groups(document).get(physical_path(path), []), path, sha256)


def matched_source_path(matching: list[dict[str, Any]], path: str, sha256: str) -> Path:
    if not matching:
        return Path(path)
    locations = [resolve_source_path(source["path"], expected_sha256=sha256, source_id=source["source_id"])
                 for source in matching]
    if len({location.resolve() for location in locations}) != 1:
        raise EngineError("managed_source_locator_conflict", "One sealed original file cannot resolve to conflicting physical versions.")
    return locations[0]


def add_input(files: dict[str, str], path: str, sha256: str) -> None:
    canonical = physical_path(path)
    if canonical in files and files[canonical] != sha256:
        raise EngineError("managed_input_identity_conflict", "One physical input path cannot have conflicting expected hashes.",
                          action="inspect_document", path=canonical)
    files[canonical] = sha256
