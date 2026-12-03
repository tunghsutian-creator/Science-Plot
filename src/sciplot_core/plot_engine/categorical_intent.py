"""Presentation edits over the sealed source identities of categorical figures."""
from copy import deepcopy
from typing import Any

from sciplot_core.plot_document.replicates import RULE, VALUES_RULE
from sciplot_core.plot_document.schema import closed
from sciplot_core.plot_document.validation import validate_wire
from sciplot_core.plot_grammar.styles import style_schema
from sciplot_core.project_lifecycle.errors import EngineError
from .legend_intent import legend_input_schemas

CATEGORICAL_EDIT = "categorical.display"
categorical_properties = (CATEGORICAL_EDIT,)


def categorical_edit_schema() -> dict[str, Any]:
    label = {"type": "string", "minLength": 1, "maxLength": 160, "pattern": r"\S"}
    mark = style_schema("point")["properties"]
    legend = legend_input_schemas()
    def mapping(value):
        return {"type": "object", "minProperties": 1, "additionalProperties": value}
    return {**closed({"category_aliases": mapping(label), "series_styles": mapping({**closed({
        "label": label, "color": {"type": "string", "pattern": "^#[a-fA-F0-9]{6}$"},
        "marker": mark["marker"], "marker_fill_mode": {"enum": ["open", "filled"]}}, []), "minProperties": 1}),
        "legend": {**closed({"location": legend["legend.location"], "columns": legend["legend.columns"]}, []),
                   "minProperties": 1}}, []), "minProperties": 1}


def _members(document, spec, *, root=None):
    provenance = document["scientific"]["provenance"]
    rule = provenance.get("managed", {}).get("rule_id")
    if rule not in (RULE, VALUES_RULE) or len(spec["views"]) != 1:
        return None
    given = rule == VALUES_RULE
    key = "categorical_value_evidence" if given else "replicate_evidence"
    evidence = provenance.get(key, {})
    from .content_store import REFERENCE_KIND, resolve_provenance_value
    if evidence.get("kind") == REFERENCE_KIND:
        from sciplot_core.project_lifecycle.context import repository
        if root is None:
            attachment = getattr(repository(), "attachment", None)
            if attachment is None or attachment.entry["plot_id"] != document["plot_id"]:
                return None
            root = attachment.root
        evidence = resolve_provenance_value(root, document, key)
    entries = evidence.get("members" if given else "groups", [])
    if not entries:
        return None
    by_data = {layer["dataset_id"]: layer for layer in spec["views"][0]["layers"]}
    if set(by_data) != {item["dataset_id"] for item in entries}:
        return None
    groups = {}
    cats = ([cell["sample"] for cell in entries[0]["observations"]] if given
            else list(dict.fromkeys(item["sample"] for item in entries)))
    for item in entries:
        layer = by_data[item["dataset_id"]]
        if not given:
            series = ("condition:" + item["condition"]) if item["condition"] else "sample:" + item["sample"]
        else:
            series = item["series_id"]
        groups.setdefault(series, []).append((item, layer))
    axis = next((a for a in spec["views"][0]["axes"] if "tick_labels" in a), None)
    if not axis or len(cats) != len(axis["tick_labels"]) or len(spec["guides"]) != 1:
        return None
    return given, axis, cats, groups, spec["guides"][0], spec


def _current(parts):
    from sciplot_core.plot_grammar.house import StyleResolver
    given, axis, cats, groups, guide, spec = parts
    resolver = StyleResolver(spec)
    styles = {}
    for i, (identity, members) in enumerate(groups.items()):
        layers = [layer for _, layer in members]
        first = layers[0]
        color = "line_color" if given else "fill_color"
        colors = {layer["marks"][0]["style"][color] for layer in layers}
        style = {"label": first["label"], "color": next(iter(colors)) if len(colors) == 1 else None}
        if given and len(first["marks"]) == 2:
            mark = first["marks"][1]
            point = resolver.resolve(mark["id"], "point", [spec["theme"]["project"], spec["theme"]["figure"],
                spec["views"][0]["style"], first["style"]], mark["style"], index=i)
            style.update(marker=point["marker"],
                         marker_fill_mode="open" if point.get("marker_fill_color") == "#ffffff" else "filled")
        styles[identity] = style
    state = {"category_aliases": dict(zip(cats, axis["tick_labels"], strict=True)), "series_styles": styles}
    if guide["visible"]:
        state["legend"] = {k: guide[k] for k in ("location", "columns")}
    return state


def categorical_edit_targets(document, spec, *, root=None):
    parts = _members(document, spec, root=root)
    if parts is None:
        return {}
    return {spec["id"]: {"id": spec["id"], "label": "Categorical display", "current": _current(parts)}}


def categorical_change(document, spec, target, value, *, root=None):
    validate_wire(value, categorical_edit_schema(), code="plot_intent_invalid_value")
    parts = _members(document, spec, root=root)
    if not parts or target != spec["id"]:
        raise EngineError("plot_intent_unknown_target", "Choose the source-bound categorical figure.")
    given, axis, cats, groups, guide, _ = parts
    before = _current(parts)
    after = deepcopy(before)
    def overlay(fields, delta):
        if not delta.keys() <= fields.keys():
            raise EngineError("plot_intent_invalid_value", "The selected categorical property or identity is not represented.")
        fields.update(delta)
    overlay(after["category_aliases"], value.get("category_aliases", {}))
    aliases = after["category_aliases"]
    if len(set(aliases.values())) != len(aliases):
        raise EngineError("plot_intent_invalid_value", "Keep source category display labels distinct.")
    axis["tick_labels"] = [aliases[k] for k in cats]
    for identity, delta in value.get("series_styles", {}).items():
        if identity not in groups:
            raise EngineError("plot_intent_unknown_target", "Choose a series identity shown in the current figure.")
        overlay(after["series_styles"][identity], delta)
    for identity, members in groups.items():
        delta = value.get("series_styles", {}).get(identity, {})
        for item, layer in members:
            marks = layer["marks"]
            if "label" in delta:
                layer["label"] = delta["label"]
            if "color" in delta:
                marks[0]["style"]["line_color" if given else "fill_color"] = delta["color"]
            if given:
                if "label" in delta:
                    layer["legend"]["label"] = delta["label"]
                if len(marks) > 1:
                    point = marks[1]["style"]
                    if "color" in delta:
                        point["marker_color"] = delta["color"]
                    if "marker" in delta:
                        point["marker"] = delta["marker"]
                    if "marker_fill_mode" in delta:
                        if delta["marker_fill_mode"] == "open":
                            point["marker_fill_color"] = "#ffffff"
                        else:
                            point.pop("marker_fill_color", None)
        if not given and members[0][0]["condition"]:
            split = len({l["marks"][0]["style"]["fill_color"].lower() for _, l in members}) > 1
            for i, (item, layer) in enumerate(members):
                label = layer["label"]
                layer["legend"] = {"visible": split or i == 0, "label": f"{aliases[item['sample']]} || {label}" if split else label}
    labels = [style["label"] for style in after["series_styles"].values()]
    if any("label" in delta for delta in value.get("series_styles", {}).values()) and len(set(labels)) != len(labels):
        raise EngineError("plot_intent_invalid_value", "Keep distinct series labels for the figure key.")
    if "legend" in value:
        if "legend" not in after:
            raise EngineError("plot_intent_invalid_value", "This figure has no visible key.")
        overlay(after["legend"], value["legend"])
        guide.update(value["legend"])
    return before, _current(parts)
