"""Versioned complete-task requests, separate from rendering and scientific state."""

from __future__ import annotations

import json
from typing import Any

from sciplot_core.plot_document.schema import IDENTIFIER, closed, project_file_revision_schema
from sciplot_core.task_choice_schema import annotation_response_schema, column_mapping_schema, table_response_schema, metadata_response_schema, initial_mapping_schema, mapping_response_schema, mapping_candidate_response_schema

from sciplot_core.task_errors import TaskControlError as TaskControlError

_FIELDS = {
    "create": {"source", "worksheet", "rule_id", "template", "out", "profile", "choose_columns", "mapping", "xscale", "normalization", "curve_display", "summary_statistic", "missing_values"},
    "edit": {"project", "figure_id", "expected_document_sha256", "operations", "export"},
    "export": {"project"},
    "update_source": {"project", "source", "worksheet", "choose_columns"},
}
_REQUIRED = {
    "create": {"source"},
    "edit": {"project", "expected_document_sha256", "operations"},
    "export": {"project"},
    "update_source": {"project", "source"},
}


STANDARD_ARCHIVE_RULES = ("rheology_frequency_sweep", "flexural_curve")


def public_edit_palettes() -> dict[str, list[str]]:
    from sciplot_core.policy.contract_loader import load_plot_contract

    return {name: list(palette.categorical) for name, palette in load_plot_contract().palettes.items()
            if palette.public}


def common_edit_schema() -> dict[str, Any]:
    """Closed transport arguments for the same CLI entry, with no request file."""
    text = {"type": "string", "minLength": 1, "maxLength": 2048}
    return closed({"target": text, "intent": text,
                   "palette": {"enum": list(public_edit_palettes())},
                   "font_size": text, "font_family": text, "legend_font_size": text,
                   "legend_visible": {"type": "boolean"},
                   "legend_columns": {"type": "integer", "minimum": 1, "maximum": 32},
                   "series_labels": {"type": "object", "minProperties": 1, "additionalProperties": {"type": "string", "minLength": 1, "maxLength": 500}},
                   "series_visibility": {"type": "object", "minProperties": 1, "additionalProperties": {"type": "boolean"}},
                   "legend_position": {"type": "array", "minItems": 2, "maxItems": 2,
                                       "items": {"type": "number", "minimum": 0, "maximum": 1}},
                   "expected_saved_figure": closed({"project_id": IDENTIFIER, "revision_token": project_file_revision_schema()}, ["project_id", "revision_token"]),
                   "figure_id": text, "task_dir": text}, ["target"])


def _measured_suite_schema() -> dict[str, Any]:
    location = {"type": "string", "minLength": 1}
    return closed({"version": {"type": "integer", "const": 1}, "action": {"const": "create"},
                   "rule_id": {"enum": list(STANDARD_ARCHIVE_RULES)}, "source": location, "project_file": location,
                   "task_dir": location}, ["version", "action", "rule_id", "source", "project_file"])


def task_request_schema(*, selected_formats: bool = True) -> dict[str, Any]:
    from sciplot_core.studio_core.annotation_schema import annotation_operation_capabilities

    variants = []
    for action, fields in _FIELDS.items():
        properties: dict[str, Any] = {
            "version": {"type": "integer", "const": 1},
            "action": {"type": "string", "const": action},
            "task_dir": {"type": "string", "minLength": 1, "deprecated": True,
                         "description": "Compatibility transport alias. Prefer CLI --task-dir or the MCP outer task_dir; conflicting values are rejected."},
            **{key: {"type": "string", "minLength": 1} for key in sorted(fields)},
        }
        if action in {"create", "update_source"}:
            properties["choose_columns"] = {
                "type": "boolean", "const": True,
                "description": "For registered rules with table mapping. For ordinary_xy use a semantic intent and its original column bindings, not choose_columns.",
            }
        if action == "edit":
            properties["export"] = {"type": "boolean", "default": True,
                                    "description": "False saves the reviewed edit for continued work; export later with an export task."}
            properties["expected_document_sha256"] = {
                "type": "string", "pattern": "^[a-f0-9]{64}$",
            }
            properties["operations"] = annotation_operation_capabilities()["operations_schema"]
        if action == "create":
            from sciplot_core.semantic_sources.stress_relaxation_protocol import normalization_protocol_schema
            from sciplot_core.task_scientific_presentation import presentation_requirement_properties

            properties.update(presentation_requirement_properties())
            properties["missing_values"] = {"enum": ["exclude"], "description": "Explicit scientific instruction to exclude missing replicates and disclose valid n; never fills cells."}
            properties["mapping"] = initial_mapping_schema()
            properties["normalization"] = normalization_protocol_schema()
            properties["xscale"] = {"enum": ["log", "linear"],
                "description": "Explicit stress-relaxation time display; normalization uses the original source before domain projection."}
        variant: dict[str, Any] = {
            "type": "object", "additionalProperties": False,
            "properties": properties,
            "required": ["version", "action", *sorted(_REQUIRED[action])],
        }
        if action == "create":
            variant["dependentSchemas"] = {"mapping": {"required": ["rule_id"], "not": {"required": ["profile"]}},
                "normalization": {"required": ["rule_id"], "properties": {"rule_id": {"const": "rheology_stress_relaxation"}}},
                "missing_values": {"required": ["summary_statistic"], "properties": {"summary_statistic": {"const": "mean_sample_sd_n"}}}}
        variants.append(variant)
    from sciplot_core.task_semantic_contract import semantic_request_schema
    from sciplot_core.task_categorical_contract import categorical_request_schema
    from sciplot_core.task_bound_heatmap import heatmap_request_schema

    from sciplot_core.task_relaxation import relaxation_request_schema

    semantic = semantic_request_schema()
    if not selected_formats:
        semantic["properties"].pop("formats")
    return {"oneOf": [*variants, semantic, categorical_request_schema(), heatmap_request_schema(), relaxation_request_schema(),
                       _measured_suite_schema()]}


