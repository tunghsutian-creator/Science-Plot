"""Closed, optional read projections for a managed plot description."""

import re
from typing import Any

from sciplot_core.plot_ir.observed_extrema import POLARITIES, PeakInputError, peak_bounds
from sciplot_core.project_lifecycle.contracts import AuthorityMode, RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
CURVE_TRACE_MAX_POINTS = 100
RELAXATION_SCOPE = "stress_relaxation"
OBSERVED_PEAKS_SCOPE = "observed_peaks"
FREQUENCY_TERMINAL_SCOPE = "frequency_terminal"
GROUPED_REPLICATES_SCOPE = "grouped_replicates"
SCALAR_CELLS_SCOPE = "scalar_cells"
SCALAR_CELL_MAX_COUNT = 100
MARK_EVIDENCE_SCOPE = "mark_evidence"
HISTORY_SCOPE = "history"
ARCHIVE_OPEN_SCOPES = ("summary", "curve_trace", RELAXATION_SCOPE, OBSERVED_PEAKS_SCOPE,
                       FREQUENCY_TERMINAL_SCOPE, GROUPED_REPLICATES_SCOPE, SCALAR_CELLS_SCOPE, MARK_EVIDENCE_SCOPE, HISTORY_SCOPE)
RELAXATION_OBSERVATION_FIELDS = ("expected_project_id", "expected_generation")
REVISION_OBSERVATION_FIELDS = ("expected_project_id", "expected_revision")


def edit_target_summary(objects: dict[str, Any], property_names: dict[str, list[str]],
                        source_labels: dict[str, str]) -> dict[str, Any]:
    """Expose stable IDs and display labels without including source or artifact paths."""
    return {target: {"kind": objects[target]["kind"] if target in objects else "source",
                     "label": objects[target]["label"] if target in objects else source_labels[target],
                     "properties": properties} for target, properties in property_names.items()}


def scalar_cell_window(value: Any) -> tuple[int, int, int, int]:
    fields = ("row_start", "row_end", "column_start", "column_end")
    if not isinstance(value, dict) or set(value) != set(fields) or any(type(value[key]) is not int for key in fields):
        raise ValueError("Choose both integer bounds for the row and column ranges.")
    row_start, row_end, column_start, column_end = (value[key] for key in fields)
    if (not (0 <= row_start < row_end and 0 <= column_start < column_end)
            or (row_end - row_start) * (column_end - column_start) > SCALAR_CELL_MAX_COUNT):
        raise ValueError("Choose a nonempty half-open window of at most 100 cells.")
    return row_start, row_end, column_start, column_end


def _mark_panel_schema() -> dict[str, Any]:
    from sciplot_core.plot_document.schema import IDENTIFIER, closed
    from sciplot_core.panel_assembly.schema import saved_page_token_schema

    return closed({"expected_page": saved_page_token_schema(), "panel_id": IDENTIFIER})


def mark_locator_schema() -> dict[str, Any]:
    from sciplot_core.plot_document.schema import IDENTIFIER, closed, mark_reference_schema, project_file_revision_schema

    required = {"project_id": IDENTIFIER, "revision_token": project_file_revision_schema(),
                "policy": {"enum": ["current", "exact"]}, "reference": mark_reference_schema()}
    return {**closed(required), "properties": {**required, "panel": _mark_panel_schema()}}


