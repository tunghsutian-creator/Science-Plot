"""Resolve only supported scientific choices; retain fresh source-bound plans."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pandas as pd

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.foundation.json_io import atomic_write_json
from sciplot_core.foundation.source_tree import source_tree_sha256
from sciplot_core.materials_rules.catalog import iter_public_rules, resolve_rule_template
from sciplot_core.plan_preview import PlanPreviewResolution, resolve_plan_preview
from sciplot_core.render.inspection import observe_inspection
from sciplot_core.semantic import classify_source
from sciplot_core.source_tables import read_raw_table
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.task_contract import TaskControlError
from sciplot_core.task_column_mapping import column_question, mapped_plan_request, pause_for_columns, table_question


def assert_source_current(state: dict[str, Any]) -> Path:
    source = canonical_path(Path(state["request"]["source"]))
    digest = source_tree_sha256(source)
    if digest is None or digest != state["source_sha256"]:
        raise TaskControlError(
            "source_changed", "原始文件已变化。请用当前文件开始新任务，原任务不会覆盖数据。",
        )
    return source


def accept_worksheet_response(state: dict[str, Any], response: dict[str, Any]) -> None:
    """Accept this planner's source-bound worksheet question without creating output."""
    question = state.get("question", {})
    if (state["status"] != "needs_input" or question.get("field") != "worksheet"
            or set(response) != {"expected_question_id", "worksheet"}
            or response["expected_question_id"] != question.get("question_id")
            or response["worksheet"] not in question.get("worksheets", [])):
        raise TaskControlError("invalid_task_response", "Answer the current worksheet question with one advertised name.")
    assert_source_current(state)
    state["request"]["worksheet"] = response["worksheet"]
    state.pop("mapping_error", None)


def _profile_signature(source: Path, rule: str) -> dict[str, Any]:
    # An explicitly requested rule returns rule defaults without reading the
    # source. It therefore cannot establish whether a saved profile applies.
    if not source.is_file() or source.suffix.casefold() not in {".csv", ".tsv", ".txt", ".xlsx", ".xlsm"}:
        raise TaskControlError("profile_unavailable", "目前仅规范三行表头的单文件配对曲线支持保存配置；目录和专用仪器格式仍使用新计划。")
    worksheet: str | None = None
    if source.suffix.casefold() in {".xlsx", ".xlsm"}:
        with pd.ExcelFile(source) as workbook:
            if len(workbook.sheet_names) != 1:
                raise TaskControlError("profile_unavailable", "多工作表来源不能自动复用此配置，请明确本次实验。")
            worksheet = str(workbook.sheet_names[0])
    raw = read_raw_table(source, preserve_na_tokens=True)
    if raw.shape[0] < 4 or raw.shape[1] < 2 or raw.shape[1] % 2:
        raise TaskControlError("profile_unavailable", "配置需要列名、单位、样品三行元数据及明确的配对数据列。")
    rows = [[str(raw.iat[row, col]).strip() for col in range(raw.shape[1])] for row in range(3)]
    for row in rows:
        for text in row:
            if not text or text.casefold() in {"nan", "none"}:
                raise TaskControlError("profile_unavailable", "缺失表头或单位时不能自动复用配置。")
            try:
                float(text)
            except ValueError:
                continue
            raise TaskControlError("profile_unavailable", "未找到完整三行文字元数据，不能把数值当作导入配置。")
    pairs = [(rows[0][col:col + 2], rows[1][col:col + 2]) for col in range(0, raw.shape[1], 2)]
    if any(pair != pairs[0] for pair in pairs) or any(rows[2][col] != rows[2][col + 1] for col in range(0, raw.shape[1], 2)):
        raise TaskControlError("profile_unavailable", "仅列名及单位一致、样品成对对应的规范曲线可保存此配置。")
    try:
        starts_with_data = all(math.isfinite(float(str(raw.iat[3, col]))) for col in range(raw.shape[1]))
    except (TypeError, ValueError):
        starts_with_data = False
    if not starts_with_data:
        raise TaskControlError("profile_unavailable", "三行表头后不是明确的数值数据，不能自动复用配置。")
    semantics = classify_source(source)
    if semantics.get("rule_id") != rule:
        raise TaskControlError("profile_not_applicable", "当前来源的独立识别结果与保存的实验规则不一致，必须重新确认。")
    return {
        "source_type": source.suffix.casefold(), "worksheet": worksheet,
        "layout": "paired_columns_with_three_metadata_rows",
        "rule_id": semantics["rule_id"],
        "column_names": pairs[0][0], "declared_units": pairs[0][1],
    }


