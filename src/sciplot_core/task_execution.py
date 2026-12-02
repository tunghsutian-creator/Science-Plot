"""Advance deterministic tasks through existing native lifecycle services."""

from __future__ import annotations

import json
from pathlib import Path
from subprocess import TimeoutExpired
from typing import Any

from sciplot_core.foundation.json_io import atomic_write_json
from sciplot_core.plan_preview import PlanPreviewResolution
from sciplot_core.studio_core.document_edit import apply_document_edit
from sciplot_core.studio_core.project_creation import create_project, export_project
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.task_contract import TaskControlError
from sciplot_core.task_editing import current_edit_request, unchanged_style_review
from sciplot_core.task_planning import plan_task, save_profile
from sciplot_core.task_storage import save_task
from sciplot_core.task_output_choice import creation_output, require_available_output
from sciplot_core.task_recovery_policy import recovery_action


def _phase(root: Path, state: dict[str, Any], value: str) -> None:
    state.update({"status": "running", "phase": value})
    state.pop("blocker", None)
    save_task(root, state)


def _completed(root: Path, state: dict[str, Any], result: dict[str, Any]) -> None:
    ready = result["studio_run"]["ready_to_use"] is True
    state.update({
        "result": result, "project": result["project_dir"],
        "status": "complete" if ready else "blocked",
        "phase": "finished" if ready else "exporting",
    })
    if not ready:
        state["blocker"] = {
            "reason_code": "export_not_ready",
            "message": result["studio_run"]["failure_reason"],
            "recovery": "保留当前项目；修复具体导出问题后重试，不重新准备原始数据。",
        }
    save_task(root, state)


def can_resume_frequency_creation(state: dict[str, Any]) -> bool:
    if "frequency_creation_plan" not in state:
        return False
    from sciplot_core.output_contract import resolve_user_output_layout
    from sciplot_core.studio_core.managed_frequency_query import is_frequency_creation_owner

    layout = resolve_user_output_layout(state["request"]["source"], requested_delivery_root=creation_output(state))
    return is_frequency_creation_owner(layout, state["task_dir"])


def run_creation(root: Path, state: dict[str, Any]) -> None:
    from sciplot_core.task_prepared_creation import complete_prepared, is_prepared

    if can_resume_frequency_creation(state):
        _execute_creation(root, state, state["frequency_creation_plan"])
        return
    if is_prepared(state):
        complete_prepared(root, state)
        return
    from sciplot_core.task_semantic_contract import archive_task_target
    from sciplot_core.task_semantic_creation import save_archive_task

    target = archive_task_target(state["request"])
    if target and "source" in state["request"] and state["request"].get("rule_id") == "flexural_curve":
        from sciplot_core.task_flexural_archive import run_flexural_archive

        run_flexural_archive(root, state, Path(target))
        return
    if target and "source" in state["request"] and state["request"].get("rule_id") == "rheology_frequency_sweep":
        from sciplot_core.task_frequency_campaign import save_frequency_campaign

        _phase(root, state, "creating")
        save_frequency_campaign(root, state, Path(target))
        return
    if target and ("managed_request" in state or {"heatmap", "relaxation"} & state["request"].keys()):
        if "managed_request" not in state:
            if "relaxation" in state["request"]:
                from sciplot_core.task_relaxation import build_archive_request
            else:
                from sciplot_core.task_bound_heatmap import build_archive_request

            _phase(root, state, "planning")
            state["managed_request"] = build_archive_request(state)
            _phase(root, state, "creating")
        save_archive_task(root, state, target)
        return
    if not target and not require_available_output(state):
        save_task(root, state)
        return
    # A historical child already in native creation keeps that route, even
    # if a worker stopped before materializing its first output.
    admit_ordinary = (state.get("prefer_managed_raw") is True
                      and not state.get("defer_creation_export")
                      and "creation_admission" not in state)
    if admit_ordinary and state["phase"] == "creating":
        state["creation_admission"] = {"route": "native_compatibility", "reason_code": "historical_native_creation",
                                       "message": "Continue the original native creation checkpoint."}
        admit_ordinary = False
    _phase(root, state, "planning")
    request = state["request"]
    observed = None
    if "categorical" in request:
        from sciplot_core.task_categorical_creation import plan_categorical_task

        plan = plan_categorical_task(state)
    else:
        observed = plan_task(root, state)
        plan = dict(observed.payload) if observed is not None else None
        if observed is not None:
            save_profile(root, state)
    if plan is None:
        save_task(root, state)
        return
    if target:
        state["managed_request"] = plan
        _phase(root, state, "creating")
        save_archive_task(root, state, target)
        return
    if plan.get("rule_id") == "rheology_frequency_sweep":
        # Frequency retains its own Managed attachment and continuation owner.
        if not state.get("defer_creation_export") and not any(key in plan for key in ("data_mapping", "source_options")):
            state["frequency_creation_plan"] = plan
    elif admit_ordinary:
        from sciplot_core.task_semantic_creation import run_creation as run_managed
        from sciplot_core.task_semantic_raw_analysis import admit_raw_curve

        if admit_raw_curve(state, plan, observed.scientific_source if observed is not None else None):
            save_task(root, state)
            run_managed(root, state)
            return
        # Native ineligibility (not an execution error) is saved by the next
        # creating checkpoint before calling the native creator.
    _execute_creation(root, state, plan, observed=observed)