def history_scope_schema() -> dict[str, Any]:
    from sciplot_core.plot_document.schema import closed, project_file_edit_guards_schema

    fields = {"scope": {"const": HISTORY_SCOPE}, **project_file_edit_guards_schema()}
    return closed({**fields, "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                   "before_revision": {"type": "integer", "minimum": 0}}, list(fields))


def selector_issues(value: Any, *, path: str = "/description",
                    allow_curve_trace: bool = False) -> list[dict[str, Any]]:
    """Return wire-style issues without assuming a particular transport."""
    if not isinstance(value, dict):
        return [{"path": path, "constraint": "object"}]
    scope = value.get("scope")
    scopes = [*ARCHIVE_OPEN_SCOPES, "edit"] if allow_curve_trace else ["summary", "edit"]
    if scope not in scopes:
        return [{"path": path + "/scope", "constraint": "enum", "allowed": scopes}]
    if scope == HISTORY_SCOPE:
        from jsonschema import Draft202012Validator

        return [{"path": path + "".join(f"/{part}" for part in error.absolute_path), "constraint": error.validator}
                for error in Draft202012Validator(history_scope_schema()).iter_errors(value)]
    if scope == MARK_EVIDENCE_SCOPE:
        if set(value) != {"scope", "mark_locator"}:
            return [{"path": path, "constraint": "mark_evidence_requires_only_native_mark_locator"}]
        locator = value["mark_locator"]
        mark_path = path + "/mark_locator"
        keys = {"project_id", "revision_token", "policy", "reference"}
        if (not isinstance(locator, dict) or not keys <= locator.keys() <= keys | {"panel"}
                or not isinstance(locator["project_id"], str) or _IDENTIFIER.fullmatch(locator["project_id"]) is None
                or locator["policy"] not in ("current", "exact") or not isinstance(locator["reference"], dict)):
            return [{"path": mark_path, "constraint": "exact_saved_mark_locator"}]
        try:
            if RevisionToken.from_payload(locator["revision_token"]).authority != AuthorityMode.MANAGED:
                raise ValueError("Expected Managed authority.")
        except (AttributeError, KeyError, TypeError, ValueError):
            return [{"path": mark_path + "/revision_token", "constraint": "exact_managed_revision_token"}]
        if "panel" in locator:
            from jsonschema import Draft202012Validator

            if (not Draft202012Validator(_mark_panel_schema()).is_valid(locator["panel"])
                    or locator["panel"]["expected_page"]["project_id"] != locator["project_id"]):
                return [{"path": mark_path + "/panel", "constraint": "exact_page_and_panel_of_selected_project"}]
        return []
    required = {"scope"} if scope == "summary" else {"scope", "target"}
    if scope == "edit":
        required.add("property")
    if scope == RELAXATION_SCOPE:
        required.update(RELAXATION_OBSERVATION_FIELDS)
    peaks = scope == OBSERVED_PEAKS_SCOPE
    if peaks:
        required.update(("window", "polarity"))
    pinned = scope in {OBSERVED_PEAKS_SCOPE, FREQUENCY_TERMINAL_SCOPE, GROUPED_REPLICATES_SCOPE, SCALAR_CELLS_SCOPE} or (allow_curve_trace and scope in {"summary", "curve_trace"} and any(
        field in value for field in REVISION_OBSERVATION_FIELDS
    ))
    if pinned:
        required.update(REVISION_OBSERVATION_FIELDS)
    point_range = scope in {"curve_trace", GROUPED_REPLICATES_SCOPE}
    allowed = required | {"point_start", "point_end"} if point_range else required
    if scope == SCALAR_CELLS_SCOPE:
        allowed = required | {"cell_window"}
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
    if point_range and {"point_start", "point_end"} & value.keys():
        start, end = value.get("point_start"), value.get("point_end")
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= start + CURVE_TRACE_MAX_POINTS:
            issues.append({"path": path, "constraint": "bounded_half_open_point_range", "maximum_count": CURVE_TRACE_MAX_POINTS})
    if peaks and "polarity" in value and value["polarity"] not in POLARITIES:
        issues.append({"path": path + "/polarity", "constraint": "enum", "allowed": POLARITIES})
    if peaks and "window" in value:
        try:
            peak_bounds(value["window"], "maximum")
        except PeakInputError:
            issues.append({"path": path + "/window", "constraint": "finite_increasing_bounds_with_unit"})
    if scope == SCALAR_CELLS_SCOPE and "cell_window" in value:
        try:
            scalar_cell_window(value["cell_window"])
        except ValueError:
            issues.append({"path": path + "/cell_window", "constraint": "bounded_half_open_cell_window",
                           "maximum_count": SCALAR_CELL_MAX_COUNT})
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
                        "the project ID paired with an exact Managed revision token. Observed peaks require "
                        "both pins, an exact layer, a finite window with unit, and maximum or minimum. Frequency "
                        "terminal and grouped_replicates require both pins and an exact target layer. "
                        "Scalar cells require both pins and an exact mark. Mark evidence requires only the saved native mark locator. "
                        "History requires the existing project ID and exact current revision; limit at most 20.")
        error = EngineError("invalid_description_selector", message,
                            action="correct_description_selector")
        error.issues = issues
        raise error
    return value
