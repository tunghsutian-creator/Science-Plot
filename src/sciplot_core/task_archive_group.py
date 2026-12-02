"""One exact shared archive for independently admitted original scientific tasks."""

from pathlib import Path
from typing import Any

from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_backends.figure_plan import capability_profile
from sciplot_core.project_lifecycle.project_file_managed_group import ARCHIVE_GROUP_RULES, append_managed_group, archive_group_member
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
from sciplot_core.studio_core.project_session import external_project_session
from sciplot_core.task_errors import TaskControlError
from sciplot_core.task_group_storage import save_group
from sciplot_core.task_semantic_contract import archive_group_parent, archive_task_target
from sciplot_core.task_storage import load_task, save_task


def batch_target(request: dict[str, Any]) -> Path | None:
    """Detect explicit repeated archive targets, never implicit output reuse."""
    children = [item["request"] for item in request["items"]]
    targets = [canonical_path(Path(target)) for child in children if (target := archive_task_target(child)) is not None]
    if len(set(targets)) == len(targets):
        return None
    if (len(targets) != len(children) or len(set(targets)) != 1 or "sample_style_preset" in request
            or any("presentation" in item for item in request["items"])
            or any("append_to" not in child or "intent" not in child
                   or child["intent"].get("rule_id", "ordinary_xy") not in ARCHIVE_GROUP_RULES for child in children)
            or len({child["expected_generation"] for child in children}) != 1):
        raise TaskControlError("group_shared_archive_incompatible",
                               "Batch supported original XY, DSC or FTIR appends to one file at the same reviewed generation.")
    # Public archive admission keeps the original locator, not a resolved alias.
    raw = Path(children[0]["append_to"]).expanduser().absolute()
    if any(Path(child["append_to"]).expanduser().absolute() != raw for child in children):
        raise TaskControlError("group_shared_archive_incompatible", "Select one exact archive path for all the figures.")
    return raw


def admit_batch(path: Path, request: dict[str, Any]) -> dict[str, str]:
    generation = request["items"][0]["request"]["expected_generation"]
    with project_file_read_session(path) as session:
        if session.opened_generation != generation:
            raise TaskControlError("project_file_generation_conflict", "Read the latest .sciplot before preparing this group.")
        return {"project_file": str(session.path), "project_id": session.project_id, "expected_generation": generation}


def publish_ready_batch(root: Path, state: dict[str, Any]) -> None:
    batch = state["archive_batch"]
    if "saved" in batch:
        return
    children = []
    for item in state["items"]:
        if item.get("blocker") and "frozen_request" not in batch:
            return
        child = Path(item["steps"][0]["task_dir"])
        if not child.exists():
            return
        record = load_task(child)
        if record["phase"] not in {"awaiting_archive_group", "finished"} or archive_group_parent(record) != str(root):
            return
        children.append((item, child, record["managed_request"]))
    requests = {item["id"]: request for item, _, request in children}
    identity = canonical_json_sha256(list(requests.items()), allow_nan=False)
    if batch.get("frozen_request", identity) != identity:
        raise TaskControlError("group_archive_request_changed", "The approved figure preparations no longer match the frozen archive batch.")
    if "frozen_request" not in batch:
        batch["frozen_request"] = identity
        save_group(root, state)

    # Look up the frozen command before accessing an original table, so a
    # completed batch can be recovered after the raw originals are offline.
    # Old frozen checkpoints retain their original byte identity on replay.
    names = ({item["id"]: " ".join("".join(c for c in item["label"] if c.isprintable() or c.isspace()).split())
              for item in state["request"]["items"]} if batch.get("store_catalog") else None)
    receipt = append_managed_group(Path(batch["project_file"]), project_id=batch["project_id"],
                                   expected_generation=batch["expected_generation"], group_key=str(root),
                                   requests=requests, capabilities=capability_profile(), catalog_names=names)
    for (item, child, expected), figure in zip(children, receipt["figures"], strict=True):
        with external_project_session(child):
            record = load_task(child)
            if record["managed_request"] != expected:
                raise TaskControlError("group_archive_request_changed", "The staged member changed after publication. Inspect the saved archive.")
            record.update(status="complete", phase="finished", result=archive_group_member(receipt, figure))
            save_task(child, record)
        item.update(status="complete", finished=True)
        item.pop("blocker", None)
    batch["saved"] = receipt
    batch.pop("blocker", None)
    save_group(root, state)