def task_response_schema() -> dict[str, Any]:
    from sciplot_core.studio_core.annotation_schema import annotation_operation_capabilities

    operation_id = {"type": "string", "pattern": "^[a-f0-9]{64}$",
                    "description": "Current preview operation_id. Required for revisions and for accepting or rejecting a revised preview."}
    replacement = {**annotation_operation_capabilities()["operations_schema"],
                   "description": "Replace the whole batch against the same saved document; this does not append to the old preview."}
    from sciplot_core.task_semantic_contract import semantic_response_schemas

    from sciplot_core.task_missing_values import missing_values_response_schema
    from sciplot_core.task_categorical_contract import categorical_response_schema

    return {
        "oneOf": [
            categorical_response_schema(),
            *semantic_response_schemas(),
            closed({"expected_question_id": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                    "confirm_plan": {"const": False}}, ["expected_question_id", "confirm_plan"]),
            missing_values_response_schema(),
            {"type": "object", "additionalProperties": False,
             "properties": {"expected_question_id": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                            "out": {"type": "string", "minLength": 1}},
             "required": ["expected_question_id", "out"]},
            {"type": "object", "additionalProperties": False,
             "properties": {"expected_question_id": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                            "worksheet": {"type": "string", "minLength": 1}},
             "required": ["expected_question_id", "worksheet"]},
            table_response_schema(),
            mapping_response_schema(),
            mapping_candidate_response_schema(),
            metadata_response_schema(),
            annotation_response_schema(),
            {"type": "object", "additionalProperties": False,
             "properties": {
                 "expected_question_id": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                 "column_mapping": column_mapping_schema()},
             "required": ["expected_question_id", "column_mapping"]},
            {"type": "object", "additionalProperties": False,
             "properties": {"accept_source_update": {"type": "boolean"},
                            "expected_revision_id": {"type": "string", "pattern": "^[a-f0-9]{64}$"}},
             "required": ["accept_source_update", "expected_revision_id"]},
            {"type": "object", "additionalProperties": False,
             "properties": {key: {"type": "string", "minLength": 1}
                            for key in ("rule_id", "template")},
             "required": ["rule_id"]},
            {"type": "object", "additionalProperties": False,
             "properties": {"accept_preview": {"type": "boolean"},
                            "expected_operation_id": operation_id},
             "required": ["accept_preview"]},
            {"type": "object", "additionalProperties": False,
             "properties": {"revise_operations": replacement,
                            "expected_operation_id": operation_id},
             "required": ["revise_operations", "expected_operation_id"]},
            {"type": "object", "additionalProperties": False,
             "properties": {"revise_operations": replacement,
                            "expected_preview_revision": {"type": "integer", "minimum": 1,
                                "description": "Current preview_revision, only for blocked/previewing tasks. A needs_review preview requires its expected_operation_id instead."}},
             "required": ["revise_operations", "expected_preview_revision"]},
            {"type": "object", "additionalProperties": False,
             "properties": {"retry": {"type": "boolean", "const": True}},
             "required": ["retry"]},
        ],
    }


