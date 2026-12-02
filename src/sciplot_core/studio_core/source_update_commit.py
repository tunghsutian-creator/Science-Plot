"""Read current or historical source-update receipts and recover proven installs."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.project_commands import ProjectCommand, ProjectCommands
from sciplot_core.studio_core.project_command_scope import project_store, query_for_apply

from sciplot_core.studio_core.source_update_files import (
    reject_symlink_path as reject_symlink_path, file_inventory as file_inventory,
    project_inventory as project_inventory,
)


def _outcome_path(project: Path, review: dict[str, Any]) -> Path:
    identity = canonical_json_sha256(review, allow_nan=False)
    path = project.parent / ".source_update_operations" / project.name / identity / "outcome.json"
    reject_symlink_path(path)
    return path


def prior_source_update_result(project: Path, review: dict[str, Any], *, validate: Callable[[], object]) -> Path | None:
    """Query the shared receipt, or import proven legacy evidence without writing it."""
    app = ProjectCommands(project_store(project))
    key = canonical_json_sha256(review, allow_nan=False)
    record = query_for_apply(app, key) if (project / ".sciplot_store/head.json").is_file() else None
    if record is not None:
        record = app.resume(ProjectCommand.from_payload(record["metadata"]))
        if record["phase"] == "reserved":
            return None
        snapshot = app.store.snapshot()
        for name, expected in record["draft"]["writes"].items():
            actual = snapshot["files"].get(name)
            if (name in snapshot.get("outside_changes", {}) or
                    ((actual["sha256"], actual["mode"]) if actual else None) !=
                    ((expected["sha256"], expected["mode"]) if expected else None)):
                raise ValueError("The source update was interrupted or its result has changed; preserve the native and archive bytes")
        validate()
        return Path(record["artifact_root"]) / "before"
    path = _outcome_path(project, review)
    if not path.exists():
        return None
    record = json.loads(path.read_text())
    if record.get("review") != review or record.get("project") != str(project):
        raise ValueError("The historical source-update evidence changed")
    archive = Path(record["archive"])
    if archive.parent != project.parent / ".source_update_history" / project.name:
        raise ValueError("The historical source-update archive is not bound to this project")
    current = project_inventory(project)
    if current == record["result_files"] and record.get("status") != "rolled_back":
        if project_inventory(archive) != record["archived_files"]:
            raise ValueError("The historical source-update archive changed")
        validate()
        return archive
    if current == record["base_files"]:
        return None
    from sciplot_core.studio_core.source_update_recovery import restore_legacy_generation

    restore_legacy_generation(project, record, review)
    return None
