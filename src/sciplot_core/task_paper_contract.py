"""Explicit ordered selection of exact saved figures across projects."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from sciplot_core.studio_core.annotation_schema import object_schema
from sciplot_core.plot_document.schema import IDENTIFIER, project_file_revision_schema
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.paths import is_standalone_project
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.delivery.paper_stem import group_paper_stem
from sciplot_core.task_contract import TaskControlError


ARCHIVE_PAPER = "sciplot_task_paper_archive_selection"
MANAGED_PAPER_SELECTION = "sciplot_task_paper_managed_selection"
PAPER_PAGE_TRIO = ("pdf", "tiff_300", "source_data")
ARCHIVE_PAPER_FORMATS = ("pdf", "tiff_300", "plotted_csv", "source_data", "editable_vsz")


def paper_request_schema() -> dict[str, Any]:
    return {"oneOf": [_paper_request_schema(current_group=False), archive_paper_request_schema()]}


def _archive_formats(eligible: tuple[str, ...]) -> dict[str, Any]:
    return {"type": "array", "minItems": 1, "uniqueItems": True, "items": {"enum": list(eligible)},
            "if": {"contains": {"const": "source_data"}}, "then": {"contains": {"const": "pdf"}}}


def review_paper_request_schema() -> dict[str, Any]:
    text = {"type": "string", "minLength": 1}
    common = {"label": {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"},
              "policy": {"enum": ["current", "exact"]}}
    formats = {**_archive_formats(PAPER_PAGE_TRIO), "contains": {"const": "pdf"}}
    page_token = object_schema({
        "project_id": IDENTIFIER, "generation": text, "page_id": IDENTIFIER,
        "revision": {"type": "integer", "minimum": 0},
        "member_sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
    }, ["project_id", "generation", "page_id", "revision", "member_sha256"])
    history = {"history_role":{"const":"superseded"}}
    figure = object_schema({**common,**history, "kind": {"const": "figure"}, "plot_id": IDENTIFIER,
        "expected_revision": project_file_revision_schema(), "formats": formats},
        [*common, "kind", "plot_id", "expected_revision", "formats"])
    prior_item = {"page_id": IDENTIFIER, "prior_label": common["label"]}
    named_item = {"issue_id": common["label"], **prior_item}
    reuse_from = {"oneOf": [object_schema(prior_item, list(prior_item)),
                            object_schema(named_item, list(named_item))]}
    issue = {"paper_dir": text, "review_id": page_token["properties"]["member_sha256"]}
    reuse_issue = object_schema(issue, list(issue))
    relocated_issue = {**issue, "delivery_dir": text}
    reuse_issues = {"type": "object", "propertyNames": common["label"], "minProperties": 1, "maxProperties": 32,
                    "additionalProperties": object_schema(relocated_issue, list(relocated_issue))}
    page = object_schema({**common,**history, "kind": {"const": "page"}, "expected_page": page_token,
                          "formats": formats,"reuse_from":reuse_from},
        [*common, "kind", "expected_page", "formats"])
    placed_item = {**named_item, "panel_id": IDENTIFIER}
    panel = object_schema({**common, **history, "kind": {"const": "panel"}, "expected_page": page_token,
                           "panel_id": IDENTIFIER, "formats": formats,
                           "reuse_from": object_schema(placed_item, list(placed_item))},
                          [*common, "kind", "expected_page", "panel_id", "formats"])
    request = object_schema({
        "version": {"type": "integer", "const": 1}, "mode": {"const": "review"},
        "title": {"type": "string", "minLength": 1, "maxLength": 200},
        "project_file": text, "expected_project_id": IDENTIFIER, "out": text,
        "reuse_issue": reuse_issue, "reuse_issues": reuse_issues,
        "quality_review": {"const": True}, "minimum_raster_ppi": {"type": "number", "exclusiveMinimum": 0},
        "quality_resume": object_schema({"paper_dir": text, "quality_id": issue["review_id"]}, ["paper_dir", "quality_id"]),
        "recovery_key":{"type":"string","pattern":"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"},
        "items": {"type": "array", "minItems": 1, "maxItems": 32, "items": {"oneOf": [page, figure, panel]}},
    }, ["version", "mode", "title", "project_file", "expected_project_id", "out", "items"])
    return {**request, "not": {"required": ["reuse_issue", "reuse_issues"]}}


def archive_paper_request_schema() -> dict[str, Any]:
    return {"oneOf": [_legacy_archive_paper_schema(), review_paper_request_schema()]}


def _legacy_archive_paper_schema() -> dict[str, Any]:
    label = {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"}
    path = {"type": "string", "minLength": 1}
    return object_schema({
        "version": {"type": "integer", "const": 1},
        "title": {"type": "string", "minLength": 1, "maxLength": 200},
        "project_file": path, "expected_project_id": IDENTIFIER, "out": path,
        "items": {"type": "array", "minItems": 1, "maxItems": 32, "items": object_schema({
            "plot_id": IDENTIFIER, "label": label, "expected_revision": project_file_revision_schema(),
            "formats": _archive_formats(ARCHIVE_PAPER_FORMATS),
        }, ["plot_id", "label", "expected_revision", "formats"])},
    }, ["version", "title", "project_file", "expected_project_id", "out", "items"])


def _normalize_prior_issue_scope(request: dict[str, Any], base: Path) -> None:
    adoptions = [item for item in request["items"] if "reuse_from" in item]
    named = request.get("reuse_issues")
    legacy = request.get("reuse_issue")
    if bool(adoptions) != bool(named or legacy):
        raise TaskControlError("paper_prior_issue_scope", "Select the exact prior issue together with its explicit carried-forward items.")
    if not adoptions:
        return
    if named is None:
        if any("issue_id" in item["reuse_from"] for item in adoptions):
            raise TaskControlError("paper_prior_issue_scope", "Use reuse_issues for selected named issue IDs.")
        locations = [request["reuse_issue"]]
    else:
        requested = {item["reuse_from"].get("issue_id") for item in adoptions}
        if requested != set(named):
            raise TaskControlError("paper_prior_issue_scope", "Declare exactly the prior issue IDs selected by the ordered items.")
        request["reuse_issues"] = {key: named[key] for key in sorted(named)}
        locations = list(request["reuse_issues"].values())
    for item in adoptions:
        chosen = item["reuse_from"]
        if (chosen["page_id"] != item["expected_page"]["page_id"]
                or chosen.get("panel_id") != item.get("panel_id")):
            raise TaskControlError("paper_prior_issue_scope",
                                   "Carry forward the same exact page or panel ID and its explicitly requested, already issued formats.")
        if named is None and set(item["formats"]) != set(PAPER_PAGE_TRIO):
            raise TaskControlError("paper_prior_issue_scope",
                                   "Use named reuse_issues to carry forward only selected issued formats.")
    for location in locations:
        for key in ("paper_dir", "delivery_dir"):
            if key in location:
                path = Path(location[key]).expanduser()
                location[key] = str(canonical_path(path if path.is_absolute() else base / path))


def normalize_archive_paper_request(value: object, *, base_dir: Path | None = None) -> dict[str, Any]:
    request = _validated_request(value, archive_paper_request_schema())
    base = base_dir or Path.cwd()
    for key in ("project_file", "out"):
        path = Path(request[key]).expanduser()
        request[key] = str(canonical_path(path if path.is_absolute() else base / path))
    _normalize_prior_issue_scope(request, base)
    if resume := request.get("quality_resume"):
        path = Path(resume["paper_dir"]).expanduser()
        resume["paper_dir"] = str(canonical_path(path if path.is_absolute() else base / path))
    if any(key in request for key in ("quality_review", "quality_resume", "minimum_raster_ppi")) and (
        "reuse_issue" in request or "reuse_issues" in request or any("reuse_from" in item for item in request["items"])
    ):
        raise TaskControlError("invalid_paper_request", "Review physical quality on native material, not previously issued reuse.")
    if not is_standalone_project(Path(request["project_file"])):
        raise TaskControlError("invalid_paper_request", "Select a standalone .sciplot for archive paper delivery.")
    labels = [item["label"].casefold() for item in request["items"]]
    if len(labels) != len(set(labels)):
        raise TaskControlError("duplicate_paper_label", "Paper labels must be unique, including case.")
    seen = set()
    for item in request["items"]:
        if "history_role" in item and item.get("policy")!="exact":
            raise TaskControlError("paper_superseded_current","Only an explicitly historical exhibit can be labeled superseded.")
        identity: tuple[str, str, int, str, str | None] | tuple[str, RevisionToken | str]
        if item.get("kind") in {"page", "panel"}:
            token = item["expected_page"]
            if token["project_id"] != request["expected_project_id"]:
                raise TaskControlError("paper_selection_changed", "Use a saved page in the selected project.")
            identity = (item["kind"], token["page_id"], token["revision"], token["member_sha256"], item.get("panel_id"))
        else:
            try:
                token = RevisionToken.from_payload(item["expected_revision"])
            except ValueError as exc:
                raise TaskControlError("invalid_paper_request", str(exc)) from exc
            if token.plot_id != item["plot_id"]:
                raise TaskControlError("paper_selection_changed", "Use each selected plot's own exact revision token.")
            identity = ("figure", token) if request.get("mode") == "review" else ("figure", item["plot_id"])
        if identity in seen:
            raise TaskControlError("duplicate_paper_figure", "Select each exact figure, layout, or panel occurrence once.")
        seen.add(identity)
    return request


def _paper_request_schema(*, current_group: bool, stored_group: bool = False) -> dict[str, Any]:
    text = {"type": "string", "minLength": 1, "maxLength": 200}
    digest = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    fields = (["document_sha256", "spec_sha256"] if current_group else
              ["request_sha256", "document_sha256", "spec_sha256", "source_sha256"])
    version = object_schema(dict.fromkeys(fields, digest), fields)
    group_labels = current_group or stored_group
    return object_schema({
        "version": {"type": "integer", "const": 1}, "title": text,
        "out": {"type": "string", "minLength": 1},
        "items": {"type": "array", "minItems": 1, "maxItems": 32, "items": object_schema({
            "project": {"type": "string", "minLength": 1}, "figure_id": text,
            "label": {"type": "string", "minLength": 1} if group_labels else {
                "type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$",
            },
            **({"group_item_id": text} if group_labels else {}),
            "expected_version": version,
        }, ["project", "figure_id", "label", "expected_version"] + (["group_item_id"] if group_labels else []))},
    }, ["version", "title", "out", "items"])


def _validated_request(value: object, schema: dict[str, Any]) -> dict[str, Any]:
    try:
        serialized = json.dumps(value, allow_nan=False, ensure_ascii=False)
        error = next(Draft202012Validator(schema).iter_errors(value), None)
        if error is not None:
            raise ValueError(f"{'/'.join(map(str, error.absolute_path))}: {error.message[:400]}")
    except (ValueError, TypeError) as exc:
        raise TaskControlError("invalid_paper_request", str(exc)) from exc
    return dict(json.loads(serialized))


def normalize_paper_request(value: object, *, base_dir: Path | None = None,
                            current_group: bool = False, stored_group: bool = False) -> dict[str, Any]:
    request = _validated_request(value, _paper_request_schema(current_group=current_group, stored_group=stored_group))
    base = base_dir or Path.cwd()
    for entry in [request, *request["items"]]:
        key = "out" if entry is request else "project"
        path = Path(entry[key]).expanduser()
        entry[key] = str(canonical_path(path if path.is_absolute() else base / path))
    labels = [item["label"].casefold() for item in request["items"]]
    if not (current_group or stored_group) and len(labels) != len(set(labels)):
        raise TaskControlError("duplicate_paper_label", "Paper labels must be unique, including case.")
    identities = [(item["project"], item["figure_id"]) for item in request["items"]]
    if len(identities) != len(set(identities)):
        raise TaskControlError("duplicate_paper_figure", "Select each exact project figure once.")
    return dict(request)


def paper_stem(index: int, item: dict[str, Any]) -> str:
    """Order is the request array, never inferred from project or file names."""
    if "group_item_id" in item:
        return group_paper_stem(index, item["group_item_id"], item["figure_id"])
    role = "superseded_" if item.get("history_role")=="superseded" else ""
    return f"{index:03d}_{role}{item['label']}"


def archive_paper_artifact_name(stem: str, format: str, original_name: str = "") -> str:
    """Publish one exact staged artifact using the selected paper stem."""
    if format == "plotted_csv" and original_name:
        return f"{stem}_data_{original_name}"
    return stem + {"pdf": ".pdf", "tiff_300": "_300dpi.tiff", "source_data": "_Source Data.csv", "editable_vsz": ".vsz"}[format]


def require_paper_review_id(state: dict[str, Any], review_id: str) -> None:
    if (state["request"].get("mode") != "review" or state.get("review_id") != review_id
            or canonical_json_sha256([state["request"], state.get("publication")]) != review_id):
        raise TaskControlError("paper_review_changed", "Use this paper checkpoint's exact review ID.")
