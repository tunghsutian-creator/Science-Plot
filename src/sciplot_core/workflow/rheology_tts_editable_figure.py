"""Lower a supported prepared TTS figure into the existing editable FigureSpec."""

import re
from typing import Any, NoReturn

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.plot_document.prepared_tts import PREPARED_TTS_ROLES, PREPARED_TTS_RULE, prepared_tts_quantities
from sciplot_core.plot_engine.prepared_tts_sources import prepared_tts_binding, require_supported_tts_uncertainty
from sciplot_core.plot_grammar import validate_figure_spec
from sciplot_core.plot_grammar.styles import STYLE_FIELDS
from sciplot_core.policy import UNIFIED_PANEL_LABEL_SIZE_PT
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.rendering_contract import contract_value, resolved_style_defaults
from sciplot_core.rendering_contract.current_ticks import log_minor_ticks
from sciplot_core.rendering_contract.registry import writer_binding
from sciplot_core.studio_render.categorical_values import _veusz_axis_label
from sciplot_core.style_values import normalize_line_style

_TEMPLATE = "prepared-tts-editable-v1"
_LEGEND = {"upper_left": "top-left", "top_left": "top-left", "upper_right": "top-right",
           "top_right": "top-right", "lower_left": "bottom-left", "bottom_left": "bottom-left",
           "lower_right": "bottom-right", "bottom_right": "bottom-right", "inside_best": "bottom-right"}


def _unsupported(figure: str, field: str, **detail: Any) -> NoReturn:
    raise EngineError("prepared_tts_presentation_unsupported",
                      "The selected prepared figure has presentation outside the editable subset; keep the native suite.",
                      figure_id=figure, field=field, **detail)


def _overrides(kind: str, value: dict[str, Any], house: dict[str, Any], *, index: int = 0) -> dict[str, Any]:
    defaults = resolved_style_defaults(kind, binding=house, series_index=index)
    return {name: setting for name, setting in value.items() if defaults.get(name) != setting}


