"""A bounded, deterministic edit facade over the existing FigureSpec patch.

The request contains the exact replacement value. It never interprets prose, guesses
units, changes data bindings, or owns a second transaction lifecycle.
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from sciplot_core.plot_document.requests import PatchRequest, admit_patch
from sciplot_core.plot_document.schema import DIGEST, IDENTIFIER, closed, project_file_edit_guards_schema
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_grammar.current_view import is_current_view
from sciplot_core.plot_grammar.schema import PAIR, domain_rule_schema
from sciplot_core.plot_grammar.styles import COLOR, style_schema
from sciplot_core.plot_ir.figure_document import figure_spec, is_figure

from sciplot_core.project_lifecycle.errors import EngineError
from .categorical_intent import CATEGORICAL_EDIT, categorical_change, categorical_edit_schema
from .curve_visibility import SERIES_VISIBLE, series_visibility_targets
from .figure_updates import current_edit_value, figure_edit_descriptor, patch_capabilities
from .legend_intent import LEGEND_PROPERTIES, legend_input_schemas, legend_targets
from .peak_intent import PEAK_EDIT, peak_edit_schema
from .scalar_color import SCALAR_COLOR_RANGE, require_scalar_color_range, scalar_color_marks
from .measured_curve_style import (
    CURVE_STYLE_FIELDS, CurveStyle, LINE_COLOR as LINE_COLOR, LINE_WIDTH as LINE_WIDTH,
    LINE_STYLE_PROPERTIES as LINE_STYLE_PROPERTIES, POINT_COLOR as POINT_COLOR,
    POINT_MARKER as POINT_MARKER, POINT_MARKER_OPACITY as POINT_MARKER_OPACITY,
    POINT_MARKER_DENSITY as POINT_MARKER_DENSITY,
    POINT_MARKER_THIN_FACTOR as POINT_MARKER_THIN_FACTOR, POINT_STYLE_PROPERTIES as POINT_STYLE_PROPERTIES,
    line_style_targets as line_style_targets, point_marker_targets as point_marker_targets,
    measured_curve_styles as measured_curve_styles, supported_curve_styles,
)

SCALE_DOMAIN = "scale.domain"
DISPLAY_LABEL = "series.display_label"
_ORDINARY_APPEARANCE = (*LEGEND_PROPERTIES, SERIES_VISIBLE)
EDIT_KINDS = {"axis.label": "axis", "axis.ticks": "axis", "annotation.text": "annotation",
              **dict.fromkeys(LINE_STYLE_PROPERTIES, "layer"), DISPLAY_LABEL: "layer",
              **dict.fromkeys(POINT_STYLE_PROPERTIES, "layer")}

def display_label_targets(spec: dict[str, Any]) -> list[str]:
    return [layer["id"] for view in spec["views"] for layer in view["layers"]
            if layer["role"] == "measurement" and all(mark["type"] != "scalar_grid" for mark in layer["marks"])]


def viewport_targets(spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Only already supported linear line/point geometry, not a generic scale patch."""
    if not is_current_view(spec):
        return {}
    layers = [layer for view in spec["views"] for layer in view["layers"]]
    return {scale["id"]: {key: scale[key] for key in ("dimension", "quantity", "unit", "direction", "domain", "domain_rule")}
            for scale in spec["scales"] if scale["transform"] == "linear"
            and (bound := [layer for layer in layers if layer[scale["dimension"] + "_scale"] == scale["id"]])
            and any(layer["role"] == "measurement" for layer in bound)
            and all(mark["type"] in {"line", "point"} for layer in bound for mark in layer["marks"])}


def viewport_domain_schema() -> dict[str, Any]:
    rule = domain_rule_schema()
    del rule["properties"]["empty_log_ticks"]
    return {"oneOf": [PAIR, rule]}


