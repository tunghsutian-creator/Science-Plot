"""Group progress references ordinary task receipts; it stores no plotted data."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.foundation.json_io import atomic_write_json
from sciplot_core.output_contract import resolve_user_output_layout
from sciplot_core.project_lifecycle.figure_observation import resolve_project_path
from sciplot_core.foundation.canonical_paths import canonical_path, paths_overlap
from sciplot_core.task_contract import TaskControlError
from sciplot_core.task_group_contract import group_request_schema, reviewed_child_request, validate_shape
from sciplot_core.task_storage import load_task, task_location


def group_path(path: Path) -> Path:
    path = canonical_path(path)
    return path.parent if path.name == "group.json" else path


def original_paths(task: dict[str, Any]) -> tuple[str, ...]:
    return tuple(task["sources"]) if "sources" in task else (task["source"],)


def admit_reviewed_tasks(root: Path, request: dict[str, Any]) -> list[dict[str, Any]]:
    """Check the receiving archive and admit every child before capturing its originals."""
    from sciplot_core.foundation.research_destination import require_data_destination
    from sciplot_core.project_lifecycle.project_file_catalog import project_file_read_session

    archive = request["archive_review"]
    target = Path(archive["project_file"])
    if paths_overlap(root, target):
        raise TaskControlError("group_archive_path_overlap", "Use separate locations for intake state and saved archive.")
    if "expected_project_id" in archive:
        with project_file_read_session(target, logical=True) as opened:
            if (opened.project_id, opened.opened_generation) != (archive["expected_project_id"], archive["expected_generation"]):
                raise TaskControlError("group_archive_generation_conflict", "Open the exact existing receiving archive before planning.")
    else:
        require_data_destination(target)
        if target.exists() or target.is_symlink():
            raise TaskControlError("group_archive_destination_exists", "Choose a fresh .sciplot path; no existing archive is replaced.")

    tasks = []
    for item in request["items"]:
        task = reviewed_child_request(item["request"], archive)
        task_location(task, root)
        if any(paths_overlap(target, Path(origin)) for origin in original_paths(task)):
            raise TaskControlError("group_archive_source_overlap", "Keep the archive separate from every selected original.")
        tasks.append(task)
    return tasks


def validate_group_location(root: Path, request: dict[str, Any], *, archive_batch: bool = False) -> None:
    destinations: list[tuple[str, Path]] = []
    sources = []
    for item in request["items"]:
        task = item["request"]
        task_location(task, root)  # Includes original source/project/delivery boundaries.
        if task["action"] == "create":
            inputs = [Path(value) for value in original_paths(task)]
            sources.extend(inputs)
            if archive_batch:
                continue  # A shared archive publishes no source-relative output.
            source = inputs[0]  # Matches the single task's default output naming only.
            layout = resolve_user_output_layout(source, requested_delivery_root=task.get("out"))
            destinations.extend((item["id"], path) for path in (layout.workspace_root, layout.delivery_root))
        else:
            if task["action"] == "update_source":
                sources.append(Path(task["source"]))
            destinations.append((item["id"], resolve_project_path(Path(task["project"]))))
    for index, (identifier, path) in enumerate(destinations):
        for other_id, other in destinations[:index]:
            if identifier != other_id and paths_overlap(path, other):
                raise TaskControlError("group_output_overlap", "不同实验需要独立项目和输出目录。")
        for source in sources:
            if paths_overlap(path, source):
                raise TaskControlError("group_source_overlap", "成图目录不能与实验组的任何原始输入重叠。")


def save_group(root: Path, state: dict[str, Any]) -> None:
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    state["state_sha256"] = canonical_json_sha256({k: v for k, v in state.items() if k != "state_sha256"}, allow_nan=False)
    atomic_write_json(canonical_path(root / "group.json"), state)


def load_group(root: Path) -> dict[str, Any]:
    state = json.loads(canonical_path(root / "group.json").read_text())
    if (not isinstance(state, dict) or state.get("kind") != "sciplot_task_group"
            or state.get("version") != 1 or state.get("group_dir") != str(root)):
        raise TaskControlError("invalid_task_group", "实验组记录的位置或版本不匹配。")
    digest = canonical_json_sha256({k: v for k, v in state.items() if k != "state_sha256"}, allow_nan=False)
    if digest != state.get("state_sha256"):
        raise TaskControlError("group_record_changed", "实验组记录已变化，请保留原记录。")
    validate_shape(state["request"], group_request_schema())
    return dict(state)


def step_state(step: dict[str, Any]) -> dict[str, Any] | None:
    if "managed_preset" in step:
        from sciplot_core.task_group_managed_preset import step_result

        return step_result(step)
    path = canonical_path(Path(step["task_dir"]))
    if not path.exists():
        return None
    return load_task(path)


def active_step(item: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    for step in item["steps"]:
        state = step_state(step)
        if state is None or state["status"] != "complete":
            return step, state
    step = item["steps"][-1]
    return step, step_state(step)


def original_source_current(state: dict[str, Any] | None) -> bool | None:
    """Use the child task's complete frozen source evidence for group guards and views."""
    if not state or state["request"]["action"] != "create":
        return None
    from sciplot_core.task_semantic_creation import assert_sources_current, is_semantic

    if is_semantic(state):
        try:
            assert_sources_current(state)
        except TaskControlError as exc:
            if exc.reason_code != "source_changed":
                raise
            return False
        return True
    from sciplot_core.foundation.source_tree import source_tree_sha256

    expected = state.get("source_sha256")
    return source_tree_sha256(Path(state["request"]["source"])) == expected if expected else None
