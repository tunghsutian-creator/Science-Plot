"""Geometry for newly rendered categorical figures."""

from sciplot_core.policy.categorical import (
    CATEGORICAL_BAR_WIDTH_FRACTION,
    CATEGORICAL_GROUPED_BAR_WIDTH_FRACTION,
    categorical_component_fill_color,
    categorical_slot_width_mm,
)


CATEGORICAL_BOX_FILL_FRACTION = CATEGORICAL_BAR_WIDTH_FRACTION


def categorical_box_width_mm(*, category_count: int, figure_width_mm: float) -> float:
    slot = categorical_slot_width_mm(category_count=category_count, figure_width_mm=figure_width_mm)
    return slot * CATEGORICAL_BOX_FILL_FRACTION


def categorical_bar_slot_scale(category_count: int) -> float:
    """Keep bars and pair gaps within their four-category reference width."""
    return min(max(category_count, 1), 4) / 4.0


def summary_bar_width(category_count: int, condition_count: int) -> float:
    """Match the narrow reference bar, including figures with fewer than four samples."""
    width = CATEGORICAL_GROUPED_BAR_WIDTH_FRACTION / max(condition_count - 1, 1)
    return width * categorical_bar_slot_scale(category_count)


def summary_bar_fill(root: str, condition_index: int, condition_count: int) -> str:
    """Use the light sample tone alone, or the light-to-dark sequence for pairs."""
    count = max(condition_count, 2)
    return categorical_component_fill_color(
        root, component_index=count - 1 - condition_index, component_count=count,
    )
