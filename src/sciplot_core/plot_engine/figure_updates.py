"""Figure grammar edits use the existing revision transaction, never a second store."""

from collections.abc import Iterator
from copy import deepcopy
from pathlib import Path
from typing import Any

from sciplot_core.plot_ir.figure_document import figure_spec, store_spec
from sciplot_core.plot_grammar.current_view import is_current_view, resolve_current_view

from sciplot_core.project_lifecycle.errors import EngineError
from .categorical_intent import CATEGORICAL_EDIT, categorical_change
from .peak_intent import PEAK_EDIT
from .scalar_color import SCALAR_COLOR_RANGE, require_scalar_color_range, scalar_color_marks

PROPERTIES = {CATEGORICAL_EDIT, PEAK_EDIT, SCALAR_COLOR_RANGE, "theme", "layout", "scale.domain", "axis.ticks", "axis.label", "style",
              "legend.location", "annotation.text", "annotation.x", "annotation.y",
              "series.display_label", "series.visible", "legend.columns", "legend.order"}
_PROPERTY_NAMES = {
    "figure": ("theme", "layout"), "scale": ("scale.domain",),
    "view": ("style",), "axis": ("style", "axis.label", "axis.ticks"),
    "layer": ("style", "series.display_label", "series.visible"), "mark": ("style",), "legend": ("style", "legend.location", "legend.columns", "legend.order"),
    "annotation": ("style", "annotation.text", "annotation.x", "annotation.y"),
    "peak_annotation": (),
}


def _figure_targets(spec: dict[str, Any]) -> Iterator[tuple[str, str, str | None]]:
    """Visit semantic IDs in the same order as the full edit contract."""
    yield spec["id"], "figure", None
    for scale in spec["scales"]:
        yield scale["id"], "scale", None
    for view in spec["views"]:
        yield view["id"], "view", None
        for axis in view["axes"]:
            yield axis["id"], "axis", None
        for layer in view["layers"]:
            yield layer["id"], "layer", None
            for mark in layer["marks"]:
                yield mark["id"], "mark", mark["type"]
    for guide in spec["guides"]:
        yield guide["id"], "legend", None
    for annotation in spec["annotations"]:
        yield annotation["id"], "peak_annotation" if "observed_peak" in annotation else "annotation", None


def figure_property_names(spec: dict[str, Any]) -> dict[str, list[str]]:
    """Advertise Figure edit properties without constructing their value schemas."""
    return {target: list(_PROPERTY_NAMES[kind]) for target, kind, _ in _figure_targets(spec)}


