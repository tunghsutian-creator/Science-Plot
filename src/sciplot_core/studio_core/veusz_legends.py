"""Add categorical, factorized, direct-label, and impact annotations to Veusz."""

from __future__ import annotations

from typing import Any
from sciplot_core.studio_core.guide_contracts import _categorical_line_contracts
from sciplot_core.studio_core.veusz_guides import _add_veusz_line
from sciplot_core.studio_core.series_request import (
    _veusz_literal_text,
)

from sciplot_core.studio_core.veusz_units import (
    _pt,
)

from sciplot_core.studio_core.legend_contracts import (
    _categorical_component_legend_label_contracts,
    _categorical_component_legend_rect_contracts,
    _curve_factor_legend_label_contracts,
    _curve_factor_legend_condition_rect_contracts,
    _curve_factor_legend_line_contracts,
)


def _add_veusz_categorical_component_legend(
    interface: Any,
    spec: dict[str, Any],
) -> None:
    # Veusz paints graph children in reverse order. Labels are added first so
    # they paint over, rather than under, the segmented colour swatches.
    _add_labels(interface, _categorical_component_legend_label_contracts(spec))
    _add_swatches(interface, _categorical_component_legend_rect_contracts(spec))


def _add_labels(interface: Any, labels: list[dict[str, Any]]) -> None:
    for item in labels:
        interface.Add("label", name=item["name"], autoadd=False)
        interface.To(item["name"])
        interface.Set("positioning", item["positioning"])
        interface.Set("xAxis", item["x_axis"])
        interface.Set("yAxis", item["y_axis"])
        interface.Set("xPos", [float(item["x"])])
        interface.Set("yPos", [float(item["y"])])
        interface.Set("label", _veusz_literal_text(item["label"]))
        interface.Set("alignHorz", item["align"])
        interface.Set("alignVert", item["valign"])
        interface.Set("angle", float(item["angle_degrees"]))
        interface.Set("margin", _pt(float(item["margin_pt"])))
        interface.Set("clip", item["clip"])
        interface.Set("hide", False)
        interface.Set("Text/size", _pt(float(item["text_size_pt"])))
        interface.Set("Text/color", item["text_color"])
        interface.Set("Text/hide", item["text_hide"])
        interface.Set("Background/color", item["background_color"])
        interface.Set(
            "Background/transparency",
            item["background_transparency"],
        )
        interface.Set("Background/hide", item["background_hide"])
        interface.Set("Border/color", item["border_color"])
        interface.Set("Border/width", _pt(float(item["border_width_pt"])))
        interface.Set("Border/style", item["border_style"])
        interface.Set(
            "Border/transparency",
            item["border_transparency"],
        )
        interface.Set("Border/hide", item["border_hide"])
        interface.To("..")


def _add_swatches(interface: Any, swatches: list[dict[str, Any]]) -> None:
    for item in swatches:
        interface.Add("rect", name=item["name"], autoadd=False)
        interface.To(item["name"])
        interface.Set("positioning", item["positioning"])
        interface.Set("xPos", item["xPos"])
        interface.Set("yPos", item["yPos"])
        interface.Set("width", item["width"])
        interface.Set("height", item["height"])
        interface.Set("clip", item["clip"])
        interface.Set("Fill/color", item["fill_color"])
        interface.Set("Fill/hide", item["fill_hide"])
        interface.Set("Fill/transparency", item["fill_transparency"])
        interface.Set("Border/hide", item["border_hide"])
        interface.To("..")


def _add_veusz_curve_factor_legend(
    interface: Any,
    spec: dict[str, Any],
) -> None:
    # Labels are inserted before swatches and data plotters because Veusz
    # paints graph children in reverse tree order.
    _add_labels(interface, _curve_factor_legend_label_contracts(spec))
    _add_swatches(interface, _curve_factor_legend_condition_rect_contracts(spec))
    for item in _curve_factor_legend_line_contracts(spec):
        _add_veusz_line(interface, item)


def _add_veusz_direct_labels(interface: Any, spec: dict[str, Any]) -> None:
    _add_labels(interface, spec["direct_labels"])


def _add_veusz_impact_point_line_error_bars(
    interface: Any,
    categorical: dict[str, Any] | None,
) -> None:
    if (
        not isinstance(categorical, dict)
        or categorical.get("presentation_kind") != "point_line_raw_overlay"
    ):
        return
    for line in _categorical_line_contracts({"categorical": categorical}):
        _add_veusz_line(interface, line)
