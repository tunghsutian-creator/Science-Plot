"""Explicit experiment lists; existing tasks retain scientific meaning and execution."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from sciplot_core.studio_core.annotation_schema import annotation_operation_capabilities, object_schema, validate_operation_batch
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.task_contract import TaskControlError, task_request_schema, task_response_schema, validate_task_request


def reference_protocol_schema() -> dict[str, Any]:
    from sciplot_core.panel_assembly.schema import measured_comparison_page_schema
    from sciplot_core.plot_document.schema import project_file_revision_schema
    from sciplot_core.source_inspection.acquisition_independence import measured_pair_fields

    text = {"type":"string","minLength":1,"maxLength":128}
    item = object_schema({
        "figure_id":text,"expected_revision":project_file_revision_schema(),
        "comparison":{"enum":["match","separate"]},
        **measured_pair_fields(),
    },["figure_id","expected_revision","comparison"])
    return object_schema({
        "comparison_page":measured_comparison_page_schema(),
        "generation":{"type":"string","pattern":"^[a-f0-9]{32}$"},
        "items":{"type":"object","minProperties":1,"maxProperties":32,"additionalProperties":item},
    },["generation","items","comparison_page"])


def archive_review_schema() -> dict[str, Any]:
    """One explicitly new archive, or an existing exact receiving generation."""
    from sciplot_core.panel_assembly.schema import PAGE_ID, PAGE_NAME

    text = {"type": "string", "minLength": 1}
    axis = {"type": "integer", "minimum": 1, "maximum": 12}
    position = {"type": "integer", "minimum": 0, "maximum": 11}
    size = {"type": "number", "exclusiveMinimum": 0, "maximum": 1000}
    panel = object_schema({"item_id": text, "row": position, "column": position,
                           "row_span": axis, "column_span": axis}, ["item_id", "row", "column"])
    page = object_schema({"id": PAGE_ID, "name": PAGE_NAME, "rows": axis, "columns": axis,
                          "width_mm": size, "height_mm": size,
                          "panels": {"type": "array", "minItems": 1, "maxItems": 32, "items": panel}},
                         ["id", "name", "rows", "columns", "width_mm", "height_mm", "panels"])
    schema = object_schema({"project_file": text,
                            "expected_project_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"},
                            "expected_generation": text,
                            "reference_protocol": reference_protocol_schema(),
                            "pages": {"type":"array","minItems":1,"maxItems":16,"items":page}},
                           ["project_file","pages"])
    schema["description"] = (
        "Group archive review admits new figures/pages only. When correcting a retained original and pairing "
        "new acquisitions in the same review, use the project_file_replace_series_source experiment checkpoint instead."
    )
    schema["dependentRequired"] = {"expected_project_id":["expected_generation"],
                                    "expected_generation":["expected_project_id"],
                                    "reference_protocol":["expected_project_id","expected_generation"]}
    return schema


def group_layout_revision_schema() -> dict[str, Any]:
    return object_schema({
        "action":{"const":"revise_layout"},
        "expected_layout_id":{"type":"string","pattern":"^[a-f0-9]{64}$"},
        "pages":archive_review_schema()["properties"]["pages"],
    }, ["action","expected_layout_id","pages"])


def group_review_schema() -> dict[str, Any]:
    from sciplot_core.plot_document.schema import closed

    review_id = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    approve = closed({"action": {"const": "approve"}, "review_id": review_id,
                      "recipient": {"type": "string", "pattern": r"^/.*\.sciplot$"}},
                     ["action", "review_id"])
    cancel = closed({"action": {"const": "cancel"}, "review_id": review_id}, ["action", "review_id"])
    return {"oneOf": [approve, cancel, group_layout_revision_schema()]}


def reviewed_child_request(task: dict[str, Any], archive: dict[str, Any]) -> dict[str, Any]:
    if task.get("action") != "create" or {"append_to","project_file","out","expected_generation","expected_project_id","task_dir"} & task.keys():
        raise TaskControlError("group_archive_child_scope",
                               "Choose scientific creation items without a separate archive, output, or child task.")
    stack = task.get("curve_display")=="stacked_offset" and task.get("intent",{}).get("rule_id")=="ftir_spectrum"
    stack_choice = stack and task.get("choose_columns") is True
    dma = task.get("intent",{}).get("rule_id")=="dma_temperature_sweep"
    if "expected_project_id" in archive:
        target = {"append_to":archive["project_file"],"expected_generation":archive["expected_generation"]}
        if stack or dma:
            target["expected_project_id"] = archive["expected_project_id"]
    else:
        target = {"project_file":archive["project_file"]}
    complete = {**task, **target}
    if stack_choice:
        complete.pop("choose_columns")
        return {**validate_task_request(complete),"choose_columns":True}
    return validate_task_request(complete)


def group_request_schema() -> dict[str, Any]:
    text = {"type": "string", "minLength": 1, "maxLength": 200}
    preset = object_schema({
        "preset": {"type": "string", "minLength": 1},
        "expected_preset_sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
    }, ["preset", "expected_preset_sha256"])
    preset["description"] = "Shared native sample style preset; applies only to source-based native create items."
    presentation = object_schema({
        "figure_id": text,
        "operations": annotation_operation_capabilities()["operations_schema"],
    }, ["operations"])
    presentation["description"] = (
        "Native create requests only (source, not sources+intent). Explicit existing edit operations after native preparation and before first export. "
        "A multi-figure project requires figure_id. Every changed candidate still requires review."
    )
    task = task_request_schema(selected_formats=False)
    intake = deepcopy(task)
    for variant in tuple(intake["oneOf"]):
        if "heatmap" in variant.get("properties", {}):
            # Group heatmaps get their mandatory exact archive from the parent.
            variant["oneOf"].append({"not":{"anyOf":[{"required":[key]} for key in
                                         ("project_file","append_to","expected_generation")]}})
        if "intent" in variant.get("properties", {}):
            # In this reviewed flow the existing FTIR choice happens before the
            # existing stacked-spectrum planner. Singular task rules do not change.
            stacked = deepcopy(variant)
            stacked["dependentSchemas"].pop("choose_columns")
            stacked["properties"]["curve_display"] = {"const":"stacked_offset"}
            stacked["required"] += ["curve_display","choose_columns"]
            intake["oneOf"].append(stacked)
    schema = object_schema({
        "version": {"type": "integer", "const": 1}, "title": text, "archive_review": archive_review_schema(),
        "sample_style_preset": preset,
        "items": {"type": "array", "minItems": 1, "maxItems": 32, "items": object_schema({
            "id": {"type": "string", "pattern": "^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$"},
            "label": text, "request": {"anyOf":[task,intake]}, "presentation": presentation,
        }, ["id", "label", "request"])},
    }, ["version", "title", "items"])
    schema["else"] = {"properties":{"items":{"items":{"properties":{"request":task}}}}}
    schema["if"] = {"required":["archive_review"]}
    return schema


def group_responses_schema() -> dict[str, Any]:
    coordinate = {"type":"string","pattern":"^column:[0-9]+$"}
    columns = object_schema({"expected_question_id":{"type":"string","pattern":"^[a-f0-9]{64}$"},
                             "confirm_plan":{"const":True},
                             "choices":{**object_schema({"x_column":coordinate,"y_column":coordinate},[]),"minProperties":1}},
                            ["expected_question_id","confirm_plan","choices"])
    return {"type": "array", "maxItems": 32, "items": object_schema({
        "item_id": {"type": "string", "minLength": 1},
        "task_dir": {"type": "string", "minLength": 1},
        "response": {"oneOf":[task_response_schema(),columns]},
    }, ["item_id", "task_dir", "response"])}


def validate_shape(value: Any, schema: dict[str, Any]) -> None:
    try:
        json.dumps(value, allow_nan=False)
        error = next(Draft202012Validator(schema).iter_errors(value), None)
        if error:
            location = "/".join(map(str, error.absolute_path))
            raise ValueError(f"{location}: {error.message[:400]}")
    except (TypeError, ValueError) as exc:
        raise TaskControlError("invalid_task_group", str(exc)) from exc


def validate_reviewed_pages(pages: list[dict[str, Any]], ids: list[str]) -> None:
    page_ids = [row["id"].casefold() for row in pages]
    if "default" in page_ids or len(page_ids)!=len(set(page_ids)):
        raise TaskControlError("group_archive_page_identity", "Use distinct explicit non-default names for all new archive pages.")
    for page in pages:
        labels = set()
        occupied: set[tuple[int, int]] = set()
        for panel in page["panels"]:
            key,row,column = (panel[field] for field in ("item_id","row","column"))
            if key not in ids or key in labels:
                raise TaskControlError("group_archive_panel_identity", "Select an admitted item once per named layout panel.")
            labels.add(key)
            cells = {(i,j) for i in range(row,row+panel.get("row_span",1))
                               for j in range(column,column+panel.get("column_span",1))}
            if any(i>=page["rows"] or j>=page["columns"] for i,j in cells) or cells & occupied:
                raise TaskControlError("group_archive_layout_invalid", "Panel positions must fit the declared grid without overlap.")
            occupied.update(cells)


def normalize_group_request(value: dict[str, Any], *, base_dir: Path | None = None) -> dict[str, Any]:
    validate_shape(value, group_request_schema())
    request = json.loads(json.dumps(value, ensure_ascii=False))
    base = base_dir or Path.cwd()

    def absolute(raw: str) -> str:
        path = Path(raw).expanduser()
        return str(canonical_path(path if path.is_absolute() else base / path))

    ids = [item["id"] for item in request["items"]]
    if len(set(ids)) != len(ids):
        raise TaskControlError("duplicate_group_item", "实验组中的 id 必须唯一。")
    archive = request.get("archive_review")
    if archive is not None:
        archive["project_file"] = absolute(archive["project_file"])
        if Path(archive["project_file"]).suffix != ".sciplot":
            raise TaskControlError("group_archive_target_invalid", "Use one standalone .sciplot target.")
        if request.get("sample_style_preset") or any("presentation" in item for item in request["items"]):
            raise TaskControlError("group_archive_presentation_scope", "Reviewed archive groups use each existing scientific intent and the named shared layouts.")
        validate_reviewed_pages(archive["pages"], ids)
        if "reference_protocol" in archive:
            protocol = archive["reference_protocol"]
            if protocol["comparison_page"]["id"].casefold() in {"default",*(page["id"].casefold() for page in archive["pages"])}:
                raise TaskControlError("reference_protocol_page_scope", "The new comparison page must use its own unused page ID.")
            reference = protocol["items"]
            if set(reference)!=set(ids):
                raise TaskControlError("reference_protocol_scope", "Each new scientific item must have one explicitly selected reference role.")
            for item in reference.values():
                specimens = item.get("specimens",[])
                for field in ("reference","observed"):
                    if len({pair[field] for pair in specimens})!=len(specimens):
                        raise TaskControlError("reference_protocol_specimen_scope", "Declare a one-to-one exact specimen mapping.")
    for item in request["items"]:
        if archive is not None:
            reviewed_child_request(item["request"],archive)
            task = item["request"]
        else:
            task = validate_task_request(item["request"])
        for key in ("source", "project", "out", "profile"):
            if key in task:
                task[key] = absolute(task[key])
        for key in ("append_to", "project_file"):
            if key in task:
                path = Path(task[key]).expanduser()
                task[key] = str(path if path.is_absolute() else (base / path).absolute())
        if "sources" in task:
            from sciplot_core.task_semantic_creation import normalize_sources

            task["sources"] = [absolute(source) for source in task["sources"]]
            normalize_sources(task)
        if "intent" in task and (item.get("presentation") or request.get("sample_style_preset")):
            raise TaskControlError("group_presentation_scope", "Native presentation operations require a native create request; express semantic presentation in intent.")
        if task["action"] == "edit":
            validate_operation_batch(task["operations"])
            for operation in task["operations"]:
                if operation["op"] == "apply_sample_style_preset":
                    operation["preset"] = absolute(operation["preset"])
        if request.get("sample_style_preset") and task["action"] != "create":
            raise TaskControlError("group_preset_scope", "共享样品预设用于新建实验组；已有图请提供显式 edit 请求。")
        if "presentation" in item:
            if task["action"] != "create":
                raise TaskControlError("group_presentation_scope", "presentation belongs to a create item; use an explicit edit request for saved figures.")
            operations = item["presentation"]["operations"]
            validate_operation_batch(operations)
            if request.get("sample_style_preset") and len(operations) == 100:
                raise TaskControlError("invalid_operations", "A shared preset and presentation must fit in one batch of at most 100 operations.")
            for operation in operations:
                if operation["op"] == "apply_sample_style_preset":
                    operation["preset"] = absolute(operation["preset"])
        item["request"] = task
    if "sample_style_preset" in request:
        request["sample_style_preset"]["preset"] = absolute(request["sample_style_preset"]["preset"])
    return dict(request)
