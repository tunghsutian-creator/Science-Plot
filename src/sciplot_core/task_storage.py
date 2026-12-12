"""Durable task receipts outside raw inputs, canonical projects and deliveries."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.foundation.json_io import atomic_write_json
from sciplot_core.output_contract import resolve_user_output_layout, requested_delivery_root
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.project_lifecycle.figure_observation import resolve_project_path
from sciplot_core.task_contract import TaskControlError, validate_task_request
from sciplot_core.plot_engine.managed_delivery_contract import normalize_request as normalize_managed_delivery
from sciplot_core.task_paper_contract import (
    ARCHIVE_PAPER, MANAGED_PAPER_SELECTION, normalize_archive_paper_request, normalize_paper_request,
)
from sciplot_core.task_next_step import task_next_step
from sciplot_core.task_semantic_contract import archive_task_target
from sciplot_core.task_timing import observe_phase


def task_path(path: Path) -> Path:
    root = canonical_path(path)
    return root.parent if root.name == "task.json" else root


def task_location(request: dict[str, Any], supplied: Path | None) -> Path:
    archive_target = archive_task_target(request)
    if archive_target is not None:
        from platformdirs import user_state_path

        raw_sources = request["sources"] if "sources" in request else [request["source"]]
        protected = [Path(archive_target), *(Path(value) for value in raw_sources)]
        # The same public request can find its frozen task even after a lost
        # response or after the input moves. A new generation is a new request.
        parent = user_state_path("SciPlot") / "tasks"
        prefix = "append-" if "append_to" in request else "create-file-"
        supplied = supplied or parent / (prefix + canonical_json_sha256(request))
    elif request["action"] == "create":
        raw_sources = request["sources"] if "sources" in request else [request["source"]]
        sources = [canonical_path(Path(value)) for value in raw_sources]
        layout = resolve_user_output_layout(
            sources[0], requested_delivery_root=request.get("out"),
        )
        protected = [*sources, layout.delivery_root, layout.workspace_root]
        parent = layout.workspace_root.parent / "tasks"
    else:
        project = resolve_project_path(Path(request["project"]))
        original = json.loads((project / "plot_request.json").read_text())
        delivery = requested_delivery_root({"request": original}, run_output=project)
        protected = [project, delivery]
        if request["action"] == "update_source":
            protected.append(canonical_path(Path(request["source"])))
        for key in ("input", "input_path", "data_dir"):
            source = original.get(key)
            if isinstance(source, str):
                path = Path(source).expanduser()
                protected.append((project / path).resolve() if not path.is_absolute() else path.resolve())
        for sample in (original.get("study_model") or {}).get("samples", []):
            for replicate in sample.get("replicates", []):
                raw = (replicate.get("source_file") or {}).get("raw_path")
                if isinstance(raw, str):
                    protected.append(Path(raw).expanduser().resolve())
        parent = project.parent / ".sciplot_tasks"
        from sciplot_core.foundation.research_destination import software_root
        if supplied is None and software_root(parent) is not None:
            from platformdirs import user_state_path
            parent = user_state_path("SciPlot") / "tasks" / canonical_json_sha256(str(project))
    root = canonical_path(supplied or parent / uuid.uuid4().hex)
    for path in protected:
        if root == path or root.is_relative_to(path) or path.is_relative_to(root):
            raise TaskControlError(
                "task_path_overlap", "任务记录目录不能与原始数据、项目或成图目录重叠。",
            )
    return root


def archive_paper_checkpoint(request: dict[str, Any]) -> Path:
    """Private stable location for an exact normalized archive paper receipt."""
    from platformdirs import user_state_path

    state = user_state_path("SciPlot")
    if not state.is_absolute():
        raise TaskControlError("paper_state_unavailable", "SciPlot has no absolute app state location for this paper receipt.")
    return canonical_path(state / "tasks" / ("paper-" + canonical_json_sha256(request)))


def save_task(root: Path, state: dict[str, Any]) -> None:
    observe_phase(root, state)
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    state["state_sha256"] = canonical_json_sha256(
        {key: value for key, value in state.items() if key != "state_sha256"},
        allow_nan=False,
    )
    atomic_write_json(canonical_path(root / "task.json"), state)


def load_task(root: Path) -> dict[str, Any]:
    payload = json.loads(canonical_path(root / "task.json").read_text())
    if not isinstance(payload, dict) or payload.get("kind") != "sciplot_task":
        raise TaskControlError("invalid_task", "这不是 SciPlot 任务记录。")
    if payload.get("task_dir") != str(root) or payload.get("version") != 1:
        raise TaskControlError("invalid_task", "任务位置或版本不匹配。")
    digest = canonical_json_sha256(
        {key: value for key, value in payload.items() if key != "state_sha256"},
        allow_nan=False,
    )
    if digest != payload.get("state_sha256"):
        raise TaskControlError("task_record_changed", "任务记录发生变化，请保留原记录。")
    validate_task_request(payload["request"])
    return payload


def task_summary(state: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "kind", "version", "task_dir", "status", "phase", "updated_at", "question",
        "blocker", "result", "preview", "operation_id", "profile", "profile_unavailable", "project", "edit_outcome",
        "mapping_error", "data_mapping", "revision_id", "previews", "source_update_outcome", "annotation_error", "local_timing",
        "creation_admission", "automatic_repairs", "automatic_corrections", "output_selection", "intent_revision", "delivery_result", "scientific_presentation", "analysis_metrics",
    )
    summary = {key: state[key] for key in keys if key in state}
    if "formats" in state["request"] and "result" in summary:
        # The canonical project's private exports are not this task's deliverables.
        summary["result"] = {key: summary["result"][key] for key in ("kind", "status", "plot", "plot_id", "revision",
                             "scientific_hash", "presentation_hash", "commit_status") if key in summary["result"]}
    handles = (state.get("result") or {}).get("plot_objects")
    if isinstance(handles, list):
        summary["plot_objects"] = handles
    if "intent" in state["request"] and "semantic_plan" in state:
        plan_reference = {} if archive_task_target(state["request"]) else {
            "evidence": {"path": str(Path(state["task_dir"]) / "task.json"), "json_pointer": "/semantic_plan"},
        }
        summary["source_plan"] = {**plan_reference, "sources": [{key: source[key] for key in ("source_id", "path", "sha256")}
                                              for source in state["semantic_plan"].get("sources", [])],
                                  "confirmation": state.get("plan_confirmation", {"mode": "explicit_source_bound_answers"})}
        if "selection" in state["semantic_plan"]:
            from sciplot_core.task_semantic_selection import selection_summary

            summary["source_plan"]["selection"] = selection_summary(
                state["semantic_plan"]["selection"], state.get("semantic_choices", {}))
    question = summary.get("question")
    if isinstance(question, dict) and question.get("mapping_candidates"):
        question = {**question, "mapping_candidates": [
            {key: value for key, value in candidate.items() if key != "mapping"}
            for candidate in question["mapping_candidates"]]}
        summary["question"] = question
    if isinstance(question, dict) and isinstance(question.get("evidence"), dict):
        evidence: dict[str, Any] = dict(question["evidence"])
        if evidence.get("kind") == "sciplot_table_columns":
            evidence.pop("table_snapshot", None)
        if evidence.get("kind") == "sciplot_table_choice":
            limit = 1 if question.get("mapping_candidates") else 8
            evidence["tables"] = [{**table, "rows": table.get("rows", [])[:limit],
                                   "preview_truncated": table.get("preview_truncated", False) or len(table.get("rows", [])) > limit}
                                  for table in evidence["tables"]]
        summary["question"] = {**question, "evidence": evidence,
                               "full_evidence_path": str(Path(state["task_dir"]) / "task.json")}
        if question.get("mapping_candidates"):
            summary["question"].pop("diagnostics", None)  # Candidate bounds/counts already summarize finite ranges.
    next_step = task_next_step(state)
    if state["status"] in {"complete", "cancelled"} or next_step["action"] == "refresh_edit_context":
        summary.pop("preview", None)
        summary.pop("previews", None)
    if next_step["action"] == "refresh_edit_context":
        summary.pop("operation_id", None)
    saved = (state.get("result") or {}).get("kind") == "sciplot_task_edit_result"
    if saved:
        summary.pop("edit_outcome", None)
    unchanged = saved and state["result"].get("status") == "unchanged"
    result = state.get("result") or {}
    prepared = result.get("kind") == "sciplot_project_prepared_result"
    saved_group = result.get("kind") == "sciplot_project_file_managed_group"
    if state["request"]["action"] == "edit":
        summary["preview_revision"] = len(state.get("edit_revisions") or []) + 1
    return {
        **summary,
        "next_step": next_step,
        "model_calls_by_sciplot": 0,
        "external_model_tokens": None,
        "ready_to_use": False if prepared or saved_group or {"intent", "heatmap", "relaxation"} & state["request"].keys() else None,
        "readiness_evaluated": False,
        "completion_scope": (
            "prepared_project" if prepared else
            f"Saved {len(result['figures'])} figures in the project file without exporting." if saved_group else
            "Saved one figure in the project file without exporting." if archive_task_target(state["request"]) and state["status"] == "complete" else
            "Requested styles already matched; no document write or export. See current_project for fresh evidence."
            if unchanged else
            "Saved edit only; export was deferred. See current_project for fresh evidence."
            if saved else "Task receipt; current_project, when returned, contains fresh project evidence."
        ),
    }


def paper_checkpoint_path(path: Path) -> Path:
    value = canonical_path(path)
    return value.parent if value.name == "paper.json" else value


def load_paper_checkpoint(root: Path, *, issued: bool = False) -> dict[str, Any]:
    path = root / "paper.json"
    data: bytes | str
    if issued:
        from sciplot_core.panel_assembly.archive_review_storage import read_review_file

        data = read_review_file(path,contents=True)
    else:
        data = path.read_text(encoding="utf-8")
    state = json.loads(data)
    if (not isinstance(state, dict) or state.get("kind") not in {"sciplot_task_paper", MANAGED_PAPER_SELECTION, ARCHIVE_PAPER}
            or state.get("version") != 1 or state.get("paper_dir") != str(root)
            or state.get("state_sha256") != canonical_json_sha256({k: v for k, v in state.items() if k != "state_sha256"}, allow_nan=False)):
        raise TaskControlError("paper_record_changed", "Paper task location, version or checkpoint changed.")
    if state["kind"] == MANAGED_PAPER_SELECTION:
        normalize_managed_delivery(state["request"])
        return dict(state)
    request = state["request"]
    if state["kind"] == ARCHIVE_PAPER:
        normalize_archive_paper_request(request)
        return dict(state)
    normalize_paper_request(request, stored_group=any("group_item_id" in item for item in request["items"]))
    for item in state["items"]:
        if item.get("attempt"):
            attempt = canonical_path(Path(item["attempt"]))
            if not attempt.is_relative_to(root / "attempts"):
                raise TaskControlError("paper_record_changed", "The selected staging path escaped its task.")
    return dict(state)


def save_paper_checkpoint(root: Path, state: dict[str, Any]) -> None:
    state["state_sha256"] = canonical_json_sha256({k: v for k, v in state.items() if k != "state_sha256"}, allow_nan=False)
    atomic_write_json(root / "paper.json", state)
