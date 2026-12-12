"""Build categorical and factorized legend specifications."""

from __future__ import annotations

import re
from typing import Any
from sciplot_core.plot_layout.decorations import text_width_mm
from sciplot_core.policy import (
    FACTOR_CURVE_LEGEND_CONDITION_LABEL_ALIGNS,
    FACTOR_CURVE_LEGEND_CONDITION_LABEL_X_FRACTIONS,
    FACTOR_CURVE_LEGEND_CONDITION_SWATCH_X,
    FACTOR_CURVE_LEGEND_CONDITION_SWATCH_HEIGHT_FRACTION,
    FACTOR_CURVE_LEGEND_ENTRY_Y_FRACTIONS,
    FACTOR_CURVE_LEGEND_FORMULA_COLUMN_X_FRACTIONS,
    FACTOR_CURVE_LEGEND_FORMULA_ENTRY_Y_FRACTION,
    FACTOR_CURVE_LEGEND_FORMULA_LABEL_GAP_FRACTION,
    FACTOR_CURVE_LEGEND_FORMULA_SWATCH_LENGTH_FRACTION,
    FACTOR_CURVE_LEGEND_TITLE_X_FRACTION,
    FACTOR_CURVE_LEGEND_TITLE_Y_FRACTION,
    UNIFIED_FOREGROUND_COLOR,
)
from sciplot_core.studio_render.models import (
    StudioSeries,
    _VeuszStyleContract,
)
from sciplot_core.studio_render.categorical_groups import (
    _factorized_curve_grid,
)


def _factor_condition_display_label(value: str) -> str:
    text = str(value).strip()
    match = re.search(r"(?<!\w)(\d+(?:\.\d+)?\s*%)", text)
    return match.group(1).replace(" ", "") if match is not None else text


def _curve_factor_legend_spec(
    series: list[StudioSeries],
    *,
    template_id: str,
    style: _VeuszStyleContract,
    mode: str,
    offset: tuple[float, float] = (0.0, 0.0),
) -> dict[str, Any] | None:
    """Build two independent legend groups for a complete curve factor grid."""

    grid = _factorized_curve_grid(series, template_id=template_id)
    if grid is None:
        return None
    dx, dy = offset
    formulas = [str(value) for value in grid["formula_order"]]
    conditions = [str(value) for value in grid["condition_order"]]
    combinations = grid["combinations"]
    condition_entries: list[dict[str, Any]] = []
    for condition_index, condition in enumerate(conditions):
        references = [combinations[(formula, condition)] for formula in formulas]
        swatch_x = FACTOR_CURVE_LEGEND_CONDITION_SWATCH_X[condition_index]
        condition_entries.append(
            {
                "name": f"curve_factor_condition_{condition_index + 1}",
                "label": _factor_condition_display_label(condition),
                "source_label": condition,
                "colors": [str(reference.color) for reference in references],
                "swatch_left_fraction": swatch_x[0] + dx,
                "swatch_width_fraction": (swatch_x[1] - swatch_x[0]),
                "swatch_height_fraction": (
                    FACTOR_CURVE_LEGEND_CONDITION_SWATCH_HEIGHT_FRACTION
                ),
                "label_x_fraction": (
                    FACTOR_CURVE_LEGEND_CONDITION_LABEL_X_FRACTIONS[condition_index]
                    + dx
                ),
                "label_align": (
                    FACTOR_CURVE_LEGEND_CONDITION_LABEL_ALIGNS[condition_index]
                ),
                "y_fraction": FACTOR_CURVE_LEGEND_ENTRY_Y_FRACTIONS[condition_index]
                + dy,
            }
        )
    formula_entries: list[dict[str, Any]] = []
    dark_condition = conditions[-1]
    columns = FACTOR_CURVE_LEGEND_FORMULA_COLUMN_X_FRACTIONS
    row_width = (columns[1] - columns[0]) * len(columns)
    for formula_index, formula in enumerate(formulas):
        reference = combinations[(formula, dark_condition)]
        x_start = dx + columns[0] + formula_index * row_width / len(formulas)
        formula_entries.append(
            {
                "name": f"curve_factor_formula_{formula_index + 1}",
                "label": formula,
                "source_label": formula,
                "color": reference.color,
                "line_style": "solid",
                "line_width_pt": style.line_width_pt,
                "x_start_fraction": x_start,
                "x_end_fraction": (
                    x_start + FACTOR_CURVE_LEGEND_FORMULA_SWATCH_LENGTH_FRACTION
                ),
                "label_x_fraction": (
                    x_start
                    + FACTOR_CURVE_LEGEND_FORMULA_SWATCH_LENGTH_FRACTION
                    + FACTOR_CURVE_LEGEND_FORMULA_LABEL_GAP_FRACTION
                ),
                "y_fraction": FACTOR_CURVE_LEGEND_FORMULA_ENTRY_Y_FRACTION + dy,
            }
        )
    return {
        "presentation_kind": "factorized_curve",
        "native_key": False,
        "mode": mode,
        "factor_order": ["condition", "formula"],
        "formula_color_binding": "control_first_categorical_root",
        "formula_line_style_binding": "solid",
        "condition_tone_binding": "ordered_opaque_light_dark",
        "condition_swatch_kind": "segmented_formula_colors",
        "row_alignment": "edge_aligned_to_formula_row",
        "block_left_x_fraction": FACTOR_CURVE_LEGEND_FORMULA_COLUMN_X_FRACTIONS[0] + dx,
        "block_right_x_fraction": FACTOR_CURVE_LEGEND_CONDITION_LABEL_X_FRACTIONS[-1]
        + dx,
        "label_text_size_pt": style.legend_font_size_pt,
        "label_text_color": UNIFIED_FOREGROUND_COLOR,
        "groups": [
            {
                "id": "condition",
                "title": "Weight reduction",
                "title_x_fraction": FACTOR_CURVE_LEGEND_TITLE_X_FRACTION + dx,
                "title_y_fraction": FACTOR_CURVE_LEGEND_TITLE_Y_FRACTION + dy,
                "title_align": "left",
                "entries": condition_entries,
            },
            {
                "id": "formula",
                "title": "",
                "entries": formula_entries,
            },
        ],
    }