def _axis(figure: str, axis: str, compiled: dict[str, Any], panel_style: dict[str, Any],
          quantity: str, house: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    transform = compiled["scale"]
    notation = {"Auto": "general", "%Ve": "power10"}.get(compiled["tick_format"])
    ticks = compiled["ticks"]
    show_ticks = compiled.get("show_ticks", True)
    if (transform not in {"linear", "log"} or notation is None or compiled.get("reverse")
            or compiled.get("mode", "numeric") != "numeric"
            or compiled.get("category_labels") or compiled.get("category_positions")
            or show_ticks and not 2 <= len(ticks) <= 12
            or compiled["label_size_pt"] != compiled["tick_label_size_pt"]):
        _unsupported(figure, f"axes.{axis}")
    low, high = compiled["min"], compiled["max"]
    if show_ticks and compiled["minor_ticks"] != log_minor_ticks(
            low, high, scale=transform, major_ticks=tuple(ticks),
            multipliers=tuple(contract_value("axis.log_minor_multipliers", house))):
        _unsupported(figure, f"axes.{axis}.minor_ticks")
    scale = {"id": f"scale:{axis}", "dimension": axis, "transform": transform, "domain": [low, high],
             "direction": "ascending", "unit": "rad/s" if axis == "x" else "Pa", "quantity": quantity}
    style = _overrides("axis", {
        "font_family": panel_style["font_family"], "font_size_pt": compiled["label_size_pt"],
        "color": compiled["foreground_color"], "line_width_pt": compiled["line_width_pt"],
        "major_tick_width_pt": compiled["major_tick_width_pt"], "tick_length_pt": compiled["major_tick_length_pt"],
        "minor_tick_width_pt": compiled["minor_tick_width_pt"], "minor_tick_length_pt": compiled["minor_tick_length_pt"],
        "minor_tick_count": compiled["minor_tick_count"], "minor_ticks_visible": show_ticks,
        "label_padding_pt": panel_style["axes_labelpad_pt"], "tick_label_padding_pt": panel_style[f"{axis}tick_major_pad_pt"],
    }, house)
    style["tick_notation"] = notation
    # Reuse the old route's literal unit typography before FigureSpec's text
    # boundary; a formatted Veusz expression is not a plain semantic label.
    label = _veusz_axis_label(compiled["label"])
    subscripts = ("T",) if quantity == "reduced_angular_frequency" else ("red",) if quantity == "storage_modulus" else ()
    chunks = re.split(r"(_\{(?:T|red)\})", label) if subscripts else [label]
    runs = []
    for chunk in filter(None, chunks):
        if chunk.startswith("_{") and chunk.endswith("}") and chunk[2:-1] in subscripts:
            runs.append({"text": chunk[2:-1], "italic": False, "subscript": True})
        else:
            if any(character in chunk for character in "\\^_{}"):
                _unsupported(figure, f"axes.{axis}.label")
            runs.append({"text": chunk, "italic": False})
    label = "".join(run["text"] for run in runs)

    # The current house substitutes its own log count only if none was explicit.
    if transform == "log" and compiled["minor_tick_count"] != contract_value("axis.log_minor_tick_count", house):
        style["minor_tick_count"] = compiled["minor_tick_count"]
    return scale, {"id": f"axis:{axis}", "scale_id": scale["id"], "side": "bottom" if axis == "x" else "left",
                   "label": label, **({"label_runs": runs} if any(run.get("subscript") for run in runs) else {}), "visible": True, "label_visible": bool(label),
                   "ticks": list(ticks) if show_ticks else [], "style": style}


def _marks(figure: str, layer_id: str, series: dict[str, Any], panel_style: dict[str, Any],
           house: dict[str, Any], index: int) -> list[dict[str, Any]]:
    from sciplot_core.studio_core.series_encoding_contract import series_encoding_from_spec

    encoding = series_encoding_from_spec(series, style=panel_style)
    line, marker = encoding["line"], encoding["marker"]
    if (series["kind"] != "curve" or line["visible"] != (series["role"] == "measured_curve")
            or marker["shape"] not in STYLE_FIELDS["point"]["marker"]["enum"]
            or not marker["line_visible"] or not marker["fill_visible"]
            or marker["line_color"] != marker["fill_color"] or marker["line_alpha"] != marker["fill_alpha"]):
        _unsupported(figure, "series.encoding", series_id=series["series_id"])
    result = []
    if line["visible"]:
        result.append({"id": layer_id + ":line", "type": "line", "style": _overrides("line", {
            "line_color": line["color"], "line_width_pt": line["width_pt"], "line_opacity": line["alpha"],
            "line_style": normalize_line_style(line["style"]),
        }, house, index=index)})
    result.append({"id": layer_id + ":points", "type": "point", "style": _overrides("point", {
        "marker": marker["shape"], "marker_size_pt": marker["size_pt"], "marker_color": marker["fill_color"],
        "marker_line_width_pt": marker["line_width_pt"], "marker_opacity": marker["fill_alpha"],
        "marker_thin_factor": marker["thin_factor"],
    }, house, index=index)})
    return result


def editable_tts_member(compiled_figure: dict[str, Any], plan_source: dict[str, Any],
                        original_sources: list[dict[str, Any]]) -> dict[str, Any]:
    """Build one group request without choosing data or rendering a figure."""
    figure = compiled_figure["id"]
    require_supported_tts_uncertainty(compiled_figure)
    width, height = compiled_figure["width_mm"], compiled_figure["height_mm"]
    panels = compiled_figure["panels"]
    if len(panels) != 1:
        _unsupported(figure, "panels")
    panel, = panels
    if not panel["standard_frame"] or panel["rect_mm"] != [0, 0, width, height]:
        _unsupported(figure, "panel.frame")
    for field in ("x_tick_labels", "reference_lines", "notes"):
        if panel[field]:
            _unsupported(figure, f"panel.{field}")
    series = panel["series"]
    roles = {item["role"] for item in series}
    if panel.get("template_id") != "point_line" or len(roles) != 1 or not roles.issubset(PREPARED_TTS_ROLES):
        _unsupported(figure, "series.role", roles=sorted(roles))
    house = writer_binding()
    panel_style = panel["style"]
    margins = {side: contract_value(f"frame.{side}_mm", house) for side in ("left", "right", "top", "bottom")}
    if panel_style["margins_mm"] != margins:
        _unsupported(figure, "panel.margins_mm")
    quantities = prepared_tts_quantities(next(iter(roles)))
    scales, axes = zip(*[_axis(figure, axis, panel["axes"][axis], panel_style, quantities[axis], house)
                         for axis in ("x", "y")], strict=True)
    view_id = f"view:{panel['id']}"
    identities = {f"layer:{item['series_id']}": (panel["id"], item["series_id"]) for item in series}
    binding = prepared_tts_binding(plan_source, original_sources, compiled_figure, layers=identities, template_id=_TEMPLATE)
    layers = []
    legend_ids = []
    for index, (layer_id, item) in enumerate(zip(identities, series, strict=True)):
        label = item["legend_key"]
        if label:
            legend_ids.append(layer_id)
        layers.append({"id": layer_id, "dataset_id": binding["slots"][layer_id]["x"]["source_id"],
                       "mappings": {"x": "x", "y": "y"}, "mapping_semantics": quantities,
                       "x_scale": "scale:x", "y_scale": "scale:y",
                       "marks": _marks(figure, layer_id, item, panel_style, house, index),
                       "role": item["role"], "label": item["label"], "visible": True,
                       "legend": {"visible": bool(label), "label": label},
                       # The earlier native series paints in front of its later siblings.
                       "z_order": len(series) - index, "style": {}})
    guides = []
    if panel["legend"] and legend_ids:
        mode = str(panel["legend"]).strip().casefold()
        if mode not in _LEGEND:
            _unsupported(figure, "panel.legend", mode=mode)
        guides.append({"id": "guide:legend", "type": "legend", "scope": "view", "view_id": view_id,
                       "layer_ids": legend_ids, "order": legend_ids, "labels": {}, "visible": True,
                       "location": _LEGEND[mode], "columns": 1, "style": _overrides("legend", {
                           "font_family": panel_style["font_family"], "font_size_pt": panel_style["legend_font_size_pt"],
                           "frame_visible": panel_style["legend_frameon"],
                       }, house)})
    title = panel["title"]
    if any(character in title for character in "\\^_{}"):
        _unsupported(figure, "panel.title")
    annotations = [{"id": "annotation:title", "space": "figure", "x": margins["left"] / width, "y": 4 / height,
                    "text": title, "visible": True, "style": {"font_family": "Arial", "font_size_pt": UNIFIED_PANEL_LABEL_SIZE_PT,
                    "font_weight": "bold", "color": "#000000", "align_h": "left", "align_v": "bottom"}}] if title else []
    spec = validate_figure_spec({"kind": "sciplot_figure_spec", "schema_version": 2, "id": "figure:" + figure,
        "scales": list(scales), "views": [{"id": view_id, "panel_label": None, "style": {}, "axes": list(axes), "layers": layers}],
        "composition": {"kind": "single", "rows": 1, "columns": 1,
                        "cells": [{"view_id": view_id, "row": 0, "column": 0, "row_span": 1, "column_span": 1}],
                        "column_weights": [1], "row_weights": [1], "resolve": []},
        "layout": {"width_mm": width, "height_mm": height}, "rendering_contract": house,
        "theme": {"project": {}, "figure": {}}, "guides": guides, "annotations": annotations})
    return {"idempotency_key": "prepared-tts:" + canonical_json_sha256([plan_source["sha256"], figure]),
            "storage": "project_store_v2", "rule_id": PREPARED_TTS_RULE, "data_binding": binding,
            "template_definition": {"kind": "sciplot_figure_template", "schema_version": 2,
                                    "template_id": _TEMPLATE, "figure_spec": spec}}