def _figure_edit_descriptor(spec: dict[str, Any], target: str, kind: str,
                            property_name: str, mark_type: str | None) -> dict[str, Any]:
    """The shared descriptor owner for full and selective Figure reads."""
    from sciplot_core.plot_grammar.schema import (
        axis_schema,
        figure_layout_schema,
        guide_schema,
        scale_schema,
        domain_rule_schema,
    )
    from sciplot_core.plot_grammar.styles import scope_schema, style_schema
    from sciplot_core.plot_ir.figure_document import theme_schema

    risk = "scientific" if property_name == "scale.domain" else "presentation"
    if property_name == "theme":
        schema = theme_schema()
    elif property_name == "layout":
        schema = figure_layout_schema()
    elif property_name == "scale.domain":
        schema = scale_schema()["properties"]["domain"]
        if is_current_view(spec):
            schema = {"oneOf": [schema, domain_rule_schema()],
                      "description": "A numeric pair fixes both endpoints. Choose an automatic or fixed endpoint; linear minima also support zero only for nonnegative data."}
    elif property_name in {"axis.label", "axis.ticks"}:
        schema = axis_schema()["properties"][property_name.removeprefix("axis.")]
        if property_name == "axis.ticks" and is_current_view(spec):
            schema = {"oneOf": [schema, {"type": "object", "properties": {"mode": {"const": "automatic"}},
                                        "required": ["mode"], "additionalProperties": False}],
                      "description": "An array preserves exactly those fixed ticks; {mode: automatic} restores ticks derived from the current domain."}
    elif property_name == "annotation.text":
        schema = {"type": "string", "minLength": 1, "maxLength": 500}
    elif property_name == "series.display_label":
        schema = {"type": "string", "minLength": 1, "maxLength": 500, "pattern": r"^(?=.*\S)[^\x00-\x1f]*$"}
        risk = "review"
    elif property_name == "series.visible":
        schema = {"type": "boolean"}
        risk = "review"
    elif property_name == "legend.columns":
        schema = guide_schema()["properties"]["columns"]
    elif property_name == "legend.order":
        guide = next(item for item in spec["guides"] if item["id"] == target)
        members = guide["order"] or guide["layer_ids"] or [layer["id"] for view in spec["views"]
            if guide["scope"] == "figure" or view["id"] == guide["view_id"] for layer in view["layers"] if layer["legend"]["visible"]]
        schema = deepcopy(guide_schema()["properties"]["order"])
        schema["description"] = "An explicit order includes every selected legend layer exactly once, including hidden layers. [] restores automatic order. Layer IDs and labels are available in the current summary."
        if members:
            schema["items"]["enum"] = list(members)
        else:
            schema["maxItems"] = 0
        risk = "review"
    elif property_name == "legend.location":
        guide = next(item for item in spec["guides"] if item["id"] == target)
        schema = deepcopy(guide_schema()["properties"]["location"])
        locations = ({"top-right", "top-left", "bottom-right", "bottom-left",
                      *({"inside-best"} if "rendering_contract" in spec else set())}
                     if guide["scope"] == "view" else {"top", "bottom", "left", "right"})
        schema["enum"] = [value for value in schema["enum"] if value in locations]
    elif property_name in {"annotation.x", "annotation.y"}:
        annotation = next(item for item in spec["annotations"] if item["id"] == target)
        schema = {"type": "number"}
        if annotation["space"] == "data":
            risk = "scientific"
        else:
            schema.update(minimum=0, maximum=1)
    elif kind == "view":
        schema = scope_schema()
    elif kind == "layer":
        schema = scope_schema(layer=True)
    else:
        schema = style_schema(mark_type if kind == "mark" and mark_type is not None else kind)
    return {"value_schema": schema, "risk": risk}


def figure_edit_descriptor(spec: dict[str, Any], target: str, property_name: str) -> dict[str, Any]:
    """Build one descriptor after the caller checks advertised target/property IDs."""
    for candidate, kind, mark_type in _figure_targets(spec):
        if candidate == target:
            if property_name not in _PROPERTY_NAMES[kind]:
                raise ValueError("The requested Figure property is not advertised for this target.")
            return _figure_edit_descriptor(spec, target, kind, property_name, mark_type)
    raise ValueError("The requested Figure target does not exist.")


