"""The retained exact FTIR stack shape; not a new spectral transform."""

from typing import Any


FTIR_RULE = "ftir_spectrum"
FTIR_STACK = "spectral_stack_v1"
_FTIR_RESPONSES = {"absorbance", "transmittance"}


def ftir_stack_layers(document: dict[str, Any], spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """List visible measured lines on one qualified saved FTIR stack."""
    science = document["scientific"]
    if document.get("plot_type") != "ManagedPlot" or science["provenance"]["managed"].get("rule_id") != FTIR_RULE:
        return {}
    views = spec["views"]
    if len(views) != 1 or views[0].get("display_stack") != FTIR_STACK:
        return {}
    layers = views[0]["layers"]
    if len(layers) < 2:
        return {}
    pairs = {(layer["x_scale"], layer["y_scale"]) for layer in layers}
    if len(pairs) != 1:
        return {}
    (x_id, y_id), = pairs
    scales = {scale["id"]: scale for scale in spec["scales"]}
    x, y = scales[x_id], scales[y_id]
    if x["quantity"] != "wavenumber" or y["quantity"] not in _FTIR_RESPONSES or y["transform"] != "linear":
        return {}
    for layer in layers:
        mapping = science["mappings"].get(layer["id"], {})
        marks = layer["marks"]
        if (layer["role"] != "measurement" or len(marks) != 1 or marks[0]["type"] != "line"
                or "interpolation" in marks[0] or set(layer["mappings"]) != {"x", "y"}
                or layer["mapping_semantics"] != {"x": "wavenumber", "y": y["quantity"]}
                or (mapping.get("x_unit"), mapping.get("y_unit")) != (x["unit"], y["unit"])
                or not isinstance(mapping.get("sample"), str) or not mapping["sample"]):
            return {}
    return {layer["id"]: layer for layer in layers if layer.get("visible", True)}


def verified_ftir_stack_source(binding: dict[str, Any], layer: dict[str, Any], mapping: dict[str, Any]) -> bool:
    """Validate resolved canonical semantic roles before publishing original rows."""
    semantic = binding.get("semantic_task", {})
    resolution = semantic.get("resolution", {})
    axes = resolution.get("axes", {})
    return (semantic.get("intent", {}).get("rule_id") == resolution.get("rule_id") == FTIR_RULE
            and all(axes.get(axis, {}).get("quantity") == layer["mapping_semantics"][axis]
                    and axes.get(axis, {}).get("unit") == mapping[axis + "_unit"] for axis in ("x", "y")))