def factor_legend_bounds(
    legend: dict[str, Any],
    footprint: dict[str, float | int],
) -> tuple[float, float, float, float]:
    """Bound the labels, tone swatches and sample lines the two-factor key paints."""
    width, height = footprint["graph_width_mm"], footprint["graph_height_mm"]
    font = legend["label_text_size_pt"]
    half_height = footprint["font_height_mm"] / (2 * height)
    bounds: list[tuple[float, float, float, float]] = []

    def label(text: str, x: float, y: float, align: str) -> None:
        span = text_width_mm(text, font) / width
        left = x - span if align == "right" else x
        bounds.append((left, left + span, y - half_height, y + half_height))

    for group in legend["groups"]:
        if group["title"]:
            label(
                group["title"],
                group["title_x_fraction"],
                group["title_y_fraction"],
                group["title_align"],
            )
        for entry in group["entries"]:
            y = entry["y_fraction"]
            label(
                entry["label"],
                entry["label_x_fraction"],
                y,
                entry.get("label_align", "left"),
            )
            if "swatch_left_fraction" in entry:
                left = entry["swatch_left_fraction"]
                h = entry["swatch_height_fraction"] / 2
                bounds.append(
                    (left, left + entry["swatch_width_fraction"], y - h, y + h)
                )
            else:
                bounds.append(
                    (entry["x_start_fraction"], entry["x_end_fraction"], y, y)
                )
    return (
        min(b[0] for b in bounds),
        max(b[1] for b in bounds),
        min(b[2] for b in bounds),
        max(b[3] for b in bounds),
    )


def curve_legend_placement(
    series: list[StudioSeries],
    options: dict[str, Any],
    *,
    template_id: str,
    factor_labels: bool,
) -> dict[str, Any]:
    """Score the same painted block that the native writer will translate."""
    from sciplot_core.policy import (
        DEFAULT_LEGEND_CURVE_CLEARANCE_MM,
        DEFAULT_LEGEND_EDGE_PADDING_MM,
    )
    from sciplot_core.rendering_contract.current_inside_best import score_inside_best
    from sciplot_core.studio_render.axis_contract import _veusz_axis_contract
    from sciplot_core.studio_render.legend_placement import (
        _auto_inside_legend_placement,
        _legend_curve_samples,
        _legend_footprint,
    )
    from sciplot_core.studio_render.style_contract import _veusz_style_contract

    legend = (
        _curve_factor_legend_spec(
            series,
            template_id=template_id,
            style=_veusz_style_contract(options),
            mode="auto",
        )
        if factor_labels
        else None
    )
    if legend is None:
        return _auto_inside_legend_placement(series, options, template_id=template_id)
    footprint = _legend_footprint(series, options)
    left, right, bottom, top = factor_legend_bounds(legend, footprint)
    footprint.update(
        box_width_mm=(right - left) * footprint["graph_width_mm"],
        box_height_mm=(top - bottom) * footprint["graph_height_mm"],
        rows=3,
        columns=1,
    )
    axis = _veusz_axis_contract(options, template_id=template_id, series=series)
    samples = _legend_curve_samples(series, options, axis_contract=axis)
    placement = score_inside_best(
        samples,
        footprint,
        edge_padding_mm=float(
            options.get("legend_edge_padding_mm") or DEFAULT_LEGEND_EDGE_PADDING_MM
        ),
        clearance_mm=float(
            options.get("legend_curve_clearance_mm")
            or DEFAULT_LEGEND_CURVE_CLEARANCE_MM
        ),
    )
    placement.update(
        method="factorized_curve_physical_clearance_v1",
        factor_legend_origin=[left, bottom],
    )
    return placement
