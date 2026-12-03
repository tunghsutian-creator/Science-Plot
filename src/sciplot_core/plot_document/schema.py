"""Closed, versioned wire contracts for documents and semantic patches."""

from copy import deepcopy
from typing import Any


def closed(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": deepcopy(properties),
            "required": list(properties) if required is None else list(required),
            "additionalProperties": False}


IDENTIFIER = {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$"}
# Scientific rule IDs supported by the editable single-file project format.
PROJECT_FILE_RULES = ("ordinary_xy", "rheology_frequency_sweep", "dsc_curve", "ftir_spectrum")
DIGEST = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
RISKS = ["presentation", "review", "scientific"]
KINDS = ["series", "title", "axis", "legend", "annotation", "figure", "view", "layer", "mark", "scale"]


MARK_POSITION_FIELDS = {"curve": ("index",), "replicate": (), "scalar": ("row", "column")}


def mark_reference_schema() -> dict[str, Any]:
    """Closed pointer locator, independent of manuscript and scientific readers."""
    return {"oneOf": [closed({"family": {"const": family},
                              **{key: IDENTIFIER for key in ("view_id", "layer_id", "mark_id")},
                              **{key: {"type": "integer", "minimum": 0} for key in positions}})
                      for family, positions in MARK_POSITION_FIELDS.items()]}


def document_schema() -> dict[str, Any]:
    capability = closed({
        "type": {"enum": ["physical_size", "color", "boolean", "string", "number", "number_pair", "enum"]},
        "risk": {"enum": RISKS}, "enum": {"type": "array", "minItems": 1, "uniqueItems": True},
        "nullable": {"type": "boolean"},
        "min_length": {"type": "integer", "minimum": 0, "maximum": 4096},
        "max_length": {"type": "integer", "minimum": 0, "maximum": 4096},
        "non_blank": {"type": "boolean"},
        "direction": {"enum": ["ascending", "descending"]},
        "coordinate_mode": {"enum": ["relative", "axes"]},
        "units": closed({"x": {"type": "string"}, "y": {"type": "string"}}),
    }, ["type", "risk"])
    obj = closed({
        "kind": {"enum": KINDS}, "label": {"type": "string", "maxLength": 4096},
        "properties": {"type": "object"},
        "capabilities": {"type": "object", "additionalProperties": capability},
        "scientific_role": {"type": "string", "minLength": 1, "maxLength": 128},
    }, ["kind", "label", "properties", "capabilities"])
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **closed({
        "kind": {"const": "sciplot_document"}, "schema_version": {"const": 1},
        "plot_id": IDENTIFIER, "revision": {"type": "integer", "minimum": 0},
        "plot_type": {"enum": ["LegacyPlot", "ManagedPlot"]},
        "scientific": closed({
            "data_sources": {"type": "array", "items": {"type": "object"}},
            "transforms": {"type": "array", "items": {"type": "object"}},
            "mappings": {"type": "object"}, "guards": {"type": "object"},
            "provenance": {"type": "object"},
        }),
        "presentation": closed({
            "objects": {"type": "object", "propertyNames": IDENTIFIER, "additionalProperties": obj},
            "layout": {"type": "object"}, "theme": {"type": "object"},
            "export_configuration": {"type": "object"},
        }),
        "coverage": closed({"mode": {"enum": ["managed", "legacy_shadow", "opaque"]},
                            "limitations": {"type": "array", "items": {"type": "string"}}}),
        "backend": {"type": "object"}, "scientific_hash": DIGEST, "presentation_hash": DIGEST,
    }, ["kind", "schema_version", "plot_id", "revision", "scientific", "presentation", "coverage"])}


def patch_schema() -> dict[str, Any]:
    change = closed({"op": {"const": "set"},
                     "target": {"type": "array", "minItems": 1, "maxItems": 1000,
                                "uniqueItems": True, "items": IDENTIFIER},
                     "property": {"type": "string", "minLength": 1, "maxLength": 128}, "value": {}})
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **closed({
        "plot_id": IDENTIFIER, "base_revision": {"type": "integer", "minimum": 0},
        "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
        "intent_class": {"enum": RISKS},
        "changes": {"type": "array", "minItems": 1, "maxItems": 100, "items": change},
    })}


def figure_formats_schema(*, require_pdf: bool = False) -> dict[str, Any]:
    return {"type": "array", "minItems": 1, "maxItems": 2, "uniqueItems": True,
            **({"contains": {"const": "pdf"}} if require_pdf else {}),
            "items": {"enum": ["pdf", "tiff_300"]}}


def project_file_revision_schema() -> dict[str, Any]:
    return closed({
        "plot_id": IDENTIFIER, "authority": {"const": "managed"},
        "revision": {"type": "integer", "minimum": 0},
        "scientific_hash": DIGEST, "presentation_hash": DIGEST,
    })


def project_file_edit_guards_schema() -> dict[str, Any]:
    return {"expected_project_id": IDENTIFIER, "expected_revision": project_file_revision_schema()}


def figure_handoff_schema(*, standalone: bool = True) -> dict[str, Any]:
    return closed({
        "output_dir": {"type": "string", "pattern": "^/"},
        "plot_id": IDENTIFIER,
        "revision": {"type": "integer", "minimum": 0},
        "formats": {"oneOf": [figure_formats_schema(), {"const": ["plotted_csv"]}, {"const": ["editable_vsz"]},
                              *([{"const": ["pdf", "source_data"]}, {"const": ["pdf", "tiff_300", "source_data"]}] if standalone else [])]},
        **({**project_file_edit_guards_schema(), "saved_revision": {"const": True}} if standalone else {}),
    }, ["output_dir", "plot_id", "revision", "formats"])