def prepare_figure_update(document: dict[str, Any], request: dict[str, Any], *,
                          root: Path | None = None, datasets: dict[str, dict[str, Any]] | None = None) -> tuple[dict[str, Any], list[dict[str, Any]], str, bool]:
    spec = figure_spec(document)
    if any(change["property"] == CATEGORICAL_EDIT for change in request["changes"]):
        if len(request["changes"]) != 1 or len(request["changes"][0]["target"]) != 1:
            raise EngineError("plot_intent_invalid_value", "Review a single categorical display per figure.")
        change, = request["changes"]
        target, = change["target"]
        categorical_before, categorical_after = categorical_change(document, spec, target, change["value"], root=root)
        if categorical_before == categorical_after:
            return document, [], "presentation", False
        return store_spec(document, spec), [{"target": target, "property": CATEGORICAL_EDIT,
            "before": categorical_before, "after": categorical_after, "risk": "presentation"}], "presentation", False
    peak_changes = [change for change in request["changes"] if change["property"] == PEAK_EDIT]
    if peak_changes:
        if len(request["changes"]) != 1:
            raise EngineError("plot_intent_peak_batch", "Review one observed peak annotation edit at a time.")
        change, = peak_changes
        target, = change["target"]
        before = next((item for item in spec["annotations"] if item["id"] == target), None)
        after = deepcopy(change["value"])
        if before == after:
            return document, [], "presentation", False
        # The standalone intent owner authorizes the complete exact binding.
        annotations = [item for item in spec["annotations"] if item["id"] != target]
        if after is not None:
            if after["id"] != target or "observed_peak" not in after:
                raise EngineError("plot_intent_peak_binding", "The compiled patch must contain an exact observed peak.")
            if before is None:
                annotations.append(after)
            else:
                annotations = [after if item["id"] == target else item for item in spec["annotations"]]
        spec["annotations"] = annotations
        updated = store_spec(document, spec)
        risk = "scientific" if updated["scientific_hash"] != document["scientific_hash"] else "review"
        return updated, [{"target": target, "property": PEAK_EDIT, "before": before, "after": after,
                          "risk": risk}], risk, False
    if any(change["property"] == SCALAR_COLOR_RANGE for change in request["changes"]):
        marks = scalar_color_marks(document, spec)
        if len(request["changes"]) != 1:
            raise EngineError("plot_intent_scalar_color_single_mark", "Review one exact scalar color interval at a time.")
        change, = request["changes"]
        if len(change["target"]) != 1 or change["target"][0] not in marks:
            raise EngineError("plot_intent_unknown_target", "Use the exact scalar mark ID shown in the current figure.")
        target, = change["target"]
        _, mark = marks[target]
        before, after = mark["color_range"], require_scalar_color_range(change["value"])
        if before == after:
            return document, [], "presentation", False
        mark["color_range"] = after
        return store_spec(document, spec), [{"target": target, "property": SCALAR_COLOR_RANGE,
            "before": before, "after": after, "risk": "presentation"}], "presentation", False
    original_spec = deepcopy(spec)
    requested_scientific = False
    index = {spec["id"]: (spec, "figure")}
    for scale in spec["scales"]:
        index[scale["id"]] = (scale, "scale")
    for view in spec["views"]:
        index[view["id"]] = (view, "view")
        for axis in view["axes"]:
            index[axis["id"]] = (axis, "axis")
        for layer in view["layers"]:
            index[layer["id"]] = (layer, "layer")
            for mark in layer["marks"]:
                index[mark["id"]] = (mark, "mark")
    for item in spec["guides"] + spec["annotations"]:
        index[item["id"]] = (item, "peak_annotation" if "observed_peak" in item else "annotation" if "space" in item else "legend")
    diff: list[dict[str, Any]] = []
    touched: set[tuple[str, str]] = set()
    for change in request["changes"]:
        prop = change["property"]
        if prop not in PROPERTIES:
            raise EngineError("figure_mixed_update", "Keep Figure grammar edits separate from scientific executor/source updates.")
        allowed, field = {
            "theme": ({"figure"}, "theme"), "layout": ({"figure"}, "layout"),
            "scale.domain": ({"scale"}, "domain"), "axis.ticks": ({"axis"}, "ticks"),
            "axis.label": ({"axis"}, "label"), "style": ({"view", "layer", "mark", "axis", "legend", "annotation"}, "style"),
            "legend.location": ({"legend"}, "location"), "annotation.text": ({"annotation"}, "text"),
            "annotation.x": ({"annotation"}, "x"), "annotation.y": ({"annotation"}, "y"),
            "series.display_label": ({"layer"}, "label"), "series.visible": ({"layer"}, "visible"),
            "legend.columns": ({"legend"}, "columns"), "legend.order": ({"legend"}, "order"),
        }[prop]
        for target in change["target"]:
            if target not in index or index[target][1] not in allowed:
                raise EngineError("document_unknown_target", "This grammar property requires a matching stable semantic target.")
            if (target, prop) in touched:
                raise EngineError("document_duplicate_change", "Set each target/property once per transaction.")
            touched.add((target, prop))
            item = index[target][0]
            descriptor = figure_edit_descriptor(spec, target, prop)
            risk = descriptor["risk"]
            requested_scientific = requested_scientific or risk == "scientific"
            if risk == "scientific" and request["intent_class"] != "scientific":
                raise EngineError("figure_scientific_intent_required",
                                  "Scale domains and data-space annotation coordinates require explicit scientific intent.")
            if prop in {"scale.domain", "axis.ticks", "legend.location", "legend.columns", "legend.order", "annotation.x", "annotation.y", "series.display_label", "series.visible"}:
                from sciplot_core.plot_document.validation import validate_wire

                validate_wire(change["value"], descriptor["value_schema"], code="figure_edit_invalid_value")
            before, after = current_edit_value(spec, target, prop), deepcopy(change["value"])
            if is_current_view(spec) and prop == "scale.domain":
                if isinstance(after, list):
                    after = {name: {"mode": "fixed", "value": value} for name, value in zip(("minimum", "maximum"), after, strict=True)}
            if before != after:
                if is_current_view(spec) and prop == "scale.domain":
                    item["domain_rule"] = after
                elif is_current_view(spec) and prop == "axis.ticks":
                    item["ticks_mode"] = "automatic" if isinstance(after, dict) else "fixed"
                    if isinstance(after, list):
                        item["ticks"] = after
                else:
                    item[field] = after
                if prop == "axis.label":
                    # A new plain label is not represented by the previous typography runs.
                    item.pop("label_runs", None)
                if prop == "series.display_label":
                    item["legend"]["label"] = after
                    for guide in spec["guides"]:
                        if target in guide["labels"]:
                            guide["labels"][target] = after
                diff.append({"target": target, "property": prop, "before": before, "after": after, "risk": risk})
    if not any(layer.get("visible", True) for view in spec["views"] for layer in view["layers"]):
        raise EngineError("invalid_series_selection", "At least one source curve must remain visible.")
    if is_current_view(spec) and any(prop in {"scale.domain", "axis.ticks", "series.visible"} for _, prop in touched):
        if datasets is None:
            datasets = document["scientific"]["provenance"].get("datasets")
        required = {layer["dataset_id"] for view in spec["views"] for layer in view["layers"]}
        if not isinstance(datasets, dict) or not required <= set(datasets):
            raise EngineError("figure_current_view_data_required", "Resolve this document's sealed dataset content before preparing current-view edits.")
        spec = resolve_current_view(spec, datasets)
        for before, after in zip(original_spec["scales"], spec["scales"], strict=True):
            if before["domain"] != after["domain"]:
                diff.append({"target": after["id"], "property": "scale.domain", "before": before["domain"],
                             "after": after["domain"], "risk": "presentation", "derived": True})
    updated = store_spec(document, spec)
    risk = "scientific" if requested_scientific or updated["scientific_hash"] != document["scientific_hash"] else "review" if any(item["risk"] == "review" for item in diff) else "presentation"
    # Domain/anchor changes recompile sealed coordinates; they do not execute transforms.
    return updated, diff, risk, False


