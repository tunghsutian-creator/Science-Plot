"""Render categorical stacked-component bars in Veusz."""

from __future__ import annotations

from typing import Any

from sciplot_core.policy import CATEGORICAL_BAR_WIDTH_FRACTION
from sciplot_core.studio_core.guide_contracts import _categorical_line_contracts
from sciplot_core.studio_core.veusz_bar_error import _add_native_bar
from sciplot_core.studio_core.veusz_guides import _add_veusz_line


def add_veusz_stacked_bars(
    interface: Any,
    categorical: dict[str, Any] | None,
) -> None:
    """Render a stacked-components contract as one native bar plotter."""

    if (
        categorical is None
        or categorical.get("presentation_kind") != "stacked_components"
    ):
        return
    bar_style = (
        categorical.get("visual_style")
        if isinstance(categorical.get("visual_style"), dict)
        else {}
    )
    bar_width = float(
        bar_style.get("bar_width_fraction", CATEGORICAL_BAR_WIDTH_FRACTION)
    )
    for outline in _categorical_line_contracts({"categorical": categorical}):
        _add_veusz_line(interface, outline)
    lengths = []
    fills = []
    keylines = []
    groups = (item for item in categorical.get("groups", []) if isinstance(item, dict))
    for group_index, group in enumerate(groups, start=1):
        components = (item for item in group.get("components", []) if isinstance(item, dict))
        for index, component in enumerate(components, start=1):
            lengths.append(f"category_bar_component_{group_index}_{index}")
            fills.append(str(component["fill_color"]))
            keylines.append(str(component["keyline_color"]))
    _add_native_bar(
        interface, name="categorical_bar", lengths=tuple(lengths), fills=fills,
        lines=keylines, style=bar_style, width=bar_width, hidden=None,
    )
