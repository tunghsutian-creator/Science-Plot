"""Run independent experiment tasks and pause only the items needing judgment."""

from __future__ import annotations

from pathlib import Path
from subprocess import TimeoutExpired
from typing import Any

from sciplot_core.studio_core.project_query import inspect_project
from sciplot_core.studio_core.project_session import external_project_session
from sciplot_core.task_contract import TaskControlError
from sciplot_core.task_archive_group import admit_batch, batch_target, publish_ready_batch
from sciplot_core.task_semantic_owner import managed_task_call
from sciplot_core.task_control import resume_task, start_native_compatibility_creation, start_task
from sciplot_core.task_group_contract import group_responses_schema, normalize_group_request, validate_shape
from sciplot_core.task_group_storage import active_step, original_source_current, group_path, load_group, save_group, step_state, validate_group_location
from sciplot_core.task_group_review import group_overview
from sciplot_core.task_output_choice import require_explicit_creation_destination, require_explicit_resume_destination


def group_review_schema() -> dict[str, Any]:
    from sciplot_core.plot_document.schema import closed
    from sciplot_core.task_group_contract import group_layout_revision_schema

    review_id = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    approve = closed({"action": {"const": "approve"}, "review_id": review_id,
                      "recipient": {"type": "string", "pattern": r"^/.*\.sciplot$"}},
                     ["action", "review_id"])
    cancel = closed({"action": {"const": "cancel"}, "review_id": review_id}, ["action", "review_id"])
    return {"oneOf": [approve, cancel, group_layout_revision_schema()]}


def _decide_archive_review(root: Path, decision: dict[str, Any]) -> dict[str, Any]:
    from sciplot_core.project_lifecycle import project_file_group_review

    stage = root / "archive-review"
    if decision["action"] == "cancel":
        return project_file_group_review.cancel(stage, decision["review_id"])
    path = Path(decision["recipient"]) if "recipient" in decision else None
    return project_file_group_review.approve(stage, decision["review_id"], recipient=path)


def _step(root: Path, identifier: str, name: str, request: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "task_dir": str(root / "tasks" / identifier / name), "request": request}


def _require_original_source_current(item: dict[str, Any]) -> None:
    first = step_state(item["steps"][0])
    if original_source_current(first) is False:
        raise TaskControlError(
            "source_changed", "The original group source changed. Preserve the saved project and preview; resolve the scientific source revision before continuing this same group.")


def _presentation_steps(root: Path, state: dict[str, Any], item: dict[str, Any]) -> list[dict[str, Any]]:
    original = next(entry for entry in state["request"]["items"] if entry["id"] == item["id"])
    presentation = original.get("presentation")
    preset = state["request"].get("sample_style_preset")
    if not presentation and not preset:
        return []
    first = step_state(item["steps"][0])
    assert first is not None
    from sciplot_core.task_semantic_creation import is_semantic

    if is_semantic(first):
        if preset and not presentation and item.get("admit_managed_preset"):
            from sciplot_core.task_group_managed_preset import plan_preset

            return [plan_preset(first, root / "tasks" / item["id"] / "style_001", preset)]
        raise TaskControlError("group_presentation_scope",
                               "Native group styles cannot edit a Managed plot. Use plot describe to find its edit contract, then plot patch.")
    if presentation:
        from sciplot_core.task_prepared_creation import require_prepared_current

        require_prepared_current(first)
    current = inspect_project(Path(first["project"]))
    figures = current["figures"]
    if not figures:
        raise TaskControlError("group_figures_missing", "项目没有可审阅展示修改的图。")
    selected = None
    if presentation:
        selected = presentation.get("figure_id")
        if selected is None:
            if len(figures) != 1:
                raise TaskControlError("group_figure_required", "presentation needs an explicit figure_id for a multi-figure project.")
            selected = figures[0]["figure_id"]
        if selected not in {figure["figure_id"] for figure in figures}:
            raise TaskControlError("group_figure_not_found", "The declared presentation figure_id is absent from the prepared project.")
    additions = []
    for index, figure in enumerate(figures, 1):
        operations = ([{"op": "apply_sample_style_preset", **preset}] if preset else [])
        if presentation and figure["figure_id"] == selected:
            operations.extend(presentation["operations"])
        if operations:
            additions.append(_step(root, item["id"], f"style_{index:03}", {
                "version": 1, "action": "edit", "project": current["project"],
                "figure_id": figure["figure_id"], "expected_document_sha256": figure["document_sha256"],
                "export": False, "operations": operations,
            }))
    return additions


