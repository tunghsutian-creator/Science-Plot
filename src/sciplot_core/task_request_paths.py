"""Bind task input and output paths before task execution reserves state."""

from pathlib import Path
from typing import Any

from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.foundation.source_tree import source_tree_sha256
from sciplot_core.project_lifecycle.figure_observation import resolve_project_path
from sciplot_core.task_contract import TaskControlError
from sciplot_core.task_semantic_contract import archive_task_target


def normalize_task_paths(request: dict[str, Any]) -> tuple[str | None, dict[str, str] | None, str | None]:
    """Normalize the wire request in place and return the original input witness."""
    source_hashes = None
    archive_target = archive_task_target(request)
    if archive_target is not None:
        from sciplot_core.task_semantic_creation import canonical_semantic_source

        target = canonical_path(Path(archive_target))
        if target.suffix != ".sciplot":
            raise TaskControlError("invalid_project_file_target", "Choose an exact .sciplot filename.")
        request["append_to" if "append_to" in request else "project_file"] = str(target)
        archive_target = str(target)
        if "source" in request:
            request["source"] = str(canonical_path(Path(request["source"])))
            digest = None if ("heatmap" in request or "relaxation" in request) else source_tree_sha256(Path(request["source"]))
        else:
            request["sources"] = [str(canonical_semantic_source(Path(value))) for value in request["sources"]]
            digest = None
    elif "intent" in request:
        from sciplot_core.task_semantic_creation import normalize_sources

        source_hashes = normalize_sources(request)
        digest = None
    elif request["action"] in {"create", "update_source"}:
        source = canonical_path(Path(request["source"]))
        digest = source_tree_sha256(source)
        if digest is None:
            raise TaskControlError("source_not_found", "未找到原始数据文件或目录。")
        request["source"] = str(source)
    else:
        digest = None
    if request["action"] != "create":
        request["project"] = str(resolve_project_path(Path(request["project"])))
    for key in ("out", "profile"):
        if key in request:
            request[key] = str(canonical_path(Path(request[key])))
    return archive_target, source_hashes, digest


def bind_archive_creation_sources(
    request: dict[str, Any], target: Path, digest: str | None,
) -> dict[str, str] | None:
    """Check the destination and bind input bytes for a new task under its session."""
    from sciplot_core.task_semantic_creation import normalize_sources

    if "append_to" in request:
        if not target.is_file():
            raise TaskControlError("path_not_found", "Append needs an existing .sciplot file; no project was created.")
    else:
        if target.exists():
            raise TaskControlError("project_file_destination_exists", "Choose a new .sciplot filename. The existing destination was not changed.")
        if not target.parent.is_dir():
            raise TaskControlError("path_not_found", "Choose a .sciplot filename in an existing folder.")
    if "sources" in request:
        return normalize_sources(request)
    if "relaxation" in request:
        # The exact user-observed SHA is bound before the private native transaction captures it.
        return {request["source"]: request["relaxation"]["expected_source_sha256"]}
    if "heatmap" in request:
        return normalize_sources({"sources": [request["source"]]})
    if digest is None:
        raise TaskControlError("source_not_found", "Select the original table.")
    return None
