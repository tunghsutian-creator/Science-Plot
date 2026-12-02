"""The represented inside legend of one current ordinary measured XY view."""
from typing import Any

from sciplot_core.plot_grammar.current_view import is_current_view
from sciplot_core.plot_grammar.schema import guide_schema

LEGEND_PROPERTIES = ("legend.columns", "legend.location", "legend.order")
_INSIDE = ("top-right", "top-left", "bottom-right", "bottom-left", "inside-best")


def ordinary_line_view(document: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any] | None:
    """Limit this editor capability to the existing one-view measured owner."""
    if (document.get("plot_type") != "ManagedPlot"
            or document["scientific"]["provenance"]["managed"].get("rule_id") != "ordinary_xy"
            or not is_current_view(spec) or spec["composition"]["kind"] != "single" or len(spec["views"]) != 1):
        return None
    view: dict[str, Any] = spec["views"][0]
    layers = view["layers"]
    if ("display_stack" in view or not layers
            or len({(layer["x_scale"], layer["y_scale"]) for layer in layers}) != 1
            or any(layer["role"] != "measurement" or any(mark["type"] not in {"line", "point"}
                or "interpolation" in mark for mark in layer["marks"]) for layer in layers)):
        return None
    return view


def legend_input_schemas() -> dict[str, Any]:
    fields = guide_schema()["properties"]
    return {"legend.columns": fields["columns"], "legend.location": {"enum": list(_INSIDE)},
            "legend.order": fields["order"]}


def legend_targets(document: dict[str, Any], spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Use the selected membership; a hidden drawable still owns its original slot."""
    view = ordinary_line_view(document, spec)
    if view is None:
        return {}
    guides = [guide for guide in spec["guides"] if guide["scope"] == "view" and guide["view_id"] == view["id"]]
    if len(guides) != 1:
        return {}
    [guide] = guides
    if not guide["visible"] or guide["location"] not in _INSIDE:
        return {}
    eligible = {layer["id"]: layer for layer in view["layers"] if layer["legend"]["visible"]}
    members = guide["order"] or guide["layer_ids"] or list(eligible)
    if not members:
        return {}
    return {guide["id"]: {"columns": guide["columns"], "location": guide["location"], "order": guide["order"],
            "layers": [{"id": member, "label": guide["labels"].get(member, eligible[member]["legend"]["label"]),
                        "visible": eligible[member].get("visible", True)} for member in members]}}
