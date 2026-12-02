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