def _advance(root: Path, state: dict[str, Any], item: dict[str, Any]) -> None:
    _require_original_source_current(item)
    item.pop("blocker", None)
    while True:
        for step in item["steps"]:
            child = step_state(step)
            if child is None:
                if step.get("defer_creation_export") is True:
                    start_task(step["request"], task_dir=Path(step["task_dir"]), defer_creation_export=True,
                               _owned_namespace=root)
                elif "managed_preset" in step:
                    from sciplot_core.task_group_managed_preset import start_preset

                    start_preset(step)
                    save_group(root, state)
                elif (step["name"] == "initial" and state["request"].get("sample_style_preset")
                      and not item.get("admit_managed_preset")):
                    # Existing checkpoint keeps the original native route.
                    start_native_compatibility_creation(step["request"], task_dir=Path(step["task_dir"]),
                                                        owned_namespace=root, reason="native_group_sample_style_preset")
                elif "archive_batch" in state:
                    start_task(step["request"], task_dir=Path(step["task_dir"]), _owned_namespace=root,
                               entry_intent={"kind": "sciplot_archive_group_preparation", "group": str(root)})
                else:
                    start_task(step["request"], task_dir=Path(step["task_dir"]), _owned_namespace=root)
                child = step_state(step)
            elif "managed_preset" in step and "managed_decision" in step and child["status"] == "needs_review":
                from sciplot_core.task_group_managed_preset import continue_preset

                continue_preset(step, step["managed_decision"])
                save_group(root, state)
                child = step_state(step)
            elif child["status"] == "running" and child["phase"] != "awaiting_archive_group":
                # The existing owner retains bounded uncertain-outcome recovery.
                resume_task(Path(step["task_dir"]), {"retry": True})
                child = step_state(step)
            if child is None:
                raise TaskControlError("group_task_missing", "本地任务未返回可继续的记录。")
            if child["status"] != "complete":
                item["status"] = child["status"]
                return
        if not item.get("styles_planned"):
            additions = _presentation_steps(root, state, item)
            item["styles_planned"] = True
            if additions:
                item["steps"].extend(additions)
                save_group(root, state)  # Freeze requests before starting any child.
                continue
        if not item.get("export_planned"):
            item["export_planned"] = True
            styles = [step_state(step) for step in item["steps"] if step["name"].startswith("style_")]
            if (item["steps"][0].get("defer_creation_export") is True
                    or any(child and child.get("result", {}).get("status") == "saved" for child in styles)):
                first = step_state(item["steps"][0])
                assert first is not None
                item["steps"].append(_step(root, item["id"], "export", {
                    "version": 1, "action": "export", "project": first["project"]}))
                save_group(root, state)
                continue
        item.update(status="complete", finished=True)
        return


def _run(root: Path, state: dict[str, Any], retry_items: set[str] | None = None) -> None:
    active_batch = state.get("archive_batch")
    if active_batch is not None and "frozen_request" in active_batch:
        _publish_batch(root, state)
        return
    for item in state["items"]:
        if item.get("blocker") and item["id"] not in (retry_items or set()):
            continue
        try:
            _advance(root, state, item)
        except (ValueError, OSError, RuntimeError, TimeoutExpired) as exc:
            item.update(status="blocked", blocker={
                "reason_code": getattr(exc, "reason_code", "group_item_failed"), "message": str(exc),
            })
        save_group(root, state)
    if active_batch is not None:
        _publish_batch(root, state)


def _publish_batch(root: Path, state: dict[str, Any]) -> None:
    batch = state["archive_batch"]
    try:
        publish_ready_batch(root, state)
    except (ValueError, OSError, RuntimeError, TimeoutExpired) as exc:
        repair = getattr(exc, "repair", None)
        batch["blocker"] = {"reason_code": getattr(exc, "reason_code", "group_archive_save_failed"),
                            "message": str(exc), **({"repair": repair} if repair else {})}
        save_group(root, state)


@managed_task_call
def start_group(request: dict[str, Any], *, group_dir: Path, base_dir: Path | None = None,
                _explicit_create_scope: bool = False) -> dict[str, Any]:
    root = group_path(group_dir)
    # Check the authored values: joining a base path can turn a blank
    # destination into an apparently nonempty absolute path.
    if _explicit_create_scope and "archive_review" not in request and not root.exists():
        for item in request["items"]:
            require_explicit_creation_destination(item["request"])
    request = normalize_group_request(request, base_dir=base_dir)
    reviewed = "archive_review" in request
    archive = None if reviewed else batch_target(request)
    if not reviewed:
        validate_group_location(root, request, archive_batch=archive is not None)
    if not root.exists():
        from sciplot_core.foundation.research_destination import require_data_destination
        require_data_destination(root)
    root.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with external_project_session(root):
        if reviewed:
            from sciplot_core.task_archive_group import start_reviewed_intake

            return start_reviewed_intake(root, request)
        if root.exists():
            state = load_group(root)
            if state["request"] != request:
                raise TaskControlError("group_already_exists", "实验组目录已用于另一份清单。")
        else:
            admission = None if archive is None else admit_batch(archive, request)
            root.mkdir(mode=0o700)
            state = {"kind": "sciplot_task_group", "version": 1, "group_dir": str(root), "request": request,
                     "items": [{"id": item["id"], "label": item["label"], "status": "pending",
                                **({"admit_managed_preset": True} if request.get("sample_style_preset")
                                   and not item.get("presentation") else {}),
                                "steps": [{**_step(root, item["id"], "initial", item["request"]),
                                           **({"defer_creation_export": True} if item.get("presentation") else {})}]}
                               for item in request["items"]]}
            if admission is not None:
                state["archive_batch"] = {**admission, "store_catalog": True}
            save_group(root, state)
            _run(root, state)
        return group_overview(root, state)


