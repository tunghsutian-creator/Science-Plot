"""One verified workbook packet projects both editable flexural figures."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict
from pathlib import Path
from typing import Any, TYPE_CHECKING

from sciplot_core.policy.current_categorical_geometry import CATEGORICAL_BOX_FILL_FRACTION
from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.mechanical_figure_contract import mechanical_figure_contract, mechanical_statistics_method
from sciplot_core.plot_document.flexural import FIGURE_IDS, RULE, layer_id, source_id
from sciplot_core.plot_grammar.boxplots import box_summary
from sciplot_core.policy import (
    CATEGORICAL_BOX_LINE_WIDTH_PT, UNIFIED_FOREGROUND_COLOR,
    TENSILE_AXIS_PADDING_FRACTION, UNIFIED_MARKER_SIZE_PT, categorical_fill_color, categorical_keyline_color,
    categorical_raw_point_half_spread, categorical_slot_width_mm,
)
from sciplot_core.studio_render.axis_limits import compute_axis_limits
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.rendering_contract.registry import writer_binding
from sciplot_core.studio_render.categorical_values import _deterministic_category_positions
from sciplot_core.studio_render.models import DEFAULT_PALETTE
from sciplot_core.studio_render.readability_defaults import compact_mechanical_axis

if TYPE_CHECKING:
    from sciplot_core.semantic_sources.curated_mechanical_workbooks import CuratedMechanicalWorkbook

_FACTS: ContextVar[tuple["CuratedMechanicalWorkbook", ...] | None] = ContextVar("curated_flexural_archive", default=None)
_STRENGTH = "flexural_strength_MPa"
_SELECTION = "curated_flexural_v1"


@contextmanager
def flexural_fact_scope(workbooks: tuple["CuratedMechanicalWorkbook", ...]) -> Iterator[None]:
    """Borrow already parsed workbook facts only during immutable group preparation."""
    token = _FACTS.set(workbooks)
    try:
        yield
    finally:
        _FACTS.reset(token)


def _invalid(message: str) -> EngineError:
    return EngineError("curated_flexural_evidence_mismatch", message)


def _vectors(workbooks: tuple["CuratedMechanicalWorkbook", ...], figure_id: str) -> tuple[
    list[dict[str, Any]], dict[str, Any], dict[str, Any], list[dict[str, Any]], dict[str, Any]
]:
    from sciplot_core.semantic_sources.curated_mechanical_workbooks import REPRESENTATIVE_SHEET, SPECIMEN_SHEET

    if figure_id not in FIGURE_IDS or not workbooks or len({book.sample for book in workbooks}) != len(workbooks):
        raise _invalid("Select a nonempty ordered set of workbooks with distinct exact sample labels.")
    summary = figure_id == FIGURE_IDS[1]
    task = next(task for task in mechanical_figure_contract(RULE).tasks if task.figure_id == figure_id)
    datasets, groups, sources, slots, layers = {}, [], [], {}, []
    width = _width(len(workbooks), summary)
    for i, book in enumerate(workbooks):
        identifier, dataset, center = layer_id(i), source_id(i), float(i + 1)
        color = DEFAULT_PALETTE[i % len(DEFAULT_PALETTE)]
        group: dict[str, Any] = {"layer_id": identifier, "sample": book.sample, "source_id": dataset,
                                "source_sha256": book.sha256, "file_name": book.source.name}
        marks = []
        if summary:
            strength = [column for column in book.metric_columns if column.quantity == _STRENGTH]
            if len(strength) != 1 or strength[0].unit != task.y_unit or book.specimen_column is None:
                raise _invalid("Select one measured flexural strength column in MPa and an original specimen ID column.")
            column = strength[0]
            ys = [dict(item.metrics)[_STRENGTH] for item in book.specimens]
            values = [y for y in ys if y is not None]
            if not values:
                raise _invalid(f"No measured flexural strengths for {book.sample!r}.")
            n = len(values)
            positions = iter(_deterministic_category_positions(center, n, fraction=categorical_raw_point_half_spread(
                box_fill_fraction=CATEGORICAL_BOX_FILL_FRACTION, replicate_count=n,
                category_slot_width_mm=categorical_slot_width_mm(category_count=len(workbooks), figure_width_mm=width)), seed_key=book.sample))
            xs = [next(positions) if y is not None else None for y in ys]
            stats = asdict(box_summary(values))
            group.update(sheet=SPECIMEN_SHEET, strength_column=asdict(column), specimen_column=asdict(book.specimen_column),
                         rows=[{"row_index": item.row_index, "specimen": item.specimen, "strength": y}
                               for item, y in zip(book.specimens, ys, strict=True)],
                         summary={**stats, "n": n, "excluded_count": len(ys) - n, "box_visible": n >= 2})
            columns = {"y": column.column_index}
            marks.append({"id": f"point:{i}", "type": "point", "style": {"marker": "circle",
                          "marker_color": color, "marker_size_pt": UNIFIED_MARKER_SIZE_PT,
                          "marker_thin_factor": 1}})
            if n >= 2:
                marks.append({"id": f"boxplot:{i}", "type": "boxplot", "position": center,
                              "width_data": CATEGORICAL_BOX_FILL_FRACTION,
                              "style": {"fill_color": categorical_fill_color(color), "fill_opacity": 1.,
                                        "border_color": categorical_keyline_color(color),
                                        "border_width_pt": CATEGORICAL_BOX_LINE_WIDTH_PT,
                                        "line_color": UNIFIED_FOREGROUND_COLOR}})
            x_quantity, x_unit, x_label, y_label = "category", "", "Sample", column.header
        else:
            if (book.x_column.unit, book.y_column.unit) != (task.x_unit, task.y_unit):
                raise _invalid("Use measured strain in % and flexural stress in MPa; no displacement, load, or unit conversion.")
            xs, ys = ([item[index] for item in book.curve_rows] for index in (1, 2))
            if not any(a[0] is not None and a[1] is not None and b[0] is not None and b[1] is not None
                       for a, b in zip(zip(xs, ys, strict=True), zip(xs[1:], ys[1:], strict=True), strict=False)):
                raise _invalid(f"No contiguous measured representative curve for {book.sample!r}.")
            group.update(sheet=REPRESENTATIVE_SHEET, x_column=asdict(book.x_column), y_column=asdict(book.y_column),
                         rows=[{"row_index": row, "x": x, "y": y} for row, x, y in book.curve_rows])
            columns = {"x": book.x_column.column_index, "y": book.y_column.column_index}
            x_quantity, x_unit, x_label, y_label = task.x_metric, task.x_unit, book.x_column.header, book.y_column.header
            marks.append({"id": f"line:{i}", "type": "line", "style": {"line_color": color}})
        quantity = task.y_metric
        rows = [row["row_index"] for row in group["rows"]]
        selection = {"sheet": group["sheet"], "header_rows": [0], "data_start_row": rows[0], "data_end_row": rows[-1] + 1}
        if not summary:
            unit_row = book.x_column.unit_row_index
            if unit_row is not None and unit_row == book.y_column.unit_row_index:
                selection["unit_row"] = unit_row
        sources.append({"source_id": dataset, "sha256": book.sha256, "path": str(book.source), "table_selection": selection})
        datasets[dataset] = {"id": dataset,
            "columns": {"x": {"label": x_label, "unit": x_unit, "values": xs},
                        "y": {"label": y_label, "unit": task.y_unit, "values": ys}},
            "provenance": {"sources": [{"source_id": dataset, "sha256": book.sha256, "table_selection": selection,
                                         "column_indices": columns, "rows": rows}], "transforms": []}}
        slots[identifier] = {"series_id": identifier, "sample": book.sample, "x": {"source_id": dataset, "column": "x"},
                             "y": {"source_id": dataset, "column": "y"}, "x_unit": x_unit, "y_unit": task.y_unit}
        layers.append({"id": identifier, "dataset_id": dataset, "mappings": {"x": "x", "y": "y"},
                       "mapping_semantics": {"x": x_quantity, "y": quantity}, "x_scale": "scale:x", "y_scale": "scale:y",
                       "marks": marks, "role": "measurement", "label": book.sample,
                       "legend": {"visible": not summary, "label": book.sample}, "z_order": i, "style": {}})
        groups.append(group)
    evidence = {"version": 1, "role": "specimens" if summary else "representative",
                "figure_id": figure_id, "groups": groups,
                **({"statistics_method": mechanical_statistics_method()} if summary else {})}
    return sources, slots, datasets, layers, evidence


def _width(count: int, summary: bool) -> float:
    return (60. if count <= 4 else 120. if count <= 7 else 180.) if summary else (60. if count <= 4 else 120.)


def _figure(figure_id: str, layers: list[dict[str, Any]], datasets: dict[str, Any]) -> dict[str, Any]:
    task = next(task for task in mechanical_figure_contract(RULE).tasks if task.figure_id == figure_id)
    summary = task.is_summary
    scales, axes = [], []
    for dim, unit, label in [("x", "" if summary else task.x_unit, "Sample" if summary else task.x_label),
                             ("y", task.y_unit, task.y_label)]:
        quantity = layers[0]["mapping_semantics"][dim]
        column = [value for layer in layers for value in datasets[layer["dataset_id"]]["columns"][dim]["values"]
                  if value is not None]
        categorical = summary and dim == "x"
        if categorical:
            bounds, ticks = [.5, len(layers)+.5], list(range(1, len(layers)+1))
        elif summary:
            limits = compute_axis_limits((column,), kind="line")
            assert limits.y_tick_policy is not None
            bounds, ticks = list(limits.ylim), list(limits.y_tick_policy.major_ticks)
        else:
            axis_values = compact_mechanical_axis(column, padding_fraction=TENSILE_AXIS_PADDING_FRACTION)
            assert axis_values is not None
            low, high, ticks_raw = axis_values
            bounds, ticks = [low, high], list(ticks_raw)
        scales.append({"id": f"scale:{dim}", "dimension": dim, "quantity": quantity, "unit": unit, "domain": bounds,
                       "transform": "linear", "direction": "ascending"})
        axes.append({"id": f"axis:{dim}", "scale_id": f"scale:{dim}", "side": "bottom" if dim == "x" else "left",
                     "label": label, "visible": True, "label_visible": True, "ticks": ticks,
                     "style": {}, **({"tick_labels": [layer["label"] for layer in layers]} if categorical else {})})
    return {"kind": "sciplot_figure_spec", "schema_version": 2, "id": "figure:main", "rendering_contract": writer_binding(),
            "scales": scales, "views": [{"id": "view:main", "panel_label": None, "style": {}, "axes": axes, "layers": layers}],
            "composition": {"kind": "single", "rows": 1, "columns": 1, "cells": [{"view_id": "view:main", "row": 0,
                            "column": 0, "row_span": 1, "column_span": 1}], "column_weights": [1], "row_weights": [1], "resolve": []},
            "layout": {"width_mm": _width(len(layers), summary), "height_mm": 55.}, "theme": {"project": {}, "figure": {}},
            "annotations": [], "guides": [{"id": "guide:legend", "type": "legend", "scope": "view", "view_id": "view:main",
                            "layer_ids": [], "order": [], "labels": {}, "visible": not summary, "location": "top-left",
                            "columns": 2 if len(layers) > 8 else 1, "style": {}}]}


def prepare_flexural_figures(
    workbooks: tuple["CuratedMechanicalWorkbook", ...], *, project_file: Path,
) -> dict[str, dict[str, Any]]:
    requests = {}
    for name in FIGURE_IDS:
        sources, slots, data, layers, _ = _vectors(workbooks, name)
        requests[name] = {"idempotency_key": "flexural:" + canonical_json_sha256([str(project_file), name, sources]),
            "rule_id": RULE, "storage": "project_store_v2",
            "template_definition": {"kind": "sciplot_figure_template", "schema_version": 2, "template_id": name,
                                    "figure_spec": _figure(name, layers, data)},
            "data_binding": {"kind": "sciplot_binding", "schema_version": 1, "template_id": name, "data_sources": sources,
                             "slots": slots, "transforms": [], "guards": {}, "provenance": {RULE: {"kind": _SELECTION, "figure_id": name}}}}
    return requests


def resolve_flexural_science(document: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    from sciplot_core.plot_ir.figure_document import figure_spec

    workbooks = _FACTS.get()
    science = document["scientific"]
    selection = science["provenance"]["binding"].get(RULE, {})
    name = selection.get("figure_id")
    if workbooks is None or name not in FIGURE_IDS or selection != {"kind": _SELECTION, "figure_id": name}:
        raise _invalid("Use the reviewed, exact workbook packet for this curated flexural figure.")
    sources, slots, datasets, layers, evidence = _vectors(workbooks, name)
    if (science["data_sources"] != sources or science["mappings"] != slots or science["transforms"]
            or figure_spec(document) != _figure(name, layers, datasets)):
        raise _invalid("The figure declarations differ from the reviewed exact workbook fields.")
    return datasets, evidence
