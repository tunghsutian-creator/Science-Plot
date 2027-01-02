"""Deterministic physical grid allocation with decoration-aware plot alignment."""

from __future__ import annotations

import math
from typing import Any

from sciplot_core.plot_document.errors import fail
from sciplot_core.plot_document.validation import validate_wire

from .decorations import (
    DECORATED_AXIS_POLICIES,
    PHYSICAL_PROJECTIONS,
    VISIBLE_POLICIES,
    PT_MM,
    compact_right_power10_budget,
    decoration_budget,
    extra_title_mm,
    guide_size,
    suppression,
)
from .grid import validate_grid_cells
from .schema import layout_schema, resolved_layout_schema


def _allocate(total: float, weights: list[float]) -> list[float]:
    if (
        not math.isfinite(total)
        or total <= 0
        or not weights
        or any(weight <= 0 for weight in weights)
    ):
        fail(
            "figure_layout_no_space",
            "Layout constraints leave no positive panel area.",
            "/layout",
            "positive_dimensions",
        )
    if math.isfinite(sum(weights)) and all(math.isfinite(total * weight) for weight in weights):
        return [total * weight / sum(weights) for weight in weights]
    normalized = [weight / max(weights) for weight in weights]
    return [total * (weight / sum(normalized)) for weight in normalized]


def _validate_grid(layout: dict[str, Any], views: list[dict[str, Any]]) -> None:
    validate_wire(
        {key: layout[key] for key in layout_schema()["properties"]},
        layout_schema(),
        code="figure_layout_invalid",
    )
    validate_grid_cells(layout, [view["id"] for view in views])
    rows, columns = layout["rows"], layout["columns"]
    if len(layout["row_weights"]) != rows or len(layout["column_weights"]) != columns:
        fail(
            "figure_layout_weights",
            "Each grid row and column needs one positive weight.",
            "/composition",
            "weight_count",
        )
    if any(
        type(weight) not in {int, float} or not math.isfinite(weight) or weight <= 0
        for weight in [*layout["row_weights"], *layout["column_weights"]]
    ):
        fail(
            "figure_layout_weights",
            "Grid weights must be finite positive numbers.",
            "/composition",
            "positive_weights",
        )


def _figure_guide(guides: list[dict[str, Any]]) -> dict[str, Any] | None:
    visible = [guide for guide in guides if guide["visible"] and guide.get("view_id") is None]
    if len(visible) > 1:
        fail(
            "figure_layout_guide_capability",
            "This layout version supports one figure-level legend.",
            "/guides",
            "capability",
        )
    return visible[0] if visible else None