@managed_task_call
def inspect_group(group: Path, *, recipient: Path | None = None) -> dict[str, Any]:
    root = group_path(group)
    with external_project_session(root):
        state = load_group(root)
        if "archive_review" in state["request"]:
            from sciplot_core.task_archive_group import reviewed_intake_overview

            return reviewed_intake_overview(root, state, recipient=recipient)
        if recipient is not None:
            raise TaskControlError("invalid_group_response", "Only a reviewed archive's saved receipt can be found in a relocated recipient.")
        return group_overview(root, state)


@managed_task_call
def resume_group(group: Path, responses: list[dict[str, Any]] | None = None, *,
                 review: dict[str, Any] | None = None, _explicit_create_scope: bool = False) -> dict[str, Any]:
    if review is not None:
        if responses is not None:
            raise TaskControlError("invalid_group_response", "Answer data questions or decide the native review, not both.")
        validate_shape(review, group_review_schema())
    responses = [] if responses is None else responses
    validate_shape(responses, group_responses_schema())
    root = group_path(group)
    with external_project_session(root):
        state = load_group(root)
        if "archive_review" in state["request"]:
            from sciplot_core.task_archive_group import resume_reviewed_intake, revise_reviewed_intake_layout

            if review is None:
                return resume_reviewed_intake(root, state, responses)
            if review["action"] == "revise_layout":
                return revise_reviewed_intake_layout(root, state, review)
            return _decide_archive_review(root, review)
        if review is not None:
            raise TaskControlError("invalid_group_response", "This experiment group has no combined archive review.")
        if "frozen_request" in state.get("archive_batch", {}) and responses:
            raise TaskControlError("group_archive_request_frozen", "Resume the frozen archive save without supplying another response.")
        entries = {item["id"]: item for item in state["items"]}
        seen = set()
        for response in responses:
            identifier = response["item_id"]
            if identifier not in entries or identifier in seen:
                raise TaskControlError("invalid_group_response", "答复必须指向不同的现有实验项。")
            seen.add(identifier)
            # Check every answered create origin before the first child can
            # apply. Its processed series are not the original raw source.
            _require_original_source_current(entries[identifier])
            step, child = active_step(entries[identifier])
            if response["task_dir"] != step["task_dir"]:
                raise TaskControlError("stale_group_response", "答复对应的子任务已变化，请查询当前实验组。")
            answer = response["response"]
            if "accept_preview" in answer and not answer.get("expected_operation_id"):
                raise TaskControlError("invalid_group_response", "批量预览答复需包含每张当前预览的 expected_operation_id。")
            if child is None and answer != {"retry": True}:
                raise TaskControlError("invalid_group_response", "尚未建立的子任务仅支持 retry=true。")
            if "managed_preset" in step:
                from sciplot_core.task_group_managed_preset import require_preset_answer

                require_preset_answer(step, answer)
        if _explicit_create_scope:
            if not responses and all(item.get("finished") for item in entries.values()):
                return group_overview(root, state)
            answers = {entry["item_id"]: entry for entry in responses}
            for identifier, item in entries.items():
                if item.get("finished") and identifier not in answers:
                    continue
                initial = item["steps"][0]
                child = step_state(initial)
                if child is None:
                    require_explicit_creation_destination(initial["request"])
                    continue
                answer = answers.get(identifier)
                current_answer = answer["response"] if answer and answer["task_dir"] == initial["task_dir"] else {}
                require_explicit_resume_destination(child, current_answer)
        for response in responses:
            item = entries[response["item_id"]]
            step, child = active_step(item)
            if "managed_preset" in step:
                from sciplot_core.task_group_managed_preset import continue_preset

                response_value = response["response"]
                if "accept_preview" in response_value and "managed_decision" not in step:
                    step["managed_decision"] = response_value
                    save_group(root, state)
                continue_preset(step, response_value)
            elif child is not None:
                resume_task(Path(step["task_dir"]), response["response"])
            item.pop("blocker", None)
            save_group(root, state)
        _run(root, state, seen)
        return group_overview(root, state)
