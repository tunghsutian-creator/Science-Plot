"""Construct fresh single-view FigureSpec v4 values for new managed figures.

Only creation selects the current writer. Readers, exporters and replay use the
binding and fully materialized geometry stored on their input documents.
"""

from collections.abc import Iterable
from typing import Any

from sciplot_core.rendering_contract.registry import writer_binding
from .domain_values import CURRENT_VIEW_V3

_MAIN_VIEW = "view:main"


def view_legend(
    *,
    view_id: str = _MAIN_VIEW,
    visible: bool = True,
    location: str = "inside-best",
    columns: int | str = 1,
) -> dict[str, Any]:
    return {
        "id": "guide:legend",
        "type": "legend",
        "scope": "view",
        "view_id": view_id,
        "layer_ids": [],
        "order": [],
        "labels": {},
        "visible": visible,
        "location": location,
        "columns": 1 if columns == "auto" else columns,
        "style": {},
    }


def single_view_figure(
    *,
    scales: Iterable[dict[str, Any]],
    axes: Iterable[dict[str, Any]],
    layers: list[dict[str, Any]],
    guides: list[dict[str, Any]],
    layout: dict[str, Any] | None = None,
    domain_semantics: str = CURRENT_VIEW_V3,
    view_id: str = _MAIN_VIEW,
    figure_id: str = "figure:main",
    binding: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Take ownership of the authored layers. Omitted domain semantics stay absent."""
    for layer in layers:
        layer.setdefault("binding_id", layer["dataset_id"])
    view: dict[str, Any] = {
        "id": view_id,
        "panel_label": None,
        "style": {},
        "container": {},
        "axes": list(axes),
        "layers": layers,
    }
    cell = {"view_id": view_id, "row": 0, "column": 0, "row_span": 1, "column_span": 1}
    return {
        "kind": "sciplot_figure_spec",
        "schema_version": 4,
        "id": figure_id,
        "rendering_contract": writer_binding() if binding is None else binding,
        "domain_semantics": domain_semantics,
        "scales": list(scales),
        "views": [view],
        "composition": {
            "kind": "single",
            "rows": 1,
            "columns": 1,
            "cells": [cell],
            "column_weights": [1],
            "row_weights": [1],
            "resolve": [],
        },
        "layout": {} if layout is None else layout,
        "theme": {"project": {}, "figure": {}},
        "annotations": [],
        "guides": guides,
    }


def curve_marks(identifier: str, display: dict[str, Any], *, raw: bool) -> list[dict[str, Any]]:
    """Project an already admitted curve display onto its native line and point marks."""
    style: dict[str, Any] = {}
    line: dict[str, Any] = {"id": identifier + ":line", "type": "line", "style": style}
    if "line_width_pt" in display:
        style["line_width_pt"] = display["line_width_pt"]
    if raw or display.get("line_only"):
        return [line]
    marker = {"marker_thin_factor": display.get("marker_every", 1)}
    if display.get("marker_density") == "physical":
        marker["marker_density"] = "physical"
    return [line, {"id": identifier + ":points", "type": "point", "style": marker}]