def _profile_selection(source: Path, path: Path) -> dict[str, Any]:
    profile = json.loads(canonical_path(path).read_text())
    if (
        not isinstance(profile, dict)
        or profile.get("kind") != "sciplot_task_profile"
        or profile.get("version") != 2
        or set(profile) != {"kind", "version", "selection", "signature", "sha256"}
    ):
        raise TaskControlError("invalid_profile", "配置文件格式不匹配。")
    if canonical_json_sha256(
        {key: value for key, value in profile.items() if key != "sha256"},
        allow_nan=False,
    ) != profile["sha256"]:
        raise TaskControlError("profile_changed", "保存的配置发生变化，请重新选择。")
    selected = profile["selection"]
    if (
        not isinstance(selected, dict)
        or set(selected) != {"rule_id", "template"}
        or not all(isinstance(value, str) and value for value in selected.values())
    ):
        raise TaskControlError("invalid_profile", "配置缺少规则与模板。")
    if _profile_signature(source, selected["rule_id"]) != profile["signature"]:
        raise TaskControlError("profile_not_applicable", "当前文件不适用此配置，请重新确认实验。")
    return dict(selected)


def _needs_rule_choice(
    state: dict[str, Any], *, reason_code: str, message: str,
    evidence: str | None = None,
    source: Path | None = None,
) -> None:
    state.pop("blocker", None)
    state.update({
        "status": "needs_input", "phase": "scientific_choice",
        "question": {
            "reason_code": reason_code, "message": message,
            "field": "rule_id", "evidence": evidence,
            "choices": [{"rule_id": rule.rule_id, "x": rule.x_axis.display_label,
                         "y": rule.y_axis.display_label,
                         "templates": list(rule.presentation_templates)}
                        for rule in iter_public_rules()],
        },
    })
    if source is not None:
        from sciplot_core.data_mapping.table_choice import source_table_snapshot
        from sciplot_core.data_mapping.table_diagnostics import table_diagnostics

        try:
            snapshot = source_table_snapshot(source)
            if snapshot:
                state["question"]["evidence"] = snapshot
                state["question"]["diagnostics"] = table_diagnostics(snapshot)
        except (OSError, ValueError, TypeError) as exc:
            state["question"]["table_error"] = str(exc)
    state["question"]["question_id"] = canonical_json_sha256(state["question"], allow_nan=False)


