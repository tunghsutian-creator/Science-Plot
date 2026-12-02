"""Exact task-to-Managed binding for original stress-relaxation observations."""

from math import isfinite
from typing import Any

from .errors import fail
from .schema import DIGEST, closed
from .validation import validate_wire

RULE = "stress_relaxation"
EVIDENCE = "stress_relaxation_evidence"
TEXT = {"type": "string", "minLength": 1}
NORMALIZATION = closed({"mode": {"const": "first_reaches_strain"}, "target": {"type": "number"},
    "unit": {"enum": ["%", "fraction"]}, "interval": {"type": "integer", "minimum": 1},
    "result": {"type": "integer", "minimum": 1}}, ["mode", "target", "unit", "interval"])
SERIES = closed({"index": {"type": "integer", "minimum": 0}, "sample": TEXT})


def relaxation_spec_schema() -> dict[str, Any]:
    return closed({"expected_source_sha256": DIGEST, "xscale": {"enum": ["linear", "log"]},
        "series": {"type": "array", "minItems": 1, "maxItems": 32, "items": SERIES},
        "normalization": NORMALIZATION, "include_original": {"const": True,
            "description": "The complete original is stored once, including unselected rows and columns. Source Data delivers only selected observations."}},
        ["expected_source_sha256", "xscale", "series", "include_original"])


def check_selection(spec: dict[str, Any]) -> None:
    normalization = spec.get("normalization")
    if normalization is not None:
        try:
            valid = isfinite(normalization["target"]) and normalization["target"] != 0
        except OverflowError:
            valid = False
        if not valid:
            fail("stress_relaxation_selection_invalid", "The strain target must be finite and nonzero.",
                 "/normalization/target", "finite_nonzero_strain")
    members = spec["series"]
    if len({item["index"] for item in members}) != len(members) or any(not item["sample"].strip() for item in members):
        fail("stress_relaxation_selection_invalid", "Select distinct original series indices and their exact sample names.",
             "/series", "physical_series_selection")


def layer_id(index: int) -> str:
    return f"layer:relaxation:{index}"


def dataset_id(index: int) -> str:
    return f"dataset:relaxation:{index}"


def slot(item: dict[str, Any]) -> dict[str, Any]:
    index = item["index"]
    return {"series_id": layer_id(index), "sample": item["sample"],
            **{axis: {"source_id": dataset_id(index), "column": axis} for axis in ("x", "y")},
            "x_unit": "s", "y_unit": ""}


def validate_relaxation_binding(binding: dict[str, Any]) -> dict[str, Any] | None:
    if RULE not in binding["provenance"]:
        return None
    spec = binding["provenance"][RULE]
    validate_wire(spec, relaxation_spec_schema(), code="stress_relaxation_selection_invalid")
    assert isinstance(spec, dict)
    check_selection(spec)
    sources = binding["data_sources"]
    if (binding["template_id"] != RULE or len(sources) != 1 or binding["transforms"]
            or sources[0]["sha256"] != spec["expected_source_sha256"]
            or set(sources[0]) != {"source_id", "path", "sha256"}
            or binding["slots"] != {layer_id(item["index"]): slot(item) for item in spec["series"]}):
        fail("stress_relaxation_selection_invalid", "Bind the selected measured series to one exact original.",
             "/provenance/stress_relaxation", "immutable_original")
    return spec
