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
from sciplot_core.delivery.paper_stem import group_paper_stem
from sciplot_core.task_contract import TaskControlError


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
    reuse_from = object_schema({"page_id":IDENTIFIER,"prior_label":common["label"]},["page_id","prior_label"])
    reuse_issue = object_schema({"paper_dir":text,"review_id":page_token["properties"]["member_sha256"]},
                                ["paper_dir","review_id"])
    page = object_schema({**common,**history, "kind": {"const": "page"}, "expected_page": page_token,
                          "formats": formats,"reuse_from":reuse_from},
        [*common, "kind", "expected_page", "formats"])
    panel = object_schema({**common, **history, "kind": {"const": "panel"}, "expected_page": page_token,
                           "panel_id": IDENTIFIER, "formats": formats},
                          [*common, "kind", "expected_page", "panel_id", "formats"])
    return object_schema({
        "version": {"type": "integer", "const": 1}, "mode": {"const": "review"},
        "title": {"type": "string", "minLength": 1, "maxLength": 200},
        "project_file": text, "expected_project_id": IDENTIFIER, "out": text,"reuse_issue":reuse_issue,
        "recovery_key":{"type":"string","pattern":"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"},
        "items": {"type": "array", "minItems": 1, "maxItems": 32, "items": {"oneOf": [page, figure, panel]}},
    }, ["version", "mode", "title", "project_file", "expected_project_id", "out", "items"])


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


def normalize_archive_paper_request(value: object, *, base_dir: Path | None = None) -> dict[str, Any]:
    request = _validated_request(value, archive_paper_request_schema())
    base = base_dir or Path.cwd()
    for key in ("project_file", "out"):
        path = Path(request[key]).expanduser()
        request[key] = str(canonical_path(path if path.is_absolute() else base / path))
    adoptions = [item for item in request["items"] if "reuse_from" in item]
    if bool(adoptions)!=("reuse_issue" in request):
        raise TaskControlError("paper_prior_issue_scope", "Select the exact prior issue together with its explicit carried-forward pages.")
    if adoptions:
        origin = request["reuse_issue"]
        path = Path(origin["paper_dir"]).expanduser()
        origin["paper_dir"] = str(canonical_path(path if path.is_absolute() else base / path))
        for item in adoptions:
            if (item["reuse_from"]["page_id"]!=item["expected_page"]["page_id"]
                    or set(item["formats"])!=set(PAPER_PAGE_TRIO)):
                raise TaskControlError("paper_prior_issue_scope", "Carry forward the same exact page ID and its complete PDF, TIFF, and Source Data.")
    if not is_standalone_project(Path(request["project_file"])):
        raise TaskControlError("invalid_paper_request", "Select a standalone .sciplot for archive paper delivery.")
    labels = [item["label"].casefold() for item in request["items"]]
    if len(labels) != len(set(labels)):
        raise TaskControlError("duplicate_paper_label", "Paper labels must be unique, including case.")
    seen = set()
    for item in request["items"]:
        if "history_role" in item and item.get("policy")!="exact":
            raise TaskControlError("paper_superseded_current","Only an explicitly historical exhibit can be labeled superseded.")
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
