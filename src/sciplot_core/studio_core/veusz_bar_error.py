"""Render categorical mean/error bars from the shared bar contract."""

from __future__ import annotations

from typing import Any

from sciplot_core.policy import (
    CATEGORICAL_BAR_FILL_TRANSPARENCY,
    CATEGORICAL_BAR_LINE_WIDTH_PT,
    CATEGORICAL_BAR_WIDTH_FRACTION,
    DEFAULT_PALETTE_COLORS,
    categorical_keyline_color,
)

from sciplot_core.studio_core.legend_contracts import (
    _categorical_grouped_bar_fill_rect_contracts,
)
from sciplot_core.studio_core.guide_contracts import _categorical_line_contracts
from sciplot_core.studio_core.veusz_guides import _add_veusz_line
from sciplot_core.studio_core.veusz_units import _pt


def add_veusz_error_bars(
    interface: Any,
    *,
    spec: dict[str, Any],
    categorical: dict[str, Any] | None,
) -> bool:
    """Render bar/error presentations and report whether one was handled."""

    if categorical is None or categorical.get("presentation_kind") not in {
        "bar_error",
        "grouped_bar_error",
    }:
        return False
    bar_style = (
        categorical.get("visual_style")
        if isinstance(categorical.get("visual_style"), dict)
        else {}
    )
    bar_width = float(
        bar_style.get("bar_width_fraction", CATEGORICAL_BAR_WIDTH_FRACTION)
    )
    bar_groups = [
        group for group in categorical.get("groups", []) if isinstance(group, dict)
    ]
    # Reverse painting makes error bars the top layer, above all keylines.
    lines = _categorical_line_contracts({"categorical": categorical})
    for line in sorted(lines, key=lambda item: item["name"].startswith("categorical_bar_outline_")):
        _add_veusz_line(interface, line)
    line_colors, fill_colors = _bar_colors(bar_groups)
    grouped_bar = categorical.get("presentation_kind") == "grouped_bar_error"
    width = float(bar_style.get("native_barfill", bar_width))
    lengths = tuple(f"category_bar_mean_{i}" for i in range(1, len(bar_groups) + 1))
    if grouped_bar:
        for index, (length, fill, color) in enumerate(zip(lengths, fill_colors, line_colors, strict=True), 1):
            _add_native_bar(
                interface, name=f"categorical_bar_{index}", lengths=(length,), fills=[fill],
                lines=[color], style=bar_style, width=width, hidden=True,
            )
        _add_grouped_bar_fills(interface, spec)
    else:
        _add_native_bar(
            interface, name="categorical_bar", lengths=lengths, fills=fill_colors,
            lines=line_colors, style=bar_style, width=width, hidden=False,
        )
    return True


def _bar_colors(
    bar_groups: list[dict[str, Any]],
) -> tuple[list[str], list[str]]:
    line_colors = [
        str(
            group.get("keyline_color")
            or categorical_keyline_color(group.get("color"))
            or DEFAULT_PALETTE_COLORS[index % len(DEFAULT_PALETTE_COLORS)]
        )
        for index, group in enumerate(bar_groups)
    ]
    fill_colors = [
        str(group.get("fill_color") or group.get("color")
            or DEFAULT_PALETTE_COLORS[index % len(DEFAULT_PALETTE_COLORS)])
        for index, group in enumerate(bar_groups)
    ]
    return line_colors, fill_colors


def _add_native_bar(
    interface: Any, *, name: str, lengths: tuple[str, ...],
    fills: list[str], lines: list[str], style: dict[str, Any],
    width: float, hidden: bool | None,
) -> None:
    """Component stacks use blank keys. Grouped fills use separate rectangles."""
    line_width = _pt(float(style.get("bar_line_width_pt", CATEGORICAL_BAR_LINE_WIDTH_PT)))
    transparency = int(style.get("bar_fill_transparency", CATEGORICAL_BAR_FILL_TRANSPARENCY))
    interface.Add("bar", name=name, autoadd=False)
    interface.To(name)
    interface.Set("direction", "vertical")
    interface.Set("mode", "stacked")
    interface.Set("posn", "category_bar_positions")
    interface.Set("lengths", lengths)
    if hidden is None:
        interface.Set("keys", tuple("" for _ in lengths))
    interface.Set("barfill", width)
    interface.Set("groupfill", 0.75)
    interface.Set("errorstyle", "none")
    if hidden is not None:
        interface.Set("hide", hidden)
    interface.Set(
        "BarFill/fills",
        [
            ("solid", color, False, transparency, "0.5pt", "solid", "5pt", "white", 0, True)
            for color in fills
        ],
    )
    interface.Set(
        "BarLine/lines",
        [("solid", line_width, color, True) for color in lines],
    )
    interface.To("..")


def _add_grouped_bar_fills(interface: Any, spec: dict[str, Any]) -> None:
    for fill in _categorical_grouped_bar_fill_rect_contracts(spec):
        interface.Add("rect", name=fill["name"], autoadd=False)
        interface.To(fill["name"])
        interface.Set("positioning", fill["positioning"])
        interface.Set("xAxis", "x")
        interface.Set("yAxis", "y")
        interface.Set("xPos", fill["xPos"])
        interface.Set("yPos", fill["yPos"])
        interface.Set("width", fill["width"])
        interface.Set("height", fill["height"])
        interface.Set("clip", fill["clip"])
        interface.Set("Fill/color", fill["fill_color"])
        interface.Set("Fill/hide", fill["fill_hide"])
        interface.Set("Fill/transparency", fill["fill_transparency"])
        interface.Set("Border/hide", fill["border_hide"])
        interface.To("..")
