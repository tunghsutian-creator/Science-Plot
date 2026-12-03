"""Adapt semantic creation to the existing task journal and Managed plot lifecycle."""
from copy import deepcopy
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from typing import Any

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.task_errors import TaskControlError
from sciplot_core.task_archive_source_review import (prepare_archive_stack, review_kind, review_evidence,
                                                        review_confirmation, review_save_options, cancel_source_review)
from sciplot_core.task_scientific_presentation import is_ftir_stack_archive_request
from sciplot_core.task_semantic_contract import archive_group_parent, archive_task_target, requires_archive_source_review
from sciplot_core.task_storage import save_task, task_summary


def is_semantic(state: dict[str, Any]) -> bool:
    return state["request"].get("action") == "create" and "intent" in state["request"]


def _source_access_denied(path: Path) -> TaskControlError:
    error = TaskControlError("path_access_denied", "Restore read access to the original data, or select a readable copy, then start again.")
    error.repair = {"action": "check_source_access", "source": str(path)}
    return error


def canonical_semantic_source(path: Path) -> Path:
    try:
        return canonical_path(path)
    except PermissionError as cause:
        raise _source_access_denied(path) from cause


def _source_digest(path: Path) -> str:
    try:
        mode = path.stat().st_mode
        if S_ISREG(mode):
            return file_sha256(path)
        if S_ISDIR(mode):
            files = [str(item) for item in sorted(path.iterdir())
                     if item.is_file() and item.suffix.lower() in {".csv", ".tsv", ".xlsx", ".xls"}][:32]
            error = TaskControlError("source_is_directory", "Select exact original data files; directories are not a semantic table attachment.")
            error.repair = {"action": "select_source_files", "source": str(path), "files": files}
            raise error
    except (FileNotFoundError, NotADirectoryError):
        pass
    except PermissionError as cause:
        raise _source_access_denied(path) from cause
    error = TaskControlError("source_not_found", "The original input does not exist or is not a regular file. Select an existing original data file and start again.")
    error.repair = {"action": "select_source_files", "source": str(path), "files": []}
    raise error


def normalize_sources(request: dict[str, Any]) -> dict[str, str]:
    paths = [canonical_semantic_source(Path(value)) for value in request["sources"]]
    if len(paths) != len(set(paths)):
        raise TaskControlError("duplicate_semantic_source", "List each exact original attachment once; aliases cannot duplicate a source.")
    digests = {str(path): _source_digest(path) for path in paths}
    if "out" in request:
        output = canonical_path(Path(request["out"]))
        if any(output == path or output in path.parents or path in output.parents for path in paths):
            raise TaskControlError("output_path_overlap", "The delivery directory cannot contain, replace or be contained by any original attachment.")
    request["sources"] = [str(path) for path in paths]
    return digests


def assert_sources_current(state: dict[str, Any]) -> None:
    for name, digest in state["source_hashes"].items():
        path = canonical_path(Path(name))
        if not path.is_file() or file_sha256(path) != digest:
            raise TaskControlError("source_changed", "An original attachment changed. Preserve the task and restore its exact source or start an explicit source revision; no rendering was run.")


def prepare_plan(paths: list[Path], intent: dict[str, Any]) -> dict[str, Any]:
    from sciplot_core.task_semantic_plan import prepare_plan as prepare

    return prepare(paths, intent)


def build_managed_request(state: dict[str, Any], *, read_path: Path | None = None) -> dict[str, Any]:
    from sciplot_core.task_semantic_figure import build_request
    from sciplot_core.task_semantic_plan import selected_table_plan

    intent = state["request"]["intent"]
    choices = state.get("semantic_choices", {})
    plan = state["semantic_plan"]
    if plan.get("intent") != intent:
        error = TaskControlError("semantic_plan_intent_changed", "The complete intent differs from its source-bound plan. Use revise_intent in this same task to resolve a new scientific draft.")
        error.repair = {"action": "revise_intent"}
        raise error
    if "resolved_bindings" not in plan or plan.get("resolved_choices") != choices:
        plan = selected_table_plan(plan, intent, choices)
        state["semantic_plan"] = plan
    if plan["decisions"]:
        raise TaskControlError("semantic_plan_choice_required", "Confirm this same task's current original-source plan before compilation; no scientific choice was inferred.")
    return build_request(state, read_path=read_path)