def resume_archive_creation(root: Path, state: dict[str, Any], response: dict[str, Any]) -> None:
    if state["status"] in {"complete", "cancelled"}:
        return
    if state["request"].get("rule_id") == "flexural_curve" and "confirm_plan" in response:
        from sciplot_core.task_flexural_archive import answer_flexural_review

        answer_flexural_review(root, state, response)
        return
    if response != {"retry": True} or response.get("retry") is not True:
        raise TaskControlError("invalid_task_response", "Retry the exact archive request or start a new one with corrected original bindings.")
    run_creation(root, state)


def _execute_creation(root: Path, state: dict[str, Any], plan: dict[str, Any], *,
                      observed: PlanPreviewResolution | None = None) -> None:
    from sciplot_core.task_prepared_creation import checkpoint_prepared, is_prepared

    _phase(root, state, "creating")

    def checkpoint(prepared: dict[str, Any]) -> None:
        if state.get("defer_creation_export") is True:
            checkpoint_prepared(root, state, prepared)
            return
        state["project"] = prepared["project_dir"]
        _phase(root, state, "exporting")

    out = creation_output(state)
    options: dict[str, Any] = {"expected_plan": plan, "output_dir": Path(out) if out is not None else None,
                               "on_prepared": checkpoint}
    if state.get("defer_creation_export") is True:
        options["publish"] = False
    options["_creation_owner"] = state["task_dir"]
    if observed is not None:
        options["_observed_plan"] = observed
    result = create_project(Path(state["request"]["source"]), **options)
    if state.get("defer_creation_export") is True:
        if result.get("kind") != "sciplot_project_prepared_result" or not is_prepared(state):
            raise TaskControlError("prepared_creation_missing", "Native preparation returned without its durable checkpoint.")
        return
    _completed(root, state, result)


def run_edit_preview(root: Path, state: dict[str, Any], *, new_revision: bool = False) -> None:
    """Retry one terminated preview worker locally, never a write or bad operation."""
    from sciplot_core.task_native_edit import initialize_native_task

    initialize_native_task(root, state, new_revision=new_revision)
    try:
        _run_edit_preview(root, state)
    except TimeoutExpired as exc:
        if (state.get("preview_timeout_retries", 0) >= 1 or state["phase"] != "previewing"
                or state.get("preview_accepted") is True or "applied_operation" in state):
            raise
        state["preview_timeout_retries"] = 1
        state["automatic_repairs"] = [*state.get("automatic_repairs", []), {
            "action": "retry_preview_after_timeout", "reason_code": "task_worker_timeout",
            "failed_preview_attempt": state.get("preview_attempt"),
            "timeout_seconds": exc.timeout, "retry_limit": 1, "message": str(exc),
        }]
        # Charge the lifetime budget before another worker starts. A process
        # interruption or subsequent resume cannot silently reset it.
        save_task(root, state)
        _run_edit_preview(root, state)


