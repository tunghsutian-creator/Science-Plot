"""Small semantic creation intents; scientific documents retain their existing authority."""
from typing import Any

from sciplot_core.plot_document.schema import PROJECT_FILE_RULES, closed, figure_formats_schema


def block_selection_schema() -> dict[str, Any]:
    return {"type": "array", "minItems": 1, "maxItems": 512, "uniqueItems": True,
            "items": closed({"source_id": {"type": "string", "pattern": "^source:[0-9]+$"},
                             "table_id": {"type": "string", "pattern": "^table:[0-9]+$"},
                             "block_id": {"type": "string", "pattern": "^block:[0-9]+$"}},
                            ["source_id", "table_id", "block_id"])}


def intent_schema() -> dict[str, Any]:
    coordinate = closed({"quantity": {"type": "string", "minLength": 1, "maxLength": 128},
                         "unit": {"type": "string", "maxLength": 64},
                         "source_unit": {"type": "string", "minLength": 1, "maxLength": 64,
                                         "description": "Explicit user declaration only for an absent original unit; unit remains the requested output unit."},
                         "direction": {"enum": ["ascending", "descending"],
                                       "description": "Existing display-scale direction; original row order and coordinate values stay unchanged."},
                         "scale": {"enum": ["linear", "log"], "description": "Explicit axis transform; log requires every original mapped observation to be positive."},
                         "minimum": {"type": "number"}, "maximum": {"type": "number"},
                         "header": {"type": "string", "minLength": 1},
                         "headers": {"type": "array", "minItems": 1, "maxItems": 256, "uniqueItems": True,
                                     "items": {"type": "string", "minLength": 1},
                                     "description": "Exact original headers across sample blocks; each block must resolve exactly one column."},
                         "column_id": {"type": "string", "pattern": "^column:[0-9]+$"}}, ["quantity"])
    interpolation = closed({"method": {"const": "pchip"}, "subdivisions": {"type": "integer", "minimum": 2, "maximum": 32},
                            "purpose": {"const": "display"}, "boundary": {"const": "preserve_gaps"}})
    selection = closed({"test_names": {"type": "array", "minItems": 1, "maxItems": 32, "uniqueItems": True,
                                        "items": {"type": "string", "minLength": 1, "maxLength": 512}},
                        "blocks": block_selection_schema()}, [])
    selection["minProperties"] = 1
    secondary = {**coordinate, "properties": {**{key: value for key, value in coordinate["properties"].items()
                                                 if key not in {"headers", "source_unit"}}, "quantity": {"const": "temperature"}}}
    from sciplot_core.task_semantic_curve_bindings import curve_binding_schema
    from sciplot_core.plot_grammar.schema import quantity_members_schema
    from sciplot_core.plot_grammar.styles import style_schema

    response = {**coordinate, "properties": {**coordinate["properties"], "quantity_members": quantity_members_schema()}}
    display = closed({"marker_every": {"type": "integer", "minimum": 1, "maximum": 100000},
                      "line_only": {"const": True, "description": "Draw lines without markers; original values stay unchanged."},
                      "line_width_pt": style_schema("line")["properties"]["line_width_pt"],
                      "interpolation": interpolation}, [])
    display["not"] = {"required": ["line_only", "marker_every"]}
    return closed({"x": coordinate, "y": response, "secondary_y": secondary,
                   "curve_bindings": {"type": "array", "minItems": 1, "maxItems": 256, "uniqueItems": True,
                                      "items": curve_binding_schema(), "description": "Exact original column pairs for every selected block; use distinct response columns for multiple curves of the same Y quantity, or one pair per quantity member on a shared axis."},
                   "rule_id": {"type": "string", "minLength": 1},
                   "source_context": {"type": "string", "minLength": 1, "maxLength": 2000,
                                      "description": "User-stated acquisition context, archived verbatim in source-bound provenance; it does not select an experiment or calculation."},
                   "selection": selection,
                   "labels": {"type": "array", "minItems": 1, "maxItems": 32,
                              "description": "One display label per retained source-bound curve, in original attachment/block order; raw sample identity is preserved.",
                              "items": {"type": "string", "minLength": 1, "maxLength": 160}},
                   "stages": closed({"mode": {"enum": ["source_order", "concatenate"]},
                                     "boundary": {"enum": ["preserve_endpoint", "next_sample"]},
                                     "order": {"enum": ["source_order", "temperature_continuity"]}}, ["mode"]),
                   "display": display,
                   "temperature_header": {"type": "string", "minLength": 1},
                   "temperature_source": {"type": "integer", "minimum": 0, "maximum": 31}}, ["x", "y"])