def validate_task_request(value: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TaskControlError("invalid_task_request", "任务请求必须是 JSON 对象。")
    action = value.get("action")
    if action == "create" and value.get("rule_id") in STANDARD_ARCHIVE_RULES and "project_file" in value and "source" in value:
        from jsonschema import Draft202012Validator

        if not Draft202012Validator(_measured_suite_schema()).is_valid(value) or any(
            not value[key].strip() for key in ("source", "project_file", "task_dir") if key in value
        ):
            raise TaskControlError("invalid_task_fields", "Save a standard frequency or curated flexural suite from its original folder, rule and new .sciplot path only.")
        return dict(value)
    if action == "create" and "heatmap" in value:
        from sciplot_core.task_bound_heatmap import validate_heatmap_request

        return validate_heatmap_request(value)
    if action == "create" and "relaxation" in value:
        from sciplot_core.task_relaxation import validate_relaxation_request

        return validate_relaxation_request(value)
    if action == "create" and "categorical" in value:
        from sciplot_core.task_categorical_contract import validate_categorical_request

        return validate_categorical_request(value)
    if action == "create":
        from sciplot_core.task_scientific_presentation import validate_presentation_requirements

        validate_presentation_requirements(value)
    if action == "create" and ("sources" in value or "intent" in value):
        from jsonschema import Draft202012Validator
        from sciplot_core.task_semantic_contract import semantic_request_schema, validate_intent

        validate_intent(value.get("intent"))
        if not Draft202012Validator(semantic_request_schema()).is_valid(value):
            raise TaskControlError("invalid_task_fields", "Use sources and intent for a supported curve. Check intent.rule_id against the requested destination. Suite rules require source and top-level rule_id. Keep the original destination.")
        normalized = dict(json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False)))
        if "formats" in normalized:
            normalized["formats"] = sorted(normalized["formats"])
        return normalized
    if type(value.get("version")) is not int or value["version"] != 1:
        raise TaskControlError("unsupported_task_version", "任务接口版本必须为 1。")
    if not isinstance(action, str) or action not in _FIELDS:
        raise TaskControlError("unsupported_task_action", "任务支持 create、edit、export、update_source。")
    allowed = {"version", "action", "task_dir"} | _FIELDS[action]
    if set(value) - allowed or not _REQUIRED[action] <= set(value):
        missing = sorted(({"version", "action"} | _REQUIRED[action]) - set(value))
        unsupported = sorted(set(value) - allowed)
        raise TaskControlError("invalid_task_fields", f"{action} 请求缺少字段：{missing}；不支持字段：{unsupported}。"
                               f"允许字段：{sorted(allowed)}。保留其他合法字段（如 out）。")
    for key in (_FIELDS[action] | {"task_dir"}) & set(value) - {"operations", "export", "choose_columns", "mapping", "normalization"}:
        if not isinstance(value[key], str) or not value[key].strip():
            raise TaskControlError("invalid_task_field", f"{key} 必须是非空字符串。")
    if action == "edit":
        if "export" in value and type(value["export"]) is not bool:
            raise TaskControlError("invalid_export_choice", "export 必须为 true 或 false。")
        digest = value["expected_document_sha256"]
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise TaskControlError("invalid_document_revision", "请使用查询返回的文档版本。")
        operations = value["operations"]
        if not isinstance(operations, list) or not 1 <= len(operations) <= 100:
            raise TaskControlError("invalid_operations", "一次请求需要 1–100 个操作。")
        if not all(isinstance(item, dict) for item in operations):
            raise TaskControlError("invalid_operations", "每个操作必须是 JSON 对象。")
    if value.get("profile") and (value.get("rule_id") or value.get("template")):
        raise TaskControlError("profile_selection_conflict", "复用配置时不同时覆盖规则和模板。")
    if "choose_columns" in value and value["choose_columns"] is not True:
        raise TaskControlError("invalid_column_choice", "显式列选择使用 choose_columns=true。")
    if value.get("choose_columns") and value.get("profile"):
        raise TaskControlError("profile_selection_conflict", "列选择需要当前原始证据，不能同时复用旧配置。")
    if "missing_values" in value and (value["missing_values"] != "exclude" or value.get("summary_statistic") != "mean_sample_sd_n"):
        raise TaskControlError("invalid_missing_values_policy", "missing_values=exclude requires an explicit mean_sample_sd_n replicate summary.")
    if "xscale" in value and value["xscale"] not in {"log", "linear"}:
        raise TaskControlError("invalid_source_option", "xscale must be log or linear.")
    if "normalization" in value:
        from sciplot_core.semantic_sources.stress_relaxation_protocol import normalization_protocol

        try:
            if value.get("rule_id") != "rheology_stress_relaxation":
                raise ValueError("Measured strain-target normalization requires the explicit stress-relaxation rule.")
            normalization_protocol(value["normalization"])
        except ValueError as exc:
            raise TaskControlError("invalid_source_option", str(exc)) from exc
    if "mapping" in value:
        from jsonschema import Draft202012Validator

        if not Draft202012Validator(initial_mapping_schema()).is_valid(value["mapping"]):
            raise TaskControlError("invalid_initial_mapping", "mapping 需要原文件 SHA、完整 table_selection 和 column_mapping；不接收重写的数值数组。")
        if not value.get("rule_id") or value.get("profile"):
            raise TaskControlError("invalid_initial_mapping", "预先提交映射需要明确 rule_id，不能复用旧 profile。")
    return dict(json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False)))
