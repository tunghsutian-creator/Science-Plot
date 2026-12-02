"""Visibility of an already retained ordinary measurement, not selection of raw rows."""

from typing import Any

from .legend_intent import ordinary_line_view

SERIES_VISIBLE = "series.visible"


def series_visibility_targets(document: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    """Include each supported closed measurement even while it is user-hidden."""
    view = ordinary_line_view(document, spec)
    if view is None:
        return {}
    return {layer["id"]: {"visible": layer.get("visible", True), "view_id": view["id"]}
            for layer in view["layers"]}


def _physical_display(ir: dict[str, Any]) -> dict[str, dict[str, Any]]:
    # Only project already resolved IR. The existing current-view and legend
    # owners decide geometry, numeric endpoints, ticks, and effective entries.
    return {
        "layers": {layer["id"]: layer.get("visible", True)
                   for view in ir["views"] for layer in view["layers"]},
        "domains": {scale["id"]: scale["domain"] for scale in ir["scales"]},
        "ticks": {axis["id"]: axis["ticks"] for view in ir["views"] for axis in view["axes"]},
        "legends": {
            guide["id"]: {"location": guide["location"], "columns": guide["columns"],
                          "entries": [{key: entry[key] for key in ("layer_id", "label")}
                                      for entry in guide["entries"]] if guide["visible"] else []}
            for guide in ir["guides"]
        },
    }


def series_visibility_effects(before_ir: dict[str, Any], after_ir: dict[str, Any]) -> dict[str, Any]:
    """Project display effects from the exact native-approved pair, never raw data."""
    before, after = _physical_display(before_ir), _physical_display(after_ir)
    return {kind: {key: {"before": known[key], "after": value}
                   for key, value in after[kind].items() if value != known[key]}
            for kind, known in before.items()}