def archive_group_parent(state: dict[str, Any]) -> str | None:
    entry = state.get("entry_intent") or {}
    return entry.get("group") if entry.get("kind") == "sciplot_archive_group_preparation" else None


def archive_task_target(request: dict[str, Any]) -> str | None:
    return request.get("project_file") or request.get("append_to")


def semantic_request_schema() -> dict[str, Any]:
    from sciplot_core.task_scientific_presentation import presentation_requirement_properties

    schema = closed({"version": {"type": "integer", "const": 1}, "action": {"const": "create"},
                   "sources": {"type": "array", "minItems": 1, "maxItems": 32, "uniqueItems": True,
                               "items": {"type": "string", "minLength": 1}},
                   "intent": intent_schema(), **presentation_requirement_properties(), "out": {"type": "string", "minLength": 1},
                   "formats": {**figure_formats_schema(require_pdf=True),
                               "description": "Deliver only the selected files (PDF, optionally 300 dpi TIFF); omitted retains the native snapshot."},
                   "project_file": {"type": "string", "minLength": 1,
                                    "description": "New .sciplot file for an ordinary XY or registered rheology frequency figure. Save only; does not export."},
                   "append_to": {"type": "string", "minLength": 1,
                                 "description": "Existing .sciplot file for one independent ordinary XY or registered rheology frequency figure. Save only; does not export."},
                   "expected_generation": {"type": "string", "minLength": 1,
                                            "description": "Generation read from project_open for the existing .sciplot file."},
                   "choose_columns": {"const": True, "description": "Ask which exact observed FTIR blocks to overlay before creating a plot."},
                   "task_dir": {"type": "string", "minLength": 1, "deprecated": True}},
                  ["version", "action", "sources", "intent"])
    schema["dependentRequired"] = {"append_to": ["expected_generation"], "expected_generation": ["append_to"]}
    incompatible = [{"required": [key]} for key in ("out", "formats", "choose_columns")]
    save_only = {
        "not": {"anyOf": incompatible},
        "properties": {"intent": {"properties": {"rule_id": {"enum": list(PROJECT_FILE_RULES)}}}},
    }
    schema["dependentSchemas"] = {"append_to": save_only, "project_file": {
        **save_only, "not": {"anyOf": [*incompatible, {"required": ["append_to"]}]},
    }, "choose_columns": {
        "required": ["curve_display"],
        "properties": {"sources": {"maxItems": 1}, "curve_display": {"const": "raw_overlay"}, "intent": {
            "required": ["rule_id"],
            "properties": {"rule_id": {"const": "ftir_spectrum"},
                           "x": {"properties": {"quantity": {"const": "wavenumber"}, "direction": {"const": "descending"},
                                                "scale": {"const": "linear"}}, "required": ["direction"]},
                           "y": {"properties": {"quantity": {"enum": ["transmittance", "absorbance"]},
                                                "scale": {"const": "linear"}}}},
            "not": {"anyOf": [{"required": [name]} for name in ("selection", "curve_bindings", "stages", "secondary_y")]},
        }},
    }}
    return schema


def semantic_response_schemas() -> list[dict[str, Any]]:
    choices = closed({"temperature_header": {"type": "string", "minLength": 1},
                      "temperature_source": {"type": "string", "minLength": 1},
                      "stage_order": {"enum": ["source_order", "temperature_continuity"]},
                      "time_boundary": {"enum": ["preserve_endpoint", "next_sample"]},
                      "stage_mode": {"const": "concatenate"},
                      "x_header": {"type": "string", "minLength": 1},
                      "y_header": {"type": "string", "minLength": 1},
                      "blocks": block_selection_schema(),
                      "tables": {"type": "object", "additionalProperties": {"type": "string", "minLength": 1}}}, [])
    return [closed({"expected_question_id": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                    "confirm_plan": {"type": "boolean", "const": True}, "choices": choices},
                   ["expected_question_id", "confirm_plan"]),
            closed({"expected_intent_revision": {"type": "integer", "minimum": 1},
                    "revise_intent": intent_schema()})]


def validate_intent(value: Any) -> dict[str, Any]:
    from copy import deepcopy
    from jsonschema import Draft202012Validator
    from sciplot_core.task_errors import TaskControlError

    error = next(Draft202012Validator(intent_schema()).iter_errors(value), None)
    if error is not None:
        exc = TaskControlError("invalid_semantic_intent", "Use the advertised semantic creation intent; retain source facts and correct only rejected fields.")
        exc.issues = [{"path": "/intent/" + "/".join(str(part) for part in error.absolute_path),
                       "constraint": error.validator, "message": error.message}]
        raise exc
    from sciplot_core.task_semantic_temperature import temperature_selector

    temperature_selector(value)
    return dict(deepcopy(value))