def plan_task(root: Path, state: dict[str, Any]) -> PlanPreviewResolution | None:
    source = assert_source_current(state)
    request = state["request"]
    selected = dict(state.get("selection") or {
        key: request[key] for key in ("rule_id", "template") if key in request
    })
    if not selected and request.get("profile"):
        try:
            selected = _profile_selection(source, Path(request["profile"]))
        except (TaskControlError, OSError, ValueError) as exc:
            _needs_rule_choice(state, reason_code=getattr(exc, "reason_code", "invalid_profile"),
                               message=f"此配置不能用于当前来源：{exc} 请重新确认实验规则。", source=source)
            return None
    inspected_plan = None
    if "rule_id" not in selected:
        try:
            inspection, inspected_plan = observe_inspection(source)
        except (OSError, ValueError, TypeError) as exc:
            inspection = {"inspection_error": str(exc)}
        resolution = inspection.get("inspection_resolution") or {}
        if resolution.get("status") == "ready_rule_authoritative":
            selected["rule_id"] = resolution["rule_id"]
        else:
            atomic_write_json(root / "inspection.json", inspection)
            failed_plan = inspection.get("scientific_plan")
            if isinstance(failed_plan, dict) and failed_plan.get("status") == "blocked" and failed_plan.get("blocker"):
                # Preserve the scientific owner's real source error; asking AI
                # to choose the same rule again cannot supply missing data.
                atomic_write_json(root / "plan.json", failed_plan)
                state.update(status="blocked", phase="planning", blocker=failed_plan["blocker"])
                return None
            _needs_rule_choice(state, reason_code="rule_selection_required",
                message="尚不能确定实验类型。请选择与原始数据实际含义一致的实验。",
                evidence=str(root / "inspection.json"), source=source)
            return None
    if request.get("worksheet") and selected.get("rule_id") != "tensile_curve":
        raise TaskControlError("invalid_source_option", "Creation worksheet selection is supported by the tensile workbook owner; use the existing table mapping for ordinary XY data.")
    if selected.get("rule_id") == "tensile_curve" and source.is_file() and source.suffix.lower() in {".xlsx", ".xls"} and not request.get("worksheet"):
        import pandas as pd
        with pd.ExcelFile(source) as workbook:
            sheets = list(workbook.sheet_names)
        if len(sheets) > 1 or request.get("choose_columns"):
            worksheet_question = {"field": "worksheet", "source_sha256": state["source_sha256"],
                        "worksheets": sheets, "message": "Choose the original tensile stress worksheet explicitly; specific stress is not tensile stress."}
            worksheet_question["question_id"] = canonical_json_sha256(worksheet_question, allow_nan=False)
            state.update(status="needs_input", phase="scientific_choice", question=worksheet_question, selection=selected)
            return None
    if request.get("mapping") and not state.get("mapping_choice") and not state.get("initial_mapping_attempted"):
        from sciplot_core.task_initial_mapping import apply_initial_mapping

        try:
            resolve_rule_template(selected["rule_id"], selected.get("template"))
        except ValueError as exc:
            _needs_rule_choice(state, reason_code="plan_rule_invalid", message=str(exc), source=source)
            return None
        if not apply_initial_mapping(root, state, source, selected):
            return None
    from sciplot_core.task_scientific_presentation import presentation_blocker, scientific_presentation

    try:
        effective = scientific_presentation(request, rule_id=selected["rule_id"], template=selected.get("template"))
    except ValueError:
        pass  # The established plan owner reports invalid rules/templates.
    else:
        state["scientific_presentation"] = {**effective, "source_sha256": state["source_sha256"]}
        blocker = presentation_blocker(request, effective)
        if blocker is not None:
            state.update(status="blocked", phase="planning", blocker=blocker)
            return None
    mapping_choice = state.get("mapping_choice")
    plan_request = mapped_plan_request(state) if mapping_choice else dict(selected)
    if "worksheet" in request:
        plan_request["sheet"] = request["worksheet"]
    for option in ("xscale", "normalization"):
        if option in request:
            plan_request[option] = request[option]
    if request.get("summary_statistic") == "raw_only" and selected["rule_id"] == "impact_metric":
        plan_request["summary_statistic"] = "raw_only"
    if request.get("summary_statistic") == "mean_sample_sd_n" and selected["rule_id"] == "impact_metric":
        from sciplot_core.task_replicate_summary import prepare_replicate_disclosure

        try:
            disclosure = prepare_replicate_disclosure(state, source)
        except ValueError as exc:
            state.update(status="blocked", phase="planning", blocker={
                "reason_code": "replicate_summary_source_invalid", "message": str(exc)})
            return None
        assert_source_current(state)
        if disclosure is None:
            return None
        plan_request.update(summary_statistic="mean_sample_sd_n", replicate_summary_disclosure=disclosure)
    observed = (
        inspected_plan
        if inspected_plan is not None and plan_request == {"rule_id": selected["rule_id"]}
        else resolve_plan_preview(source, request=plan_request)
    )
    plan = dict(observed.payload)
    atomic_write_json(root / "plan.json", plan)
    state["selection"] = {"rule_id": plan["rule_id"], "template": plan["template"]}
    blocker_snapshot = plan.get("blocker")
    reason = str(blocker_snapshot.get("reason_code", "")) if isinstance(blocker_snapshot, dict) else ""
    invalid_rule = reason in {"plan_rule_invalid", "plan_rule_unknown", "plan_template_unsupported"}
    if not mapping_choice and not invalid_rule and reason != "plan_source_option_invalid" and not request.get("worksheet"):
        from sciplot_core.task_column_mapping import replicate_mapping_mode

        shape = "replicates" if replicate_mapping_mode(state, selected) else "xy"
        question = column_question(source, state["selection"], explicit=request.get("choose_columns", False), mapping_shape=shape)
        if question is None and plan["status"] == "blocked":
            question = table_question(source, state["selection"], mapping_shape=shape)
        if question:
            if isinstance(blocker_snapshot, dict) and blocker_snapshot.get("issues"):
                question["source_issues"] = blocker_snapshot["issues"]
                question["question_id"] = canonical_json_sha256(
                    {key: value for key, value in question.items() if key != "question_id"}, allow_nan=False)
            if (shape == "xy" and not request.get("choose_columns") and plan["status"] == "blocked"
                    and question["field"] == "table_selection"):
                from sciplot_core.data_mapping.table_diagnostics import explicit_layout_mapping
                from sciplot_core.task_initial_mapping import apply_mapping_choices

                repair = explicit_layout_mapping(question["evidence"], question["diagnostics"])
                if repair is not None:
                    if apply_mapping_choices(root, state, repair, source, state["selection"]):
                        state.setdefault("automatic_repairs", []).append({
                            "code": "explicit_metadata_layout", "table_selection": repair["table_selection"],
                            "message": "Located complete original axis/unit/sample rows; reused validated XY mapping without changing cells."})
                        return plan_task(root, state)
                    return None
            pause_for_columns(state, question)
            return None
    if (plan["status"] == "blocked" and reason in {"mechanical_source_contract_invalid", "plan_source_option_invalid"}
            and state.get("question", {}).get("field") == "worksheet"):
        state.update(status="needs_input", phase="scientific_choice", mapping_error=plan["blocker"])
        return None
    if state.get("question", {}).get("field") == "worksheet":
        state.pop("question", None)
    if plan["status"] == "blocked":
        blocker_value = plan["blocker"]
        blocker = blocker_value if isinstance(blocker_value, dict) else {}
        reason = str(blocker.get("reason_code", "plan_blocked"))
        if mapping_choice and reason.endswith("_transform_invalid"):
            state.pop("mapping_choice", None)
            state.pop("data_mapping", None)
            pause_for_columns(state, mapping_choice["question"])
            state["mapping_error"] = plan["blocker"]
            return None
        if reason in {"plan_rule_invalid", "plan_rule_unknown", "plan_template_unsupported"} or (
            "question" in state and reason.endswith("_transform_invalid")
        ):
            _needs_rule_choice(state, reason_code=reason,
                message=f"当前选择无法用于此来源：{blocker.get('message', '')} 请更正实验规则或模板。",
                evidence=str(root / "plan.json"), source=source)
            return None
        state.update({"status": "blocked", "phase": "planning", "blocker": plan["blocker"]})
        return None
    state.pop("question", None)
    state.pop("mapping_error", None)
    from sciplot_core.task_scientific_presentation import sample_sd_source_blocker

    if request.get("summary_statistic") == "mean_sample_sd" and selected["rule_id"] == "impact_metric":
        blocker = sample_sd_source_blocker(request, state.get("scientific_presentation", {}), source)
        assert_source_current(state)
        if blocker is not None:
            state.update(status="blocked", phase="planning", blocker=blocker)
            return None
    return observed


def save_profile(root: Path, state: dict[str, Any]) -> None:
    source = assert_source_current(state)
    if state.get("mapping_choice"):
        state["profile"] = None
        state["profile_unavailable"] = {
            "reason_code": "mapped_profile_unsupported",
            "message": "本次列选择绑定此原始文件；新数据需要重新检查列、单位和样品。",
        }
        return
    selection = state["selection"]
    if not isinstance(selection.get("rule_id"), str):
        return
    try:
        signature = _profile_signature(source, selection["rule_id"])
    except (TaskControlError, OSError, ValueError) as exc:
        state["profile"] = None
        state["profile_unavailable"] = {"reason_code": getattr(exc, "reason_code", "profile_unavailable"), "message": str(exc)}
        return
    profile = {
        "kind": "sciplot_task_profile", "version": 2,
        "selection": selection,
        "signature": signature,
    }
    profile["sha256"] = canonical_json_sha256(profile, allow_nan=False)
    atomic_write_json(root / "profile.json", profile)
    state.pop("profile_unavailable", None)
    state["profile"] = str(root / "profile.json")
