"""Closed ordinary categorical choices, independent of experimental identities."""

from __future__ import annotations

import json
from typing import Any

from jsonschema import Draft202012Validator

from sciplot_core.mapping_contract.categorical import categorical_binding_schema, validate_categorical_binding
from sciplot_core.task_errors import TaskControlError


def categorical_request_schema() -> dict[str, Any]:
    text = {"type": "string", "minLength": 1}
    return {"type": "object", "additionalProperties": False,
            "properties": {"version": {"type": "integer", "const": 1},
                           "project_file": text, "append_to": text, "expected_generation": text,
                           "action": {"const": "create"}, "source": text, "out": text,
                           "categorical": categorical_binding_schema(),
                           "missing_values": {"enum": ["exclude"]},
                           "task_dir": {**text, "deprecated": True}},
            "dependentRequired": {"append_to":["expected_generation"], "expected_generation":["append_to"]},
            "dependentSchemas":{"project_file":{"not":{"anyOf":[{"required":["append_to"]},{"required":["out"]}]}},
                                "append_to":{"not":{"required":["out"]}}},
            "required": ["version", "action", "source", "categorical"]}


def categorical_response_schema() -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False,
            "properties": {"expected_question_id": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                           "categorical": categorical_binding_schema(),
                           "missing_values": {"enum": ["exclude"]}},
            "required": ["expected_question_id", "categorical"]}


def validate_categorical_request(value: dict[str, Any]) -> dict[str, Any]:
    try:
        validate_categorical_binding(value.get("categorical"))
    except ValueError as exc:
        raise TaskControlError("invalid_categorical_request", str(exc)) from exc
    error = next(Draft202012Validator(categorical_request_schema()).iter_errors(value), None)
    if error is not None:
        raise TaskControlError("invalid_categorical_request", error.message)
    return dict(json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False)))