def solve_layout(
    layout: dict[str, Any],
    views: list[dict[str, Any]],
    axes: list[dict[str, Any]],
    guides: list[dict[str, Any]] | None = None,
    annotations: list[dict[str, Any]] | None = None,
    panel_margins_mm: dict[str, float] | None = None,
    secondary_axis_policy: str | None = None,
    resolved_margins_mm=None,
    guide_cell: dict[str, int] | None = None,
    axis_defaults: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Resolve millimetres, top-left origin; no native coordinates are accepted."""
    del annotations  # Annotation scientific anchors are resolved by the semantic compiler.
    if secondary_axis_policy not in (None, *DECORATED_AXIS_POLICIES):
        fail(
            "figure_layout_policy_invalid",
            "Unknown secondary-axis layout policy.",
            "/axis_layout_policy",
            "known_policy",
        )
    # The public solver historically defaults omitted spans to one. Closed
    # FigureSpec/assembly wire schemas still require their explicit fields.
    layout = {
        **layout,
        "cells": [{"row_span": 1, "column_span": 1, **cell} for cell in layout["cells"]],
    }
    _validate_grid(layout, views)
    rows, columns = layout["rows"], layout["columns"]
    visible_gutters = secondary_axis_policy in VISIBLE_POLICIES
    radial = {
        v["id"]
        for v in views
        if secondary_axis_policy == PHYSICAL_PROJECTIONS
        and any("spokes" in layer for layer in v["layers"])
    }

    # The domain pass precedes axis text resolution. Honour the same switches
    # there as in the final native frame, without mutating the saved child flags.
    def displayed(axis, *fields):
        return (not visible_gutters or axis.get("visible", True)) and any(
            axis.get(k, True) for k in fields
        )

    hidden = suppression(layout, axes)
    by_id = {view["id"]: view for view in views}
    budgets = {
        cell["view_id"]: decoration_budget(
            [axis for axis in axes if axis["view_id"] == cell["view_id"]],
            hidden,
            panel_label_height_mm=float(layout["panel_label_height_mm"]),
            has_label=bool(by_id[cell["view_id"]].get("panel_label")),
        )
        for cell in layout["cells"]
    }
    if panel_margins_mm is not None:
        # Keep the established single bottom/left house frame byte-stable.
        # Additional decorated sides require an explicit semantic allocation:
        # mirror the house decoration minimum, then reserve the conservative
        # axis budget when larger. This occurs before the IR is sealed; native
        # text QA still rejects overflow and the renderer never moves a frame.
        for view_id, budget in budgets.items():
            resolved = {**panel_margins_mm, "min_width": 1.0, "min_height": 1.0}
            sides = (
                (("right", "left"), ("top", "bottom")) if secondary_axis_policy is not None else ()
            )
            for side, opposite in sides:
                decorated = [
                    axis
                    for axis in axes
                    if axis["view_id"] == view_id
                    and axis["side"] == side
                    and axis["visible"]
                    and axis["id"] not in hidden
                    and (axis["ticks"] or axis["label_visible"] and axis["label"])
                ]
                if decorated:
                    required = budget[side]
                    if (
                        secondary_axis_policy == "decorated_secondary_sides_v2"
                        and side == "right"
                        and len(decorated) == 1
                    ):
                        compact = compact_right_power10_budget(decorated[0])
                        if compact is not None:
                            required = compact
                    resolved[side] = max(resolved[side], panel_margins_mm[opposite], required)
            for axis in axes:
                if axis["view_id"] == view_id and axis["id"] not in hidden:
                    side = axis["side"]
                    resolved[side] = max(
                        resolved[side], panel_margins_mm[side] + extra_title_mm(axis, 0)
                    )
            view = by_id[view_id]
            if "coordinate" in view or "media" in view:
                # The projection owns the space for its labels. The grid only
                # reserves panel headings, never a second Cartesian axis gutter.
                resolved.update(left=0.0, right=0.0, bottom=0.0)
                if not view.get("panel_label"):
                    resolved["top"] = 0.0
            elif view_id not in radial:
                local_axes = (
                    (a for a in axes if a["view_id"] == view_id)
                    if axes or not visible_gutters
                    else view["axes"]
                )
                for axis in local_axes:
                    if displayed(axis, "label_visible", "tick_labels_visible"):
                        continue
                    side = axis["side"]
                    # Unlabelled marginal scales still need room for ticks
                    # and the end labels on the perpendicular axis.
                    opposite = {"left": "right", "bottom": "top"}.get(side)
                    if opposite:
                        reserve = panel_margins_mm[opposite]
                        if side == "bottom" and "x" in view.get("align", []):
                            style = {**(axis_defaults or {}), **axis["style"]}
                            reserve = 1.5 + PT_MM * max(
                                style["tick_length_pt"], style["font_size_pt"] / 2
                            )
                        resolved[side] = min(resolved[side], reserve)
            # A reference lane shares the host spine. Only the bottom lane
            # owns x labels, so the adjoining edges require no axis gutters.
            if view.get("reference_track"):
                resolved["top"] = 0.0
            if any(
                v.get("reference_track")
                and v["layers"][0]["x_scale"] == view["layers"][0]["x_scale"]
                for v in views
            ):
                cell = next(c for c in layout["cells"] if c["view_id"] == view_id)
                if any(
                    c["row"] == cell["row"] + cell["row_span"]
                    and by_id[c["view_id"]].get("reference_track")
                    and by_id[c["view_id"]]["layers"][0]["x_scale"] == view["layers"][0]["x_scale"]
                    for c in layout["cells"]
                ):
                    resolved["bottom"] = 0.0
            if resolved_margins_mm and view_id in resolved_margins_mm:
                for side, value in zip(
                    ("left", "top", "right", "bottom"), resolved_margins_mm[view_id], strict=True
                ):
                    resolved[side] = max(resolved[side], value)
                resolved.update(min_width=4.0, min_height=4.0)
            budgets[view_id] = resolved
    # Allocate intersecting aligned stacks by drawable span. The early scale
    # budget pass has no resolved axes yet, so read visibility on the view.
    by_plot = layout.get("weight_basis") == "plot"
    if by_plot and panel_margins_mm is not None:
        for cell in layout["cells"]:
            view = by_id[cell["view_id"]]
            reserve = budgets[view["id"]]
            for dim, side in (("x", "bottom"), ("y", "left")):
                if dim not in view.get("align", ()):
                    continue
                axis = next((a for a in view["axes"] if a["side"] == side), None)
                if axis and not displayed(
                    axis, "ticks_visible", "label_visible", "tick_labels_visible"
                ):
                    # Leave room for half of the perpendicular zero label.
                    reserve[side] = 1.65
            decorated = {a["side"] for a in view["axes"] if a.get("visible", True)}
            if cell["row"] and "top" not in decorated and not view.get("panel_label"):
                reserve["top"] = min(reserve["top"], 2.0)
            if cell["column"] + cell["column_span"] < columns and "right" not in decorated:
                reserve["right"] = min(reserve["right"], 2.0)
            side = view.get("mirror_side")
            if side:
                seam = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}[side]
                reserve[seam] = 1.6 if side in ("left", "right") else 0.0
                if side == "left":
                    reserve["left"] = 4.0
            if strip := view.get("facet_strip"):
                if "top" in strip:
                    reserve["top"] = 8.0
                if "right" in strip:
                    reserve["right"] = 8.0
                for side in ("bottom", "left"):
                    axis = next(a for a in view["axes"] if a["side"] == side)
                    if not displayed(axis, "tick_labels_visible", "label_visible"):
                        reserve[side] = 1.8
    # Reserve the visible scalar keys before column alignment. Shared scales
    # use plot widths, so the owner pays for its key only once per column.
    shared_widths = False
    if visible_gutters and len(views) > 1:
        from sciplot_core.plot_grammar.scalar_grids import COLORBAR_RIGHT_MARGIN_MM

        scales = set()
        for view in views:
            for layer in view["layers"]:
                for mark in layer["marks"]:
                    if mark["type"] != "scalar_grid":
                        continue
                    if scale := mark.get("color_scale_id"):
                        shared_widths |= scale in scales
                        scales.add(scale)
                    if mark.get("colorbar_visible", True):
                        budget = budgets[view["id"]]
                        budget["right"] = max(budget["right"], COLORBAR_RIGHT_MARGIN_MM)
    # Shared grid edges use the largest decoration in that row/column.
    horizontal = [
        {
            side: max(
                (
                    budgets[cell["view_id"]][side]
                    for cell in layout["cells"]
                    if cell["column"] + (cell["column_span"] - 1 if side == "right" else 0)
                    == column
                ),
                default=0.0,
            )
            for side in ("left", "right")
        }
        for column in range(columns)
    ]
    vertical = [
        {
            side: max(
                (
                    budgets[cell["view_id"]][side]
                    for cell in layout["cells"]
                    if cell["row"] + (cell["row_span"] - 1 if side == "bottom" else 0) == row
                ),
                default=0.0,
            )
            for side in ("top", "bottom")
        }
        for row in range(rows)
    ]
    margin = {key: float(value) for key, value in layout["outer_margins_mm"].items()}
    if by_plot:
        from .placements import outer_colorbar
        from sciplot_core.plot_grammar.scalar_grids import COLORBAR_RIGHT_MARGIN_MM

        if any(outer_colorbar(v) for v in views):
            margin["right"] += COLORBAR_RIGHT_MARGIN_MM
    guide = _figure_guide(guides or [])
    guide_width, guide_height = guide_size(guide) if guide else (0.0, 0.0)
    guide_side = str(guide["location"]) if guide else ""
    if guide and guide_side not in {"top", "bottom", "left", "right"}:
        fail(
            "figure_layout_guide_location",
            "Figure legends need a figure-edge location.",
            "/guides",
            "guide_scope",
        )
    if guide:
        margin[guide_side] += (
            guide_height if guide_side in {"top", "bottom"} else guide_width
        ) + 2.0
    width = float(layout["width_mm"])
    x_gap, y_gap = float(layout["gap_x_mm"]), float(layout["gap_y_mm"])
    widths = _allocate(
        width - margin["left"] - margin["right"] - (columns - 1) * x_gap, layout["column_weights"]
    )
    minimum_heights = [
        max(
            float(layout["panel_min_height_mm"]),
            max(
                (
                    budgets[cell["view_id"]]["min_height"]
                    + vertical[row]["top"]
                    + vertical[row]["bottom"]
                    for cell in layout["cells"]
                    if cell["row"] == row and cell["row_span"] == 1
                ),
                default=0.0,
            ),
        )
        for row in range(rows)
    ]
    if layout["height_mm"] == "auto":
        # Grow the grid without violating row ratios or minimum decoration sizes.
        unit = max(minimum_heights[row] / layout["row_weights"][row] for row in range(rows))
        for cell in layout["cells"]:
            row, span = cell["row"], cell["row_span"]
            required = (
                budgets[cell["view_id"]]["min_height"]
                + vertical[row]["top"]
                + vertical[row + span - 1]["bottom"]
                - (span - 1) * y_gap
            )
            unit = max(unit, required / sum(layout["row_weights"][row : row + span]))
        heights = [unit * weight for weight in layout["row_weights"]]
        height = sum(heights) + margin["top"] + margin["bottom"] + (rows - 1) * y_gap
    else:
        height = float(layout["height_mm"])
        heights = _allocate(
            height - margin["top"] - margin["bottom"] - (rows - 1) * y_gap, layout["row_weights"]
        )
    # Shared stacks weight drawable spans, leaving axis gutters in physical units.
    for sizes, edges, weights, dimension in (
        (widths, horizontal, layout["column_weights"], "y"),
        (heights, vertical, layout["row_weights"], "x"),
    ):
        if len(sizes) > 1 and (
            by_plot
            or (shared_widths and dimension == "y")
            or (
                len(layout["cells"]) == len(sizes)
                and all(dimension in by_id[c["view_id"]].get("align", []) for c in layout["cells"])
            )
        ):
            fixed = [sum(e.values()) for e in edges]
            spans = _allocate(sum(sizes) - sum(fixed), weights)
            sizes[:] = [n + g for n, g in zip(spans, fixed, strict=True)]
    panels = []
    for cell in layout["cells"]:
        row, column, view_id = cell["row"], cell["column"], cell["view_id"]
        row_span, column_span = cell["row_span"], cell["column_span"]
        cell_width = sum(widths[column : column + column_span]) + (column_span - 1) * x_gap
        cell_height = sum(heights[row : row + row_span]) + (row_span - 1) * y_gap
        x = margin["left"] + sum(widths[:column]) + column * x_gap
        y = margin["top"] + sum(heights[:row]) + row * y_gap
        left, right = horizontal[column]["left"], horizontal[column + column_span - 1]["right"]
        top, bottom = vertical[row]["top"], vertical[row + row_span - 1]["bottom"]
        if "coordinate" in by_id[view_id]:
            # Private projected dimensions cannot share Cartesian spines.
            left, top, right, bottom = (
                budgets[view_id][side] for side in ("left", "top", "right", "bottom")
            )
        plot = [x + left, y + top, cell_width - left - right, cell_height - top - bottom]
        if view_id in radial:
            # Even explicit/resolved margins cannot stretch a radial projection.
            from .placements import inscribe

            plot = inscribe(*plot, 1)
        if plot[2] < budgets[view_id]["min_width"] or plot[3] < budgets[view_id]["min_height"]:
            fail(
                "figure_layout_no_space",
                "Figure dimensions cannot contain resolved axis decorations and positive plot areas.",
                "/layout",
                "decoration_space",
                view_id=view_id,
                available_plot_mm=plot[2:],
                minimum_plot_mm=[budgets[view_id]["min_width"], budgets[view_id]["min_height"]],
            )
        label_height = (
            top if panel_margins_mm is not None else float(layout["panel_label_height_mm"])
        )
        label = [x + 1.0, y + label_height * 0.5] if by_id[view_id].get("panel_label") else None
        panels.append(
            {
                "view_id": view_id,
                "row": row,
                "column": column,
                "cell_mm": [x, y, cell_width, cell_height],
                "plot_mm": plot,
                "panel_label_mm": label,
                "suppressed_axis_ids": sorted(
                    axis["id"]
                    for axis in axes
                    if axis["view_id"] == view_id and axis["id"] in hidden
                ),
            }
        )
    guide_bounds = None
    if guide_cell is not None:
        row, column = guide_cell["row"], guide_cell["column"]
        if (
            guide
            or not (0 <= row < rows and 0 <= column < columns)
            or any(
                c["row"] <= row < c["row"] + c["row_span"]
                and c["column"] <= column < c["column"] + c["column_span"]
                for c in layout["cells"]
            )
        ):
            raise ValueError("The shared legend needs an unoccupied grid cell.")
        guide_bounds = [
            margin["left"] + sum(widths[:column]) + column * x_gap,
            margin["top"] + sum(heights[:row]) + row * y_gap,
            widths[column],
            heights[row],
        ]
    if guide:
        original = layout["outer_margins_mm"]
        guide_bounds = {
            "top": [(width - guide_width) / 2, original["top"], guide_width, guide_height],
            "bottom": [
                (width - guide_width) / 2,
                height - original["bottom"] - guide_height,
                guide_width,
                guide_height,
            ],
            "left": [original["left"], (height - guide_height) / 2, guide_width, guide_height],
            "right": [
                width - original["right"] - guide_width,
                (height - guide_height) / 2,
                guide_width,
                guide_height,
            ],
        }[guide_side]
        if (
            guide_width > width - original["left"] - original["right"]
            or guide_height > height - original["top"] - original["bottom"]
        ):
            fail(
                "figure_layout_legend_no_space",
                "The figure legend exceeds its available physical bounds.",
                "/guides",
                "legend_space",
            )
    result = {
        "width_mm": width,
        "height_mm": height,
        "panels": panels,
        "gap_x_mm": x_gap,
        "gap_y_mm": y_gap,
        "figure_guide_bounds_mm": guide_bounds,
    }
    validate_wire(
        result,
        resolved_layout_schema(allow_empty="sparse" in layout.get("capabilities", [])),
        code="figure_layout_invalid",
    )
    return result