def intent_schema(*, standalone: bool = True) -> dict[str, Any]:
    """Closed request used identically by the service, RPC, CLI, and MCP."""
    properties = [prop for prop in EDIT_KINDS if standalone or prop not in {POINT_COLOR, POINT_MARKER_DENSITY}]
    if standalone:
        properties.extend(_ORDINARY_APPEARANCE)
    fields = {"property": {"enum": [*properties, *([SCALE_DOMAIN, PEAK_EDIT, SCALAR_COLOR_RANGE, CATEGORICAL_EDIT] if standalone else [])]}, "target_id": IDENTIFIER,
              "target_label": {"type": "string", "minLength": 1, "maxLength": 4096}, "value": {}}
    required = ["mode", "plot_id", "base_revision", "idempotency_key"]
    request = closed({
        "mode": {"enum": ["plan", "apply"]},
        "plot_id": IDENTIFIER,
        "base_revision": {"type": "integer", "minimum": 0},
        "idempotency_key": {"type": "string", "minLength": 1, "maxLength": 128},
        **fields, **(project_file_edit_guards_schema() if standalone else {}),
    }, required if standalone else [*required, "property", "value"])
    point = style_schema("point")["properties"]
    values = {"axis.ticks": {"oneOf": [
                  {"type": "array", "items": {"type": "number"}, "uniqueItems": True},
                  closed({"mode": {"const": "automatic"}}, ["mode"]),
              ]},
              LINE_WIDTH: style_schema("line")["properties"]["line_width_pt"],
              **{prop: point[CURVE_STYLE_FIELDS[prop][1]] for prop in POINT_STYLE_PROPERTIES if prop != POINT_COLOR}}
    if standalone:
        values[SCALE_DOMAIN] = viewport_domain_schema()
        values[CATEGORICAL_EDIT] = categorical_edit_schema()
        values[PEAK_EDIT] = peak_edit_schema()
        values[SCALAR_COLOR_RANGE] = PAIR
        values.update(legend_input_schemas())
        values[SERIES_VISIBLE] = {"type": "boolean"}
    field_values = [
        *([{"if": {"properties": {"property": {"const": POINT_COLOR}}},
            "then": {"properties": {"value": COLOR}}}] if standalone else []),
        *({"if": {"properties": {"property": {"const": prop}}},
           "then": {"properties": {"value": schema}}} for prop, schema in values.items()),
        {"if": {"properties": {"property": {"not": {"enum": list(values)}}}},
         "then": {"properties": {"value": {"type": "string", "maxLength": 4096}}}},
    ]
    if standalone:
        request["properties"]["edits"] = {
            "type": "array", "minItems": 2, "maxItems": 100,
            "items": {**closed({**fields, "property": {"enum": [*properties, SCALE_DOMAIN, PEAK_EDIT]}},
                                ["property", "value"]), "allOf": field_values},
        }
        from .contracts import native_review_schema

        review = native_review_schema(viewport=True)
        # A saved pre-custody request can still be replayed from its journal.
        # Newly applied reviews require this exact operation's held witness.
        review["properties"]["review_id"] = DIGEST
        request["properties"].update(plan_id=DIGEST, peak_review_id=DIGEST, review=review,
                                     native_review={"const": True},
                                     expected_generation={"type": "string", "pattern": "^[0-9a-f]{32}$"})
        request["properties"]["delivery"] = closed({
            "output_dir": {"type": "string", "pattern": "^/"},
            "formats": {"enum": [["pdf"], ["pdf", "tiff_300"], ["pdf", "source_data"],
                                  ["pdf", "tiff_300", "source_data"]]},
        }, ["output_dir", "formats"])
        request["allOf"] = [*field_values, {"oneOf": [
            {"required": ["property", "value"], "not": {"required": ["edits"]}},
            {"required": ["edits"], "not": {"anyOf": [{"required": [key]} for key in fields]}},
        ]}, {"if": {"anyOf": [{"required": [key]} for key in ("plan_id", "native_review")]},
             "then": {"properties": {"mode": {"const": "apply"}}}},
            {"if": {"required": ["delivery"]}, "then": {
                "required": ["property", "target_id", "expected_project_id", "expected_revision"],
                "properties": {"property": {"const": "axis.label"}},
            }}]
    else:
        request["allOf"] = field_values
    if standalone:
        return {"oneOf": [request, closed({"mode": {"const": "recover"}, "review_id": DIGEST},
                                          ["mode", "review_id"])]}
    return request


def validate_intent(request: Any, *, standalone: bool = False) -> dict[str, Any]:
    validate_wire(request, intent_schema(standalone=standalone), code="plot_intent_invalid")
    assert isinstance(request, dict)
    if request["mode"] == "recover":
        return request.copy()
    for edit in intent_edits(request):
        if ("target_id" in edit) == ("target_label" in edit):
            raise EngineError("plot_intent_target_required", "Choose exactly one stable target ID or exact target label.",
                              action="choose_target", allowed=["target_id", "target_label"])
        if edit["property"] == PEAK_EDIT and "edits" in request:
            raise EngineError("plot_intent_peak_batch", "Review one observed peak annotation edit at a time.")
        if edit["property"] in (CATEGORICAL_EDIT, PEAK_EDIT, SCALE_DOMAIN, SCALAR_COLOR_RANGE, DISPLAY_LABEL, *_ORDINARY_APPEARANCE, *POINT_STYLE_PROPERTIES) and "target_id" not in edit:
            raise EngineError("plot_intent_target_required", "Choose the stable target ID shown in the current figure.",
                              action="choose_target", allowed=["target_id"])
    return deepcopy(request)


