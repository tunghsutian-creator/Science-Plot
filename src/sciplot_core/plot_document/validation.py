"""Strict finite JSON and bounded JSON-pointer validation diagnostics."""

from collections.abc import Callable, Iterator, Mapping
import math
from typing import Any

from jsonschema import Draft202012Validator, ValidationError, validators
from jsonschema.protocols import Validator

from .errors import DocumentError, fail


def pointer_part(value: Any) -> str:
    return str(value).replace("~", "~0").replace("/", "~1")


def finite_json(value: Any, path: str = "") -> None:
    if value is None or type(value) in {str, bool, int}:
        return
    if type(value) is float and math.isfinite(value):
        return
    if type(value) is list:
        # Successful numeric rows need no per-item pointer. If a value is
        # invalid, the ordinary traversal still locates the first bad field.
        if (
            value
            and type(value[0]) in (int, float)
            and all(
                item is None or type(item) is int or (type(item) is float and math.isfinite(item))
                for item in value
            )
        ):
            return
        for index, item in enumerate(value):
            finite_json(item, f"{path}/{index}")
        return
    if type(value) is dict and all(type(key) is str for key in value):
        for key, item in value.items():
            finite_json(item, f"{path}/{pointer_part(key)}")
        return
    fail(
        "document_invalid_json",
        "Use finite JSON values without implicit coercion.",
        path or "/",
        "finite_json",
    )


def validate_wire(value: Any, schema: dict[str, Any], *, code: str) -> None:
    finite_json(value)
    validate_schema(value, schema, code=code)


_DRAFT_ITEMS = Draft202012Validator.VALIDATORS["items"]


def _numeric_items(
    validator: Validator, item_schema: object, value: object, schema: Mapping[str, Any]
) -> Iterator[ValidationError]:
    # Only these complete item schemas can use the shortcut. Let the Draft
    # implementation handle all other schemas and report every failing item.
    if type(value) is list and not schema.get("prefixItems"):
        if item_schema == {"type": ["number", "null"]} and all(
            item is None or type(item) is float or type(item) is int for item in value
        ):
            return
        if item_schema == {"type": "integer", "minimum": 0} and all(
            type(item) is int and item >= 0 for item in value
        ):
            return
    yield from _DRAFT_ITEMS(validator, item_schema, value, schema)


_Keyword = Callable[[Validator, object, object, Mapping[str, Any]], Iterator[ValidationError]]
_extend_validator: Callable[[type[Validator], Mapping[str, _Keyword]], type[Validator]] = (
    validators.extend
)
_DocumentValidator = _extend_validator(Draft202012Validator, {"items": _numeric_items})


def _issues(errors):
    """Limit tagged oneOf errors to the selected alternative."""
    for error in errors:
        if error.validator == "oneOf" and isinstance(error.instance, dict):
            matches = [
                i
                for i, branch in enumerate(error.validator_value)
                if any(
                    "const" in field and error.instance.get(key) == field["const"]
                    for key, field in branch.get("properties", {}).items()
                )
            ]
            if len(matches) == 1:
                children = [e for e in error.context if e.schema_path[0] == matches[0]]
                if children:
                    yield from _issues(children)
                    continue
        yield error


def validate_schema(value: Any, schema: dict[str, Any], *, code: str) -> None:
    """Check structure after the caller has captured its finite JSON value."""
    issues: list[dict[str, Any]] = []
    for error in _issues(_DocumentValidator(schema).iter_errors(value)):
        issue: dict[str, Any] = {
            "path": "/" + "/".join(pointer_part(part) for part in error.absolute_path),
            "constraint": error.validator,
        }
        if (
            error.validator == "required"
            and isinstance(error.validator_value, list)
            and isinstance(error.instance, dict)
        ):
            issue["missing"] = [key for key in error.validator_value if key not in error.instance]
        elif (
            error.validator == "additionalProperties"
            and isinstance(error.instance, dict)
            and isinstance(error.schema, Mapping)
        ):
            allowed = error.schema.get("properties", {})
            issue.update(
                unsupported=sorted(set(error.instance) - set(allowed)), allowed=sorted(allowed)
            )
        elif error.validator in {
            "type",
            "const",
            "enum",
            "pattern",
            "minimum",
            "minItems",
            "maxItems",
        }:
            issue["expected"] = error.validator_value
        if issue not in issues:
            issues.append(issue)
        if len(issues) == 8:
            break
    if issues:
        raise DocumentError(code, issue_message(issues[0]), issues=issues)


def issue_message(issue):
    if "expected" in issue:
        return f"{issue['path']} requires {issue['expected']}."
    if "missing" in issue:
        return f"{issue['path']} requires {', '.join(issue['missing'])}."
    if "unsupported" in issue:
        return f"{issue['path']} accepts {', '.join(issue['allowed'])}."
    return "The document contract rejected these fields."
