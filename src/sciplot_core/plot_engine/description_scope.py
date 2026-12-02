"""Closed, optional read projections for a managed plot description."""

import re
from typing import Any

from sciplot_core.project_lifecycle.contracts import AuthorityMode, RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
CURVE_TRACE_MAX_POINTS = 100
RELAXATION_SCOPE = "stress_relaxation"
RELAXATION_OBSERVATION_FIELDS = ("expected_project_id", "expected_generation")
REVISION_OBSERVATION_FIELDS = ("expected_project_id", "expected_revision")


def edit_target_summary(objects: dict[str, Any], property_names: dict[str, list[str]],
                        source_labels: dict[str, str]) -> dict[str, Any]:
    """Expose stable IDs and display labels without including source or artifact paths."""
    return {target: {"kind": objects[target]["kind"] if target in objects else "source",
                     "label": objects[target]["label"] if target in objects else source_labels[target],
                     "properties": properties} for target, properties in property_names.items()}


def selector_issues(value: Any, *, path: str = "/description",
                    allow_curve_trace: bool = False) -> list[dict[str, Any]]:
    """Return wire-style issues without assuming a particular transport."""
    if not isinstance(value, dict):
        return [{"path": path, "constraint": "object"}]
    scope = value.get("scope")
    scopes = ["summary", "edit", "curve_trace", RELAXATION_SCOPE] if allow_curve_trace else ["summary", "edit"]
    if scope not in scopes:
        return [{"path": path + "/scope", "constraint": "enum", "allowed": scopes}]
    required = {"scope"} if scope == "summary" else {"scope", "target"}
    if scope == "edit":
        required.add("property")
    if scope == RELAXATION_SCOPE:
        required.update(RELAXATION_OBSERVATION_FIELDS)
    pinned = allow_curve_trace and scope in {"summary", "curve_trace"} and any(
        field in value for field in REVISION_OBSERVATION_FIELDS
    )
    if pinned:
        required.update(REVISION_OBSERVATION_FIELDS)
    allowed = required | {"point_start", "point_end"} if scope == "curve_trace" else required
    issues: list[dict[str, Any]] = []
    if required - value.keys():
        issues.append({"path": path, "constraint": "required", "missing": sorted(required - value.keys())})
    if value.keys() - allowed:
        issues.append({"path": path, "constraint": "additionalProperties", "allowed": sorted(allowed)})
    if scope != "summary" and "target" in value and (not isinstance(value["target"], str) or
                                                     _IDENTIFIER.fullmatch(value["target"]) is None):
        issues.append({"path": path + "/target", "constraint": "stable_target_id"})

    if scope == RELAXATION_SCOPE or pinned:
        identity_fields = RELAXATION_OBSERVATION_FIELDS if scope == RELAXATION_SCOPE else ("expected_project_id",)
        for field in identity_fields:
            if field in value and (not isinstance(value[field], str) or _IDENTIFIER.fullmatch(value[field]) is None):
                issues.append({"path": path + "/" + field, "constraint": "saved_archive_identity"})
    if pinned and "expected_revision" in value:
        try:
            if RevisionToken.from_payload(value["expected_revision"]).authority != AuthorityMode.MANAGED:
                raise ValueError("Expected Managed authority.")
        except (AttributeError, KeyError, TypeError, ValueError):
            issues.append({"path": path + "/expected_revision", "constraint": "exact_managed_revision_token"})
    if scope == "edit" and "property" in value and (not isinstance(value["property"], str) or
                                                   not 0 < len(value["property"]) <= 128 or not value["property"].strip()):
        issues.append({"path": path + "/property", "constraint": "nonempty_property_name"})
    if scope == "curve_trace" and {"point_start", "point_end"} & value.keys():
        start, end = value.get("point_start"), value.get("point_end")
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= start + CURVE_TRACE_MAX_POINTS:
            issues.append({"path": path, "constraint": "bounded_half_open_point_range", "maximum_count": CURVE_TRACE_MAX_POINTS})
    return issues


def require_selector(value: dict[str, Any] | None, *, allow_curve_trace: bool = False) -> dict[str, Any] | None:
    if value is None:
        return None
    issues = selector_issues(value, allow_curve_trace=allow_curve_trace)
    if issues:
        message = "Use description scope summary, or edit with an exact target and property."
        if allow_curve_trace:
            message += (" For .sciplot: curve_trace reads original observations; stress_relaxation reads one "
                        "exact layer with its observed project ID and generation. Summary and curve_trace accept "
                        "the project ID paired with an exact Managed revision token.")
        error = EngineError("invalid_description_selector", message,
                            action="correct_description_selector")
        error.issues = issues
        raise error
    return value