def patch_capabilities(spec: dict[str, Any]) -> dict[str, Any]:
    """Publish exact value schemas and stable target IDs for generic grammar edits."""
    return {target: {name: _figure_edit_descriptor(spec, target, kind, name, mark_type) for name in _PROPERTY_NAMES[kind]}
            for target, kind, mark_type in _figure_targets(spec)}


def current_edit_value(spec: dict[str, Any], target: str, property_name: str) -> Any:
    """Read the exact represented value corresponding to a figure patch capability."""
    field = {"theme": "theme", "layout": "layout", "scale.domain": "domain",
             "axis.label": "label", "axis.ticks": "ticks", "style": "style",
             "legend.location": "location", "annotation.text": "text",
             "annotation.x": "x", "annotation.y": "y", "series.display_label": "label", "series.visible": "visible", "legend.columns": "columns", "legend.order": "order"}[property_name]
    objects = [spec, *spec["scales"]]
    for view in spec["views"]:
        objects.extend([view, *view["axes"]])
        for layer in view["layers"]:
            objects.extend([layer, *layer["marks"]])
    objects.extend(spec["guides"])
    objects.extend(spec["annotations"])
    item = next(item for item in objects if item["id"] == target)
    if is_current_view(spec):
        if property_name == "scale.domain":
            return deepcopy(item["domain_rule"])
        if property_name == "axis.ticks" and item["ticks_mode"] == "automatic":
            return {"mode": "automatic"}
    return deepcopy(item.get(field, True) if property_name == "series.visible" else item[field])