def intent_edits(request: dict[str, Any]) -> list[dict[str, Any]]:
    """Project the validated literal request onto the existing single-edit form."""
    return request["edits"] if "edits" in request else [request]


def compile_intent(document: dict[str, Any], request: dict[str, Any], *,
                   reviewed_ftir_stack: bool = False, reviewed_scalar_color: bool = False,
                   reviewed_ordinary_appearance: bool = False, reviewed_specialized_style: bool = False,
                   reviewed_categorical: bool = False,
                   categorical_root: Path | None = None) -> tuple[PatchRequest, dict[str, Any]]:
    """Resolve against one frozen revision and validate through the existing editor."""
    if document.get("plot_type") != "ManagedPlot" or not is_figure(document):
        raise EngineError("plot_intent_v2_required", "This edit requires a managed FigureSpec v2 plot.",
                          action="plot.describe")
    if request["plot_id"] != document["plot_id"]:
        raise EngineError("document_identity_conflict", "The edit belongs to a different plot.",
                          action="plot.describe", description={"scope": "summary"},
                          current_plot_id=document["plot_id"])
    if request["base_revision"] != document["revision"]:
        raise EngineError("document_revision_conflict", "Read the current revision before changing this plot.",
                          action="plot.describe", description={"scope": "summary"},
                          current_revision=document["revision"])
    spec = figure_spec(document)
    changes: dict[tuple[str, str], dict[str, Any]] = {}
    plans: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    entries = intent_edits(request)
    if any(edit["property"] == CATEGORICAL_EDIT for edit in entries) and (not reviewed_categorical or len(entries) != 1):
        raise EngineError("plot_intent_categorical_archive_required", "Review the categorical display as one exact figure edit.")
    if any(edit["property"] == PEAK_EDIT for edit in entries):
        raise EngineError("plot_intent_peak_archive_required", "An observed peak edit requires its reviewed standalone project owner.")
    if any(edit["property"] == SCALAR_COLOR_RANGE for edit in entries) and not reviewed_scalar_color:
        raise EngineError("plot_intent_scalar_color_archive_required", "Use the reviewed standalone scalar edit.")
    ordinary = any(edit["property"] in _ORDINARY_APPEARANCE for edit in entries)
    density = any(edit["property"] == POINT_MARKER_DENSITY for edit in entries)
    if (ordinary and not reviewed_ordinary_appearance
            or density and not (reviewed_ordinary_appearance or reviewed_specialized_style)):
        raise EngineError("plot_intent_appearance_archive_required", "Use the reviewed standalone measured figure.")
    styles = (supported_curve_styles(document, spec, include_ftir_stack=reviewed_ftir_stack,
                                    include_specialized=reviewed_specialized_style)
              if any(edit["property"] in CURVE_STYLE_FIELDS for edit in entries) else {})
    for edit in entries:
        change, plan = _compile_edit(document, spec, edit, styles, categorical_root=categorical_root)
        logical_key = (plan["target"]["id"], edit["property"])
        if logical_key in seen:
            raise EngineError("plot_intent_duplicate_edit", "Choose each target and property once in a batch.",
                              action="choose_target", target_id=logical_key[0], property=logical_key[1])
        seen.add(logical_key)
        plans.append(plan)
        key = (change["target"][0], change["property"])
        if key not in changes:
            changes[key] = change
        elif plan["status"] == "ready":
            # Two separately reviewed fields, such as line width and color,
            # may lower to the same complete style dictionary on one mark.
            field = CURVE_STYLE_FIELDS[edit["property"]][1]
            changes[key]["value"][field] = change["value"][field]
    if reviewed_specialized_style:
        policies = {plan["target"]["id"]: plan["after"] for plan in plans if plan["property"] == POINT_MARKER_DENSITY}
        for plan in plans:
            if plan["property"] != POINT_MARKER_THIN_FACTOR:
                continue
            target = plan["target"]["id"]
            retained = styles[target].get(POINT_MARKER_DENSITY)
            if policies.get(target, retained.value if retained else "manual") == "physical":
                raise EngineError("plot_intent_marker_stride_requires_manual",
                                  "A fixed stride needs manual marker density. Choose manual density in the same edit.")
    patch = admit_patch({"plot_id": request["plot_id"], "base_revision": request["base_revision"],
                        "idempotency_key": request["idempotency_key"],
                        "intent_class": "scientific" if any(p["property"] == SCALE_DOMAIN for p in plans) else "presentation",
                        "changes": list(changes.values())})
    header = {"kind": "sciplot_plot_intent_plan", "version": 1, "plot_id": document["plot_id"],
              "base_revision": document["revision"], "patch_request": patch.to_payload()}
    if "edits" not in request:
        return patch, {**header, **plans[0]}
    return patch, {**header, "status": "ready" if any(p["status"] == "ready" for p in plans) else "no_change",
                   "effective_risk": patch.to_payload()["intent_class"], "edits": plans}


