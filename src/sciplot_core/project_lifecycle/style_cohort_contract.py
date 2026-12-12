"""Closed public request and approval seal for one reviewed scientific cohort."""

from typing import Any

from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed, project_file_revision_schema
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_engine.contracts import native_review_schema

from .context import digest
from .errors import EngineError

STYLES = frozenset({"style.line.color", "style.line.width_pt", "style.point.color", "style.point.marker"})
CODE = "project_file_style_cohort_invalid"


def request_schema() -> dict[str, Any]:
    exact = project_file_revision_schema()
    pair = closed({"donor_layer_id": IDENTIFIER, "target_layer_id": IDENTIFIER})
    target = closed({"revision_token": exact, "unmatched": {"enum": ["reject", "skip"]},
                     "pairs": {"type": "array", "minItems": 1, "uniqueItems": True, "items": pair}},
                    ["revision_token", "unmatched"])
    donor = closed({"layer_id": IDENTIFIER, "role": {"type": "string", "minLength": 1, "maxLength": 120}})
    base: dict[str, dict[str, Any]] = {"expected_project_id": IDENTIFIER,
            "expected_generation": {"type": "string", "pattern": "^(?:[0-9a-f]{32}|[0-9a-f]{64})$"},
            "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
            "donor_revision": exact, "recipe_sha256": DIGEST,
            "targets": {"type": "array", "minItems": 1, "maxItems": 12, "uniqueItems": True, "items": target},
            "donor_selection": {"type": "array", "minItems": 1, "uniqueItems": True, "items": donor},
            "saved_donor": {"type": "boolean"}}
    required = [key for key in base if key not in {"donor_selection", "saved_donor"}]
    proof = native_review_schema()
    proof["properties"]["png_sha256"] = DIGEST
    proof["required"].append("png_sha256")
    review = closed({"plot_id": IDENTIFIER, "proposal_sha256": DIGEST, "before": proof, "after": proof})
    decided = {"plan_id": DIGEST, "review": {"type": "array", "minItems": 1, "maxItems": 12, "uniqueItems": True,
                                            "items": review}}
    # Older completed cohorts keep their exact replay/lookup request. An
    # unfinished older approval lacks custody and requires a new review.
    from sciplot_core.plot_engine.categorical_intent import categorical_edit_schema

    categorical = closed({"property": {"const": "categorical.display"}, "target_id": {"const": "figure:main"},
                          "value": categorical_edit_schema()})
    literal_target = closed({"revision_token": exact, "edits": {"type": "array", "minItems": 1,
                                                                 "maxItems": 1, "items": categorical}})
    common = {key: base[key] for key in ("expected_project_id", "expected_generation", "idempotency_key")}
    literal = {**common, "targets": {**base["targets"], "items": literal_target}}
    shapes = [(base, required), (literal, list(literal))]
    approved = {"oneOf": [closed({"mode": {"const": "apply"}, **fields, **decided, "review_id": DIGEST},
                                 ["mode", *needed, *decided]) for fields, needed in shapes]}
    return {"oneOf": [
        *(closed({"mode": {"const": "plan"}, **fields}, ["mode", *needed]) for fields, needed in shapes),
        approved,
        closed({"mode": {"enum": ["lookup", "cancel"]}, "approval": approved}),
        closed({"mode": {"const": "preview"}, "approval": approved, "plot_id": IDENTIFIER}),
    ]}


def validate_request(request: dict[str, Any]) -> dict[str, Any]:
    validate_wire(request, request_schema(), code=CODE)
    chosen: dict[str, Any] = request.get("approval", request)
    ids = [item["revision_token"]["plot_id"] for item in chosen["targets"]]
    if len(ids) != len(set(ids)) or chosen.get("donor_revision", {}).get("plot_id") in ids:
        raise EngineError(CODE, "Choose each target once and keep the donor separate from the edited figures.")
    if chosen["mode"] == "apply" and approval_digest(chosen) != chosen["plan_id"]:
        raise EngineError("project_file_style_cohort_approval_changed", "Use the entire approved request without changing its entries.")
    return chosen


def approval_digest(request: dict[str, Any]) -> str:
    return digest(["project-file-style-cohort-v1", {key: value for key, value in request.items() if key != "plan_id"}])