def _run_edit_preview(root: Path, state: dict[str, Any]) -> None:
    from sciplot_core.studio_core.annotation_operations import preview_document_operations
    from sciplot_core.task_native_edit import finish_native_task_preview, native_task_request_id

    _phase(root, state, "previewing")
    request = current_edit_request(state)
    # Retries use a fresh location; previous candidate evidence is preserved.
    index = int(state.get("preview_attempt", 0)) + 1
    state["preview_attempt"] = index
    save_task(root, state)
    identity = native_task_request_id(state)
    review = preview_document_operations(
        Path(request["project"]), request["operations"],
        output_dir=root / f"preview_{index:03}",
        _output_namespace=root,
        figure_id=request.get("figure_id"),
        expected_document_sha256=request["expected_document_sha256"],
        **({"request_id": identity} if identity is not None else {}),
    )
    review = finish_native_task_preview(state, review, identity)
    atomic_write_json(root / "review.json", review)
    state.update({
        "status": "needs_review", "phase": "review", "project": review["project"],
        "operation_id": review["operation_id"],
        "preview": {"image": review["preview"],
                    "review_path": str(root / "review.json"),
                    "changes": review.get("actual_changes"),
                    "scientific_audit": review["scientific_audit"]},
    })
    if unchanged_style_review(review):
        outcome = {
            "status": "unchanged", "document_changed": False,
            "document": review["document"], "document_sha256": review["document_sha256"],
            "figure_id": review["figure_id"], "review_path": str(root / "review.json"),
        }
        state["edit_outcome"] = outcome
        if request.get("export", True):
            run_export(root, state)
        else:
            state.update(status="complete", phase="finished", result={
                "kind": "sciplot_task_edit_result", "version": 1, **outcome,
                "project_dir": review["project"], "export_performed": False,
                "export_required": None, "ready_to_use": None, "readiness_evaluated": False,
            })
            save_task(root, state)
        return
    save_task(root, state)


def run_export(root: Path, state: dict[str, Any]) -> None:
    _phase(root, state, "exporting")
    result = export_project(Path(state.get("project") or state["request"]["project"]))
    _completed(root, state, result)


def run_apply_export(root: Path, state: dict[str, Any]) -> None:
    review = json.loads(canonical_path(root / "review.json").read_text())
    if review.get("operation_id") != state.get("operation_id"):
        raise TaskControlError("task_review_changed", "任务预览记录已变化，请重新查询。")
    _phase(root, state, "applying")
    result = apply_document_edit(Path(state["project"]), review)
    if result.get("status") not in {"applied", "already_applied"}:
        raise TaskControlError("edit_not_applied", "修改尚未完成，保留预览并查询操作状态。")
    state["applied_operation"] = result
    save_task(root, state)
    if state["request"].get("export", True) is False:
        state.update({
            "status": "complete", "phase": "finished",
            "result": {
                "kind": "sciplot_task_edit_result", "version": 1, "status": "saved",
                "project_dir": state["project"], "figure_id": review["figure_id"],
                "document": result["document"],
                "document_sha256": result["result_sha256"],
                "operation_id": result["operation_id"],
                "export_performed": False, "export_required": True,
                "ready_to_use": False, "readiness_evaluated": False,
            },
        })
        save_task(root, state)
        return
    run_export(root, state)


def record_failure(root: Path, state: dict[str, Any], exc: Exception) -> None:
    timed_out = isinstance(exc, TimeoutExpired)
    code = "task_worker_timeout" if timed_out else getattr(exc, "reason_code", "task_execution_failed")
    action = recovery_action(state, code)
    issues = getattr(exc, "issues", None)
    repair = getattr(exc, "repair", None)
    state.update({
        "status": "blocked",
        "blocker": {
            "reason_code": code,
            "message": "本地工作进程超时；任务进度和重试记录已保存。" if timed_out else str(exc),
            "recovery_action": action,
            **({"timeout_seconds": exc.timeout} if isinstance(exc, TimeoutExpired) else {}),
            **({"issues": issues} if issues else {}),
            **({"repair": repair} if isinstance(repair, dict) else {}),
            "recovery": (
                "可重试原操作；需改正操作时，用当前 preview_revision 作为 expected_preview_revision 提交 revise_operations。"
                if action == "revise_operations"
                else "读取当前图并重新预览；不要接受或重试失效的预览。"
                if action == "refresh_edit_context"
                else "保留此任务；解决所述问题后查询或重试。原始数据不会自动修改。"
            ),
        },
    })
    save_task(root, state)