def execute_managed(state: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
    from sciplot_core.task_semantic_owner import create_managed

    return create_managed(request)


def _set_plan_question(state: dict[str, Any]) -> None:
    question = {"field": "semantic_plan", "intent_revision": state["intent_revision"],
                "plan": state["semantic_plan"], "message": "Resolve the listed scientific choices in this same task; no native work has started."}
    if kind := review_kind(state["request"]):
        question["evidence"], question["message"] = review_evidence(state, kind)
    question["question_id"] = canonical_json_sha256(question)
    state.update(status="needs_input", phase="scientific_choice", question=question, semantic_plan_confirmed=False)


def plan_source_state(state: dict[str, Any]) -> None:
    """Plan this item's physical sources without writing a task or archive."""
    paths = [Path(value) for value in state["request"]["sources"]]
    intent = state["request"]["intent"]
    if is_ftir_stack_archive_request(state["request"]):
        plan = prepare_archive_stack(paths[0], state["request"])
    elif state["request"].get("choose_columns"):
        from sciplot_core.task_ftir_block_choice import advertise_ftir_blocks
        from sciplot_core.task_semantic_plan import prepare_plan as prepare_block_plan

        plan = prepare_block_plan(paths, intent, ftir_block_choice=True)
        advertise_ftir_blocks(plan, state["source_hashes"])
    else:
        plan = prepare_plan(paths, intent)
    state["semantic_plan"] = plan
    state.pop("blocker", None)
    if plan.get("decisions") or requires_archive_source_review(state["request"]):
        _set_plan_question(state)
        return
    state.update(semantic_plan_confirmed=True, semantic_choices={},
                 plan_confirmation={"mode": "explicit_intent_and_unambiguous_source_evidence"})
    state.pop("question", None)


def run_creation(root: Path, state: dict[str, Any]) -> None:
    archive_target = archive_task_target(state["request"])
    if archive_target and state["status"] == "complete":
        return
    if not archive_target or "managed_request" not in state:
        assert_sources_current(state)
    from sciplot_core.task_scientific_presentation import presentation_blocker, scientific_presentation

    effective = scientific_presentation(state["request"])
    state["scientific_presentation"] = {**effective, "source_hashes": dict(state["source_hashes"])}
    blocker = presentation_blocker(state["request"], effective)
    if blocker is not None:
        state.setdefault("intent_revision", 1)
        state.update(status="blocked", phase="planning", blocker=blocker)
        save_task(root, state)
        return
    # A crash can fall between the saved Managed result and the first
    # delivery checkpoint. Continue publication without calling creation again.
    if "delivery_request" in state or (state.get("project") and (state.get("result") or {}).get("status") == "complete"):
        from sciplot_core.task_semantic_delivery import finish_delivery

        finish_delivery(root, state)
        return
    state.setdefault("intent_revision", 1)
    if "semantic_plan" in state and "resolution_version" not in state["semantic_plan"] and "managed_request" not in state:
        if state.get("creation_attempts") or state.get("project") or state.get("phase") in {"creating", "exporting", "finished"}:
            raise TaskControlError("creation_outcome_uncertain", "The prior creation attempt lacks a frozen request. Preserve its evidence and inspect that outcome; its science cannot be resolved into a replacement request.")
        state.setdefault("semantic_plan_history", []).append({"intent_revision": state["intent_revision"],
            "plan": deepcopy(state["semantic_plan"]), "choices": deepcopy(state.get("semantic_choices", {})),
            "question": deepcopy(state.get("question")), "confirmation": deepcopy(state.get("plan_confirmation"))})
        for key in ("semantic_plan", "semantic_plan_confirmed", "semantic_choices", "question", "plan_confirmation"):
            state.pop(key, None)
    if "semantic_plan" not in state:
        state.update(status="running", phase="planning")
        save_task(root, state)
        from sciplot_core.task_output_choice import require_available_output

        if not archive_target and not require_available_output(state):
            save_task(root, state)
            return
        plan_source_state(state)
        save_task(root, state)
    if not state.get("semantic_plan_confirmed"):
        return
    if "managed_request" not in state:
        state["managed_request"] = build_managed_request(state)
        state.setdefault("creation_attempts", []).append({"intent_revision": state["intent_revision"],
            "idempotency_key": state["managed_request"]["idempotency_key"], "request": deepcopy(state["managed_request"])})
    group_preparation = archive_target is not None and archive_group_parent(state) is not None
    state.update(status="running", phase="awaiting_archive_group" if group_preparation else "creating")
    state.pop("blocker", None)
    save_task(root, state)
    if archive_target:
        if not group_preparation:
            save_archive_task(root, state, archive_target)
        return
    _finish_managed_creation(root, state)


def save_archive_task(root: Path, state: dict[str, Any], archive_target: str) -> None:
    from sciplot_core.plot_backends.figure_plan import capability_profile
    from sciplot_core.project_lifecycle.project_file_append import project_file_append_xy, project_file_create_xy

    options = review_save_options(state)
    if "append_to" in state["request"]:
        result = project_file_append_xy(Path(archive_target), state["managed_request"],
                                        expected_generation=state["request"]["expected_generation"],
                                        expected_project_id=state["request"].get("expected_project_id"),
                                        capabilities=capability_profile(), **options)
    else:
        result = project_file_create_xy(Path(archive_target), state["managed_request"],
                                        capabilities=capability_profile(), **options)
    state.update(status="complete", phase="finished", result=result)
    save_task(root, state)


def _finish_managed_creation(root: Path, state: dict[str, Any]) -> None:
    result = execute_managed(state, state["managed_request"])
    state["result"] = result
    if isinstance(result.get("plot"), str):
        state["project"] = result["plot"]
    complete = (result.get("status") == "complete" and result.get("ready_to_use") is True
                and isinstance(result.get("plot"), str) and bool(result.get("exports")))
    state.update(status="running" if complete else "blocked", phase="delivering" if complete else "exporting")
    if not complete:
        state["blocker"] = {"reason_code": (result.get("error") or {}).get("reason_code", "managed_export_not_ready"),
                            "message": (result.get("error") or {}).get("message", "The saved Managed revision is not a verified delivery."),
                            "recovery_action": (result.get("next_step") or {}).get("action", "inspect_diagnostic"),
                            "owner_next_step": deepcopy(result.get("next_step", {})),
                            **({"diagnostic": result["error"]} if result.get("error") else {})}
    save_task(root, state)
    if complete:
        from sciplot_core.task_semantic_delivery import finish_delivery

        finish_delivery(root, state)


def _validate_choices(plan: dict[str, Any], choices: dict[str, Any]) -> None:
    fields = {decision["field"] for decision in plan.get("decisions", [])}
    if set(choices) - fields:
        error = TaskControlError("invalid_task_response", "Only answer the decisions advertised by this exact plan; existing explicit intent cannot be silently overridden.")
        error.issues = [{"path": "/choices", "constraint": "advertised_fields_only", "unsupported": sorted(set(choices) - fields)}]
        raise error
    for decision in plan.get("decisions", []):
        field = decision["field"]
        actual = choices.get(field)
        allowed = decision["options"]
        if field == "blocks":
            valid = isinstance(actual, list) and bool(actual) and all(block in allowed for block in actual)
        else:
            valid = (isinstance(actual, dict) and set(actual) == set(allowed)
                     and all(actual[name] in options for name, options in allowed.items())) if isinstance(allowed, dict) else actual in allowed
        if not valid:
            error = TaskControlError("invalid_task_response", "Answer every listed scientific decision with one advertised option; no choice is inferred.")
            error.issues = [{"path": "/choices/" + field, "constraint": "advertised_option", "expected": allowed, "actual": actual}]
            raise error


def resume(root: Path, state: dict[str, Any], response: dict[str, Any]) -> None:
    from jsonschema import Draft202012Validator
    from sciplot_core.task_semantic_contract import semantic_response_schemas, validate_intent

    kind = review_kind(state["request"])
    if kind and state["status"] == "cancelled":
        return
    if kind and response.get("confirm_plan") is False:
        cancel_source_review(state, response, kind)
        save_task(root, state)
        return
    if response == {"retry": True}:
        if ("semantic_plan" in state and not state.get("semantic_plan_confirmed")
                and "managed_request" not in state):
            assert_sources_current(state)
            raise TaskControlError("invalid_task_response", "The current source plan requires confirmation and scientific choices; retry does not confirm it.")
        run_creation(root, state)
        return
    assert_sources_current(state)
    if "out" in response:
        if archive_task_target(state["request"]):
            raise TaskControlError("invalid_task_response", "This save is bound to its project file and has no output-directory choice.")
        from sciplot_core.task_output_choice import accept_output_response

        accept_output_response(state, response)
        run_creation(root, state)
        return
    if "revise_intent" in response:
        if state["request"].get("choose_columns"):
            raise TaskControlError("invalid_task_response", "Answer the exact current FTIR block question; revising intent cannot replace it.")
        if not Draft202012Validator(semantic_response_schemas()[1]).is_valid(response):
            raise TaskControlError("invalid_task_response", "Revise the complete semantic intent with its current intent_revision.")
        if response["expected_intent_revision"] != state.get("intent_revision", 1):
            raise TaskControlError("stale_task_question", "Use the current intent_revision to replace this draft.")
        if state.get("project") or state.get("result", {}).get("commit_status") == "committed":
            raise TaskControlError("task_not_revisable", "This task already committed a plot. Continue its saved plot through an explicit scientific edit; a draft correction cannot replace committed science.")
        if "managed_request" not in state and (state.get("creation_attempts") or state.get("phase") in {"creating", "exporting", "finished"}):
            raise TaskControlError("task_not_revisable", "The prior native outcome lacks its frozen request. Recover that original outcome before replacing scientific intent.")
        wire = state.get("managed_request")
        if wire and archive_task_target(state["request"]):
            raise TaskControlError("task_not_revisable", "The file-save request is frozen. Retry it unchanged to recover any saved figure, or start a new task.")
        if wire:
            from sciplot_core.project_lifecycle.managed_creation_targets import has_committed_managed_creation

            try:
                committed = has_committed_managed_creation(wire)
            except (OSError, ValueError) as exc:
                raise TaskControlError("task_not_revisable", "The prior creation outcome could not be verified. Retry this same task with its frozen request before changing intent.") from exc
            if committed:
                raise TaskControlError("task_not_revisable", "The prior attempt committed before its reply. Retry this same task to recover its saved plot; do not replace the request.")
        intent = validate_intent(response["revise_intent"])
        revised = {**state["request"], "intent": intent}
        if kind or requires_archive_source_review(revised):
            from sciplot_core.task_contract import validate_task_request

            validate_task_request(revised)
        state.setdefault("intent_history", []).append({"intent_revision": state.get("intent_revision", 1),
            "intent": deepcopy(state["request"]["intent"]), "question": deepcopy(state.get("question")),
            "blocker": deepcopy(state.get("blocker"))})
        state["request"]["intent"] = intent
        state["intent_revision"] = int(state.get("intent_revision", 1)) + 1
        for key in ("semantic_plan", "semantic_plan_confirmed", "semantic_choices", "managed_request", "question", "blocker", "result", "plan_confirmation", "analysis_metrics"):
            state.pop(key, None)
        run_creation(root, state)
        return
    accept_plan_response(state, response)
    save_task(root, state)
    run_creation(root, state)


def accept_plan_response(state: dict[str, Any], response: dict[str, Any]) -> None:
    """Admit the same authored source choices without executing or saving."""
    from jsonschema import Draft202012Validator
    from sciplot_core.task_semantic_contract import semantic_response_schemas

    kind = review_kind(state["request"])
    if not Draft202012Validator(semantic_response_schemas()[0]).is_valid(response):
        raise TaskControlError("invalid_task_response", "Confirm the current semantic plan, or revise the complete intent in this task.")
    if response["expected_question_id"] != (state.get("question") or {}).get("question_id"):
        raise TaskControlError("stale_task_question", "This response belongs to a different source-bound plan.")
    choices = response.get("choices", {})
    _validate_choices(state["semantic_plan"], choices)
    accumulated = {**state.get("semantic_choices", {}), **deepcopy(choices)}
    if choices:
        from sciplot_core.task_semantic_plan import selected_table_plan

        plan = selected_table_plan(state["semantic_plan"], state["request"]["intent"], accumulated)
        state.update(semantic_plan=plan, semantic_choices=accumulated)
        if plan["decisions"]:
            _set_plan_question(state)
            return
    state.update(semantic_choices=accumulated, semantic_plan_confirmed=True)
    if kind or "blocks" in choices:
        state["plan_confirmation"] = review_confirmation(state, response, kind)
    state.pop("question", None)



def current_result(state: dict[str, Any]) -> dict[str, Any]:
    summary = task_summary(state)
    if state.get("project") and state["status"] == "complete":
        if "formats" in state["request"]:
            from sciplot_core.task_semantic_selected_delivery import current_selected_result

            return current_selected_result(state, summary, assert_sources_current=assert_sources_current)
        from sciplot_core.task_semantic_owner import describe_managed

        try:
            current = describe_managed(Path(state["project"]))
        except (ValueError, OSError, RuntimeError) as exc:
            summary.update(status="blocked", ready_to_use=False, current_project={"status": "unknown", "message": str(exc)})
            return summary
        summary["current_project"] = current
        exports = (state.get("result") or {}).get("exports", [])
        from sciplot_core.task_semantic_delivery import delivery_current
        from sciplot_core.task_semantic_selected_delivery import IDENTITY_FIELDS

        native_delivery_current = delivery_current(state)
        exported = state.get("result") or {}
        identities_match = bool(exported.get("plot_id")) and all(
            current.get(key) == exported.get(key) for key in IDENTITY_FIELDS
        )
        export_current = current.get("export_current") or {}
        # Only the execution owner can compare its actual render recipe. The
        # client process has a different startup/environment identity.
        plot_current = (current["status"] == "current" and current.get("pending") is None
                        and identities_match and bool(exports) and export_current.get("current") is True
                        and export_current.get("byte_inventory_verified") is True)
        ready = native_delivery_current and plot_current
        summary.update(ready_to_use=ready, readiness_evaluated=True, native_delivery_current=native_delivery_current)
        if ready:
            from sciplot_core.task_semantic_delivery import handoff_paths

            summary["next_step"] = {"action": "review_exports_and_deliver", "task": state["task_dir"],
                **handoff_paths(state),
                "delivery": state["delivery_result"]["delivery"],
                "message": "Review the actual exported images. The Managed document is the scientific authority; retain original attachments and its .sciplot_documents directory."}
        elif plot_current:
            summary.update(status="blocked", next_step={"action": "finish_native_delivery", "task": state["task_dir"],
                "cli_argv": ["sciplot", "task", "resume", state["task_dir"], "--retry", "--json"],
                "response_template": {"retry": True},
                "message": "The original export is preserved, but the final native snapshot/data/launcher delivery is missing or changed. Resume this same task; packaging never recreates or edits the plot."})
        else:
            summary.update(status="blocked", next_step={"action": "resolve_current_evidence", "task": state["task_dir"],
                "inspect_cli_argv": ["sciplot", "plot", "describe", state["project"], "--scope", "summary", "--json"],
                "changed_inputs": current.get("changed_inputs", []),
                "message": "Historical task completion does not certify current source or native files. Inspect this plot and preserve the task; if an original changed, restore the exact original or explicitly confirm a source revision before continuing."})
    return summary
