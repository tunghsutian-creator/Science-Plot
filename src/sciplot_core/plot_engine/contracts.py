"""Shared closed request schemas for semantic plot lifecycle operations."""

from copy import deepcopy
from typing import Any

from sciplot_core.plot_document.schema import closed
from sciplot_core.plot_document.validation import validate_wire

_KEY = {"type": "string", "minLength": 1, "maxLength": 128}
_REVISION = {"type": "integer", "minimum": 0}
_PATH = {"type": "string", "minLength": 1, "pattern": "^/"}


def create_schema() -> dict[str, Any]:
    from sciplot_core.plot_document.templates import binding_schema, template_schema, theme_schema

    original = closed({"idempotency_key": deepcopy(_KEY), "source": deepcopy(_PATH),
                   "rule_id": {"type": "string", "minLength": 1},
                   "template": {"type": "string", "minLength": 1},
                   "profile": deepcopy(_PATH), "out": deepcopy(_PATH)},
                  ["idempotency_key", "source"])
    templated = closed({"idempotency_key": deepcopy(_KEY), "template_definition": template_schema(),
                        "data_binding": binding_schema(), "theme": theme_schema(),
                        "mode": {"enum": ["managed", "legacy"]},
                        "scientific_executors": {"type": "object", "additionalProperties": {"type": "object"}},
                        "rule_id": {"type": "string", "minLength": 1}, "out": deepcopy(_PATH)},
                       ["idempotency_key", "template_definition", "data_binding", "rule_id"])
    from sciplot_core.plot_ir.figure_document import template_schema as figure_template_schema, theme_schema as figure_theme_schema

    figure = deepcopy(templated)
    figure["properties"].update(template_definition=figure_template_schema(), theme=figure_theme_schema(),
                                mode={"const": "managed"}, storage={"const": "project_store_v2"})
    # The task hands off separately through its existing publication owner.
    # An external out or host-executor request is not this private build route.
    figure["dependentSchemas"] = {"storage": {"not": {"anyOf": [
        {"required": ["out"]}, {"required": ["scientific_executors"]},
    ]}}}
    return {"oneOf": [original, templated, figure]}


def native_review_schema(*, viewport: bool = False) -> dict[str, Any]:
    from sciplot_core.plot_document.schema import DIGEST

    return closed({**({"presentation_hash": DIGEST} if viewport else {}),
                   "ir_hash": DIGEST, "native_state_hash": DIGEST,
                   "compiler_identity": closed({"name": {"type": "string"}, "version": {"type": "string"},
                                                "content_hash": DIGEST})})


def rollback_schema(*, standalone: bool = True) -> dict[str, Any]:
    original = {"base_revision": deepcopy(_REVISION), "target_revision": deepcopy(_REVISION),
                "idempotency_key": deepcopy(_KEY)}
    directory = closed(original)
    if not standalone:
        return directory
    from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, project_file_edit_guards_schema, project_file_revision_schema

    common = {"mode": {"enum": ["history", "plan", "apply"]}, "plot_id": IDENTIFIER}
    review = native_review_schema()
    # Missing custody remains parseable for receipt-only recovery of old saves.
    review["properties"]["review_id"] = DIGEST
    archive = closed({**common, **original, **project_file_edit_guards_schema(),
        "expected_target_revision": project_file_revision_schema(),
        "before_revision": deepcopy(_REVISION), "limit": {"type": "integer", "minimum": 1, "maximum": 20},
        "expected_generation": {"type": "string", "pattern": "^[0-9a-f]{32}$"}, "plan_id": DIGEST,
        "review": review,
    }, list(common))
    return {"oneOf": [directory, archive]}


def resume_schema(*, standalone: bool = True) -> dict[str, Any]:
    properties = {"plot_id": deepcopy(_KEY), "base_revision": deepcopy(_REVISION),
                  "idempotency_key": deepcopy(_KEY)}
    if standalone:
        from sciplot_core.plot_document.schema import project_file_edit_guards_schema

        properties.update(project_file_edit_guards_schema())
        properties["expected_generation"] = {"type": "string", "pattern": "^[0-9a-f]{32}$"}
    return closed(properties, ["plot_id", "base_revision", "idempotency_key"])


def archive_intent_lookup_request(request: dict[str, Any]) -> dict[str, Any]:
    """Project an approved edit onto the existing receipt-only operation."""
    return {key: request[key] for key in ("plot_id", "base_revision", "idempotency_key",
                                         "expected_project_id", "expected_revision", "expected_generation") if key in request}


def decide_schema() -> dict[str, Any]:
    from sciplot_core.task_contract import task_response_schema

    return {"oneOf": [closed({"decision_id": deepcopy(_KEY), "base_revision": deepcopy(_REVISION),
                              "accept": {"type": "boolean"}}),
                      closed({"decision_id": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                              "base_revision": deepcopy(_REVISION), "reimport": {"const": True}}),
                      closed({"response": task_response_schema()})]}


def validate_create(value: Any) -> dict[str, Any]:
    validate_wire(value, create_schema(), code="plot_invalid_create")
    assert isinstance(value, dict)
    return deepcopy(value)


def validate_rollback(value: Any, *, standalone: bool = False) -> dict[str, Any]:
    validate_wire(value, rollback_schema(standalone=standalone), code="plot_invalid_rollback")
    assert isinstance(value, dict)
    return deepcopy(value)


def validate_resume(value: Any, *, standalone: bool = False) -> dict[str, Any]:
    validate_wire(value, resume_schema(standalone=standalone), code="plot_invalid_resume")
    assert isinstance(value, dict)
    return deepcopy(value)


def validate_decide(value: Any) -> dict[str, Any]:
    validate_wire(value, decide_schema(), code="plot_invalid_decision")
    assert isinstance(value, dict)
    return deepcopy(value)
