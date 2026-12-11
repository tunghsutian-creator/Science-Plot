"""Secondary-axis allocation is opt-in presentation; old house geometry survives."""
from copy import deepcopy

import pytest

from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_grammar import merge_figure_spec, split_figure_spec
from sciplot_core.rendering_contract import contract_binding, contract_value
from test_figure_grammar import example, resolve

POLICY = "decorated_secondary_sides_v1"


def dual_figure():
    spec, raw = example()
    spec["rendering_contract"] = contract_binding()
    right = deepcopy(spec["views"][0]["axes"][-1])
    right.update(id="axis:right", side="right", label="Second guide")
    spec["views"][0]["axes"].append(right)
    return spec, raw


def test_axis_allocation_policy_is_optional_lossless_presentation_only():
    plain, _ = dual_figure()
    opted = {**deepcopy(plain), "axis_layout_policy": POLICY}
    science, presentation = split_figure_spec(opted)
    assert science == split_figure_spec(plain)[0]
    assert presentation != split_figure_spec(plain)[1]
    assert merge_figure_spec(science, presentation) == opted
    assert merge_figure_spec(*split_figure_spec(plain)) == plain
    with pytest.raises(DocumentError):
        split_figure_spec({**plain, "axis_layout_policy": "silently_resize_old_projects"})


def test_old_valid_dual_without_policy_retains_exact_house_margins_and_trace():
    spec, raw = dual_figure()
    old = resolve(spec, raw)
    cell, plot = (old["layout"]["panels"][0][key] for key in ("cell_mm", "plot_mm"))
    assert cell[0] + cell[2] - plot[0] - plot[2] == pytest.approx(contract_value("frame.right_mm"))
    assert plot[1] - cell[1] == pytest.approx(contract_value("frame.top_mm"))
    assert "figure:additional_axis_layout" not in old["style_provenance"]
    spec["axis_layout_policy"] = POLICY
    new = resolve(spec, raw)
    new_cell, new_plot = (new["layout"]["panels"][0][key] for key in ("cell_mm", "plot_mm"))
    assert new_cell[0] + new_cell[2] - new_plot[0] - new_plot[2] > contract_value("frame.right_mm")
    trace = new["style_provenance"]["figure:additional_axis_layout"]
    assert trace["policy"] == POLICY
    assert trace["base_margins_mm"]["right"] == contract_value("frame.right_mm")
    assert trace["panels"][0]["margins_mm"]["right"] > trace["base_margins_mm"]["right"]
    assert trace["native_text_verified"] is False


def test_compact_right_decade_axis_preserves_the_house_frame_and_native_axis():
    from test_native_failure_layout import dual_figure as dual_axis_with_layer

    spec, raw = dual_axis_with_layer()
    right = spec["views"][0]["axes"][-1]
    density = next(s for s in spec["scales"] if s["id"] == right["scale_id"])
    density.update(transform="log", domain=[1e6, 1e10])
    raw["raw:A"]["columns"]["column:2"]["values"] = [2e6, 3e7, 1e9]
    right.update(label="Cell density (cm⁻³)",
                 ticks=[1e6, 1e7, 1e8, 1e9, 1e10], style={"tick_notation": "power10"})
    spec["axis_layout_policy"] = POLICY
    v1 = resolve(spec, raw)
    compact = {**spec, "axis_layout_policy": "decorated_secondary_sides_v2"}
    v2 = resolve(compact, raw)
    assert split_figure_spec(spec)[0] == split_figure_spec(compact)[0]
    assert merge_figure_spec(*split_figure_spec(compact)) == compact
    assert (v2["views"], v2["datasets"]) == (v1["views"], v1["datasets"])
    assert v1["layout"]["panels"][0]["plot_mm"][2] < 32
    assert v2["layout"]["panels"][0]["plot_mm"] == [14, 5.5, 32, 38.5]
    assert v2["style_provenance"]["figure:additional_axis_layout"]["policy"] == compact["axis_layout_policy"]
    right["ticks"][-1] = 9.5e9  # Not a simple '10^n' native label.
    assert resolve(spec, raw)["layout"] == resolve(compact, raw)["layout"]