def _compile_edit(document: dict[str, Any], spec: dict[str, Any],
                  request: dict[str, Any], styles: dict[str, dict[str, CurveStyle]], *, categorical_root: Path | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    prop = request["property"]
    if prop == CATEGORICAL_EDIT:
        target, value = request["target_id"], request["value"]
        categorical_before, categorical_after = categorical_change(document, spec, target, value, root=categorical_root)
        return ({"op": "set", "target": [target], "property": prop, "value": value},
                {"status": "ready" if categorical_before != categorical_after else "no_change", "target": {"id": target,
                 "kind": "figure", "label": "Categorical display"}, "property": prop, "before": categorical_before,
                 "after": categorical_after, "effective_risk": "presentation", "target_context": {}})
    kind = ("scale" if prop == SCALE_DOMAIN else "mark" if prop == SCALAR_COLOR_RANGE
            else "legend" if prop in LEGEND_PROPERTIES else "layer" if prop == SERIES_VISIBLE else EDIT_KINDS[prop])
    objects = document["presentation"]["objects"]
    if prop == SCALE_DOMAIN:
        contexts = viewport_targets(spec)
        candidates = list(contexts)
    elif prop == SCALAR_COLOR_RANGE:
        marks = scalar_color_marks(document, spec)
        candidates = list(marks)
        contexts = {identifier: {"layer_id": layer["id"]} for identifier, (layer, _) in marks.items()}
    elif prop in LEGEND_PROPERTIES:
        contexts = {target: {"legend": guide} for target, guide in legend_targets(document, spec).items()}
        candidates = list(contexts)
    elif prop == SERIES_VISIBLE:
        contexts = series_visibility_targets(document, spec)
        candidates = list(contexts)
    elif prop in CURVE_STYLE_FIELDS:
        candidates = [target for target, props in styles.items() if prop in props]
        contexts = {target: {"view_id": styles[target][prop].view_id, "mark_id": styles[target][prop].mark["id"]}
                    for target in candidates}
        if candidates and "target_id" not in request and any("display_stack" in view for view in spec["views"]):
            raise EngineError("plot_intent_target_required", "Choose the stable curve ID shown on the current stack.",
                              action="choose_target", allowed=["target_id"])
    else:
        contracts = patch_capabilities(spec)
        candidates = [identifier for identifier, obj in objects.items()
                      if obj["kind"] == kind and prop in contracts.get(identifier, {})]
        if prop == DISPLAY_LABEL:
            allowed = set(display_label_targets(spec))
            candidates = [identifier for identifier in candidates if identifier in allowed]
        contexts = {target: {} for target in candidates}
    if "target_id" in request:
        target = request["target_id"]
        if target not in candidates:
            raise EngineError("plot_intent_unknown_target", "Choose an exact stable ID for the requested edit type.",
                              action="choose_target", candidates=_candidates(spec, objects, candidates, kind, contexts))
    else:
        matches = [identifier for identifier in candidates if objects[identifier]["label"] == request["target_label"]]
        if len(matches) != 1:
            raise EngineError("plot_intent_ambiguous_target" if matches else "plot_intent_unknown_target",
                              "The target label does not identify exactly one editable object.",
                              action="choose_target", candidates=_candidates(spec, objects, matches or candidates, kind, contexts))
        target = matches[0]
    after = request["value"]
    target_context: dict[str, Any] = {}
    patch_target, patch_property, patch_value = target, prop, after
    if prop == SCALE_DOMAIN:
        validate_wire(after, viewport_domain_schema(), code="plot_intent_invalid_value")
        if isinstance(after, list):
            after = {name: {"mode": "fixed", "value": value}
                     for name, value in zip(("minimum", "maximum"), after, strict=True)}
        patch_value = after
        before = current_edit_value(spec, target, prop)
        target_context = contexts[target]
        risk = "scientific"  # The generic patch still requires this explicit intent.
    elif prop == SCALAR_COLOR_RANGE:
        before = marks[target][1]["color_range"]
        after = patch_value = require_scalar_color_range(after)
        target_context = contexts[target]
        risk = "presentation"
    elif prop in _ORDINARY_APPEARANCE:
        validate_wire(after, figure_edit_descriptor(spec, target, prop)["value_schema"], code="plot_intent_invalid_value")
        before = current_edit_value(spec, target, prop)
        target_context = contexts[target]
        risk = "presentation"
    elif prop in CURVE_STYLE_FIELDS:
        current = styles[target][prop]
        mark = current.mark
        style_field = CURVE_STYLE_FIELDS[prop][1]
        if prop in (LINE_COLOR, POINT_COLOR):
            validate_wire(after, COLOR, code="plot_intent_invalid_value")
            after = after.lower()
        elif prop == POINT_MARKER_THIN_FACTOR:
            after = int(after)
        if prop == POINT_MARKER_OPACITY and after == 0 and not current.visible_line:
            raise EngineError("plot_intent_invalid_value", "Hiding markers requires a visible connecting line.",
                              action="choose_target")
        if prop == POINT_MARKER_DENSITY:
            validate_wire(after, style_schema("point")["properties"][style_field], code="plot_intent_invalid_value")
        before = current.value
        patch_target, patch_property = mark["id"], "style"
        patch_value = mark["style"] if before == after else {**mark["style"], style_field: after}
        risk = "presentation"
        target_context = contexts[target]
    else:
        descriptor = contracts[target][prop]
        validate_wire(after, descriptor["value_schema"], code="plot_intent_invalid_value")
        # A single explicit display string keyed by stable measurement ID does
        # not change which sample or numerical values the line represents.
        risk = "presentation" if prop == DISPLAY_LABEL else descriptor["risk"]
        if risk != "presentation":
            raise EngineError("plot_intent_scientific_change", "This edit cannot change scientific state.")
        before = current_edit_value(spec, target, prop)
    change = {"op": "set", "target": [patch_target], "property": patch_property, "value": patch_value}
    if kind == "axis":
        view, axis = next((view, axis) for view in spec["views"] for axis in view["axes"] if axis["id"] == target)
        scale = next(scale for scale in spec["scales"] if scale["id"] == axis["scale_id"])
        target_context = {"view_id": view["id"], "side": axis["side"], "scale_id": scale["id"],
                          **{field: scale[field] for field in
                          ("dimension", "quantity", "unit", "domain")}}
    elif kind == "annotation":
        annotation = next(item for item in spec["annotations"] if item["id"] == target)
        target_context = {field: annotation[field] for field in ("space", "view_id", "x_scale", "y_scale", "x", "y")
                          if field in annotation}
    plan = {"status": "no_change" if before == after else "ready",
            "target": {"id": target, "kind": kind, "label": objects[target]["label"]},
            "property": prop, "before": before, "after": after,
            "effective_risk": risk, "target_context": target_context}
    return change, plan


def _candidates(spec: dict[str, Any], objects: dict[str, Any], ids: list[str],
                kind: str, contexts: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Return enough fixed context to make duplicate display labels actionable."""
    result = []
    scales = {item["id"]: item for item in spec["scales"]}
    for identifier in ids[:100]:
        context: dict[str, Any] = {}
        if kind == "axis":
            for view in spec["views"]:
                axis = next((item for item in view["axes"] if item["id"] == identifier), None)
                if axis is not None:
                    scale = scales[axis["scale_id"]]
                    context = {"view_id": view["id"], "side": axis["side"], "scale_id": scale["id"],
                               "quantity": scale["quantity"], "unit": scale["unit"]}
                    break
        elif kind == "annotation":
            annotation = next(item for item in spec["annotations"] if item["id"] == identifier)
            context = {field: annotation[field] for field in
                       ("space", "view_id", "x_scale", "y_scale", "x", "y") if field in annotation}
        else:
            context = contexts[identifier]
        result.append({"id": identifier, "kind": kind, "label": objects[identifier]["label"],
                       "context": context})
    return result
