"""Geometry for newly rendered categorical figures."""

from sciplot_core.policy.categorical import CATEGORICAL_BAR_WIDTH_FRACTION, categorical_slot_width_mm


CATEGORICAL_BOX_FILL_FRACTION = CATEGORICAL_BAR_WIDTH_FRACTION


def categorical_box_width_mm(*, category_count: int, figure_width_mm: float) -> float:
    slot = categorical_slot_width_mm(category_count=category_count, figure_width_mm=figure_width_mm)
    return slot * CATEGORICAL_BOX_FILL_FRACTION


def categorical_bar_slot_scale(category_count: int) -> float:
    """Keep bars and pair gaps within their four-category reference width."""
    return min(max(category_count, 1), 4) / 4.0
