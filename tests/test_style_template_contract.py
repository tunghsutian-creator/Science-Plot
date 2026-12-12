from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
import sciplot_core.workflow as workflow

from sciplot_core.policy.current_categorical_geometry import CATEGORICAL_BOX_FILL_FRACTION, categorical_box_width_mm
from sciplot_core.materials_rules.unit_data import (
    NORMALIZED_STRESS_RATIO_DISPLAY_LABEL,
)
from sciplot_core.policy import (
    AUTOPLOT_RENDER_OPTIONS,
    CATEGORICAL_BAR_FILL_TRANSPARENCY,
    CATEGORICAL_BAR_LINE_WIDTH_PT,
    CATEGORICAL_BAR_MAX_ERROR_FRACTION,
    CATEGORICAL_BAR_TARGET_MEAN_FRACTION,
    CATEGORICAL_BAR_WIDTH_FRACTION,
    CATEGORICAL_GROUPED_BAR_WIDTH_FRACTION,
    CATEGORICAL_BOX_FILL_TRANSPARENCY,
    CATEGORICAL_BOX_LINE_WIDTH_PT,
    CATEGORICAL_ERROR_CAP_TO_BAR_RATIO,
    CONTROL_FIRST_BRIGHT_COLORS,
    CONTROL_FIRST_BRIGHT_PALETTE_ID,
    DEFAULT_CURVE_LINE_STYLE_SEQUENCE,
    DEFAULT_PALETTE_COLORS,
    DEFAULT_PALETTE_PRESET,
    DEFAULT_RENDER_OPTIONS,
    DEFAULT_SCALAR_FIELD_COLORS,
    TENSILE_X_AXIS_LABEL,
    TENSILE_Y_AXIS_LABEL,
    UNIFIED_HARD_OPTION_KEYS,
    UNIFIED_LEFT_MARGIN_MM,
    UNIFIED_LEGEND_KEY_LENGTH_MM,
    UNIFIED_MARKER_SIZE_PT,
    UNIFIED_RIGHT_MARGIN_MM,
    categorical_box_native_fill_scale,
    categorical_component_fill_color,
    categorical_keyline_color,
    categorical_raw_point_half_spread,
    categorical_slot_width_mm,
)
from sciplot_core.render import render_to_dir
from sciplot_core.request_contract import (
    apply_request_patch,
    normalize_render_options,
)
from sciplot_core.studio import StudioSeries
from sciplot_core.studio_core.guide_contracts import _categorical_line_contracts
from sciplot_core.studio_core.legend_contracts import (
    _categorical_grouped_bar_fill_rect_contracts,
    _curve_factor_legend_condition_rect_contracts,
    _curve_factor_legend_label_contracts,
    _curve_factor_legend_line_contracts,
)
from sciplot_core.studio_core.series_request import _marker_thin_factor
from sciplot_core.studio_render.axes_spec import _categorical_axis_label_contracts
from sciplot_core.studio_render.axis_contract import _veusz_axis_contract
from sciplot_core.studio_render.axis_extent import _expand_axis_for_visual_extents
from sciplot_core.studio_render.categorical_values import _deterministic_category_positions
from sciplot_core.studio_render.domain_defaults import _apply_domain_render_defaults
from sciplot_core.studio_render.models import _VeuszAxisContract, _VeuszStyleContract
from sciplot_core.studio_render.readability_defaults import _apply_readability_render_defaults
from sciplot_core.studio_render.series_domain import _resolved_domain_render_options
from sciplot_core.studio_render.template_resolution import _looks_like_frequency_axis, _request_template
from sciplot_core.style_contract import (
    VEUSZ_IMPLEMENTED_TEMPLATE_IDS,
    VEUSZ_TEMPLATE_COLOR_OPTIONS,
    audit_style_template_contract,
    validate_veusz_template_id,
)
from sciplot_core.terminal_request import project_terminal_render_request
from sciplot_recipes.contracts import get_recipe_spec


def test_curve_style_contract_uses_solid_lines_for_every_series() -> None:
    assert DEFAULT_CURVE_LINE_STYLE_SEQUENCE == ("solid",)


@pytest.mark.comprehensive
def test_curve_template_materializes_independent_condition_and_formula_legends(
    tmp_path: Path,
) -> None:
    source = tmp_path / "factorized_foam_curves.csv"
    formulas = ("E0", "E2", "E3", "E4")
    conditions = ("33% weight reduction", "50% weight reduction")
    rows: list[list[object]] = [[], [], []]
    for formula in formulas:
        for condition in conditions:
            label = f"{formula} || {condition}"
            rows[0].extend(["Tensile strain", "Tensile stress"])
            rows[1].extend(["%", "MPa"])
            rows[2].extend([label, label])
    for point_index in range(4):
        row: list[object] = []
        for formula_index, _formula in enumerate(formulas):
            for condition_index, _condition in enumerate(conditions):
                row.extend(
                    [
                        float(point_index),
                        float(
                            2
                            + formula_index * 4
                            + condition_index * 2
                            + point_index * 3
                        ),
                    ]
                )
        rows.append(row)
    pd.DataFrame(rows).to_csv(source, header=False, index=False)

    result = render_to_dir(
        source,
        template="curve",
        output_dir=tmp_path / "rendered_factorized_curves",
        options={
            "size": "60x55",
            "legend_position": "upper_left",
            "y_min": 0.0,
            "y_max": 50.0,
            "y_ticks": [0.0, 10.0, 20.0, 30.0, 40.0, 50.0],
        },
        export_formats=("pdf",),
    )
    spec = json.loads(Path(result["veusz_specs"][0]).read_text(encoding="utf-8"))
    text = Path(result["veusz_documents"][0]).read_text(encoding="utf-8")
    legend = spec["legend"]

    assert result["qa_reports"][0]["issues"] == []
    assert legend["show"] is True
    assert legend["presentation_kind"] == "factorized_curve"
    assert legend["native_key"] is False
    assert legend["factor_order"] == ["condition", "formula"]
    assert legend["row_alignment"] == "edge_aligned_to_formula_row"
    assert legend["block_left_x_fraction"] == pytest.approx(0.28)
    assert legend["block_right_x_fraction"] == pytest.approx(0.991)
    assert [group["title"] for group in legend["groups"]] == [
        "Weight reduction",
        "",
    ]
    assert [entry["label"] for entry in legend["groups"][0]["entries"]] == [
        "33%",
        "50%",
    ]
    assert [entry["label"] for entry in legend["groups"][1]["entries"]] == list(
        formulas
    )
    expected_colors = [
        color
        for root in DEFAULT_PALETTE_COLORS[:4]
        for color in (
            categorical_component_fill_color(
                root,
                component_index=1,
                component_count=2,
            ),
            root,
        )
    ]
    assert [item["color"] for item in spec["series"]] == expected_colors
    assert [item["line_style"] for item in spec["series"]] == [
        "solid" for _formula in formulas for _condition in conditions
    ]
    assert [item["marker"] for item in spec["series"]] == ["none"] * 8
    assert [entry["colors"] for entry in legend["groups"][0]["entries"]] == [
        expected_colors[0::2],
        expected_colors[1::2],
    ]
    assert [entry["color"] for entry in legend["groups"][1]["entries"]] == list(
        DEFAULT_PALETTE_COLORS[:4]
    )
    assert [entry["line_style"] for entry in legend["groups"][1]["entries"]] == [
        "solid"
    ] * 4
    for entry in legend["groups"][0]["entries"]:
        assert (
            entry["swatch_left_fraction"] + entry["swatch_width_fraction"]
            < entry["label_x_fraction"]
        )
        assert entry["swatch_height_fraction"] == pytest.approx(0.035)
    graph_width_mm = 60.0 - UNIFIED_LEFT_MARGIN_MM - UNIFIED_RIGHT_MARGIN_MM
    for entry in legend["groups"][1]["entries"]:
        assert (
            (entry["x_end_fraction"] - entry["x_start_fraction"]) * graph_width_mm
        ) == pytest.approx(UNIFIED_LEGEND_KEY_LENGTH_MM)
    factor_labels = _curve_factor_legend_label_contracts(spec)
    assert len(factor_labels) == 7
    assert factor_labels[0]["name"] == "curve_factor_legend_condition_title"
    assert factor_labels[0]["align"] == "left"
    assert factor_labels[0]["x"] == pytest.approx(legend["block_left_x_fraction"])
    assert factor_labels[1]["align"] == "left"
    assert factor_labels[2]["align"] == "right"
    assert factor_labels[2]["x"] == pytest.approx(legend["block_right_x_fraction"])
    assert len(_curve_factor_legend_line_contracts(spec)) == 4
    assert len(_curve_factor_legend_condition_rect_contracts(spec)) == 8
    assert "Add('key', name='key1'" not in text
    assert "Formula" not in text
    assert text.count("Add('label', name='curve_factor_legend_") == 7
    assert text.count("Add('line', name='curve_factor_legend_") == 4
    assert text.count("Add('rect', name='curve_factor_legend_condition_segment_") == 8



@pytest.mark.comprehensive
@pytest.mark.parametrize("upward", [True, False])
def test_factor_curve_key_uses_the_measured_corner_and_original_stress_scale(tmp_path: Path, upward: bool) -> None:
    from sciplot_core.studio_render.factor_legend import factor_legend_bounds

    source = tmp_path / "curves.csv"
    labels = [f"{name} || {fraction}% weight reduction"
              for name in ("A", "m-A") for fraction in (33, 50)]
    rows: list[list[object]] = [
        ["Strain", "Stress"] * 4, ["%", "MPa"] * 4,
        [item for label in labels for item in (label, label)],
    ]
    for x in range(21):
        row: list[object] = []
        for i in range(4):
            stress = min(9. * x, 40. + 2 * i)
            row.extend((x, stress if upward else 48. - stress))
        rows.append(row)
    pd.DataFrame(rows).to_csv(source, header=False, index=False)
    result = render_to_dir(source, template="curve", output_dir=tmp_path / "figure",
                           options={"size": "60x55"}, export_formats=("pdf",))
    spec = json.loads(Path(result["veusz_specs"][0]).read_text())
    legend = spec["legend"]
    placement = legend["placement_diagnostics"]
    assert placement["method"] == "factorized_curve_physical_clearance_v1"
    assert "axis_reserve" not in placement
    assert placement["clearance_status"] == "safe"
    assert placement["position"] == ("lower_right" if upward else "upper_right")
    assert factor_legend_bounds(legend, placement["footprint"]) == pytest.approx(
        placement["candidates"][placement["position"]]["rectangle_fraction"], abs=1e-5)
    assert spec["axes"]["y"]["max"] <= 55
    assert result["qa_reports"][0]["issues"] == []


def test_frequency_axis_detection_ignores_runtime_path_substrings() -> None:
    assert not _looks_like_frequency_axis(
        {
            "x_label": "thickness_mm",
            "y_label": "in_plane_mm",
            "scalar_field": {
                "source_artifacts": [
                    {"path": "/tmp/runtime_smoke__hzeck8o/field_xyz.csv"}
                ]
            },
        }
    )
    assert _looks_like_frequency_axis(
        {"x_label": "Frequency (Hz)", "y_label": "Storage modulus (Pa)"}
    )


def test_terminal_request_preserves_only_declared_explicit_render_keys() -> None:
    terminal = project_terminal_render_request(
        template="bar",
        render_options={"y_max": 10.0, "size": "60x55"},
        request_context={"explicit_render_option_keys": ["size"]},
    )

    assert terminal["explicit_render_option_keys"] == ["size"]


def test_terminal_request_preserves_semantic_builder_context() -> None:
    terminal = project_terminal_render_request(
        template="point_line",
        render_options={"size": "60x55"},
        request_context={
            "rule_id": "impact_metric",
            "condition_order": ["4 mm", "2 mm", "4 mm"],
            "condition_label_mapping": {
                "4 mm": "4 mm specimen",
                "": "ignored",
            },
        },
    )

    assert terminal["rule_id"] == "impact_metric"
    assert terminal["condition_order"] == ["4 mm", "2 mm"]
    assert terminal["condition_label_mapping"] == {"4 mm": "4 mm specimen"}


def test_default_ordinary_palette_is_control_first_then_one_through_six() -> None:
    assert CONTROL_FIRST_BRIGHT_COLORS == (
        "#222222",
        "#3568C0",
        "#C83E4D",
        "#2A9D8F",
        "#D99A24",
        "#7C9ED9",
        "#7B61A8",
    )
    assert DEFAULT_PALETTE_COLORS == CONTROL_FIRST_BRIGHT_COLORS
    assert DEFAULT_PALETTE_PRESET == CONTROL_FIRST_BRIGHT_PALETTE_ID
    assert DEFAULT_RENDER_OPTIONS["palette_preset"] == CONTROL_FIRST_BRIGHT_PALETTE_ID


def test_categorical_component_tones_are_opaque_same_hue_lightness_steps() -> None:
    assert (
        categorical_component_fill_color(
            "#222222",
            component_index=0,
            component_count=2,
        )
        == "#222222"
    )
    assert (
        categorical_component_fill_color(
            "#222222",
            component_index=1,
            component_count=2,
        )
        == "#6F6F6F"
    )


def test_non_explicit_legacy_palette_follows_current_shared_default() -> None:
    series = [
        StudioSeries(
            label="control",
            x_name="x",
            y_name="y",
            x_values=(0.0, 1.0),
            y_values=(0.0, 1.0),
            color="#FFFFFF",
        )
    ]
    axis_info = {"x_label": "x", "y_label": "y"}
    inherited = _resolved_domain_render_options(
        {
            "template": "curve",
            "render_options": {"palette_preset": "jama_editorial"},
            "explicit_render_option_keys": [],
        },
        axis_info=axis_info,
        series=series,
    )
    explicit = _resolved_domain_render_options(
        {
            "template": "curve",
            "render_options": {"palette_preset": "jama_editorial"},
            "explicit_render_option_keys": ["palette_preset"],
        },
        axis_info=axis_info,
        series=series,
    )

    assert inherited["palette_preset"] == CONTROL_FIRST_BRIGHT_PALETTE_ID
    assert explicit["palette_preset"] == "jama_editorial"


def test_tensile_contract_uses_short_labels_two_sided_padding_and_auto_legend() -> None:
    request = {"rule_id": "tensile_curve", "template": "curve", "render_options": {}}
    axis_info = {"x_label": "Tensile Strain (%)", "y_label": "Tensile Stress (MPa)"}
    series = [
        StudioSeries(
            label="A",
            x_name="x_a",
            y_name="y_a",
            x_values=(0.0, 10.0, 30.0, 52.0),
            y_values=(0.1, 30.0, 70.0, 75.0),
            color="#374E55",
        ),
        StudioSeries(
            label="B",
            x_name="x_b",
            y_name="y_b",
            x_values=(0.0, 8.0, 25.0, 45.0),
            y_values=(0.2, 25.0, 62.0, 68.0),
            color="#DF8F44",
        ),
    ]

    options = _apply_domain_render_defaults({}, request=request, axis_info=axis_info)
    options = _apply_readability_render_defaults(
        options,
        request=request,
        axis_info=axis_info,
        series=series,
        template_id="curve",
    )

    assert options["x_label_override"] == TENSILE_X_AXIS_LABEL
    assert options["y_label_override"] == TENSILE_Y_AXIS_LABEL
    assert options["axis_mode"] == "auto"
    assert options["x_min"] < 0.0 < max(series[0].x_values) < options["x_max"]
    assert options["y_min"] < 0.1 < max(series[0].y_values) < options["y_max"]
    assert options["legend_position"] != "lower_left"


def test_stress_relaxation_contract_uses_ratio_only_y_axis_label() -> None:
    options = _apply_domain_render_defaults(
        {},
        request={
            "rule_id": "rheology_stress_relaxation",
            "template": "curve",
            "render_options": {},
        },
        axis_info={"x_label": "Time", "y_label": "Normalized stress"},
    )

    assert options["x_label_override"] == "Time (s)"
    assert options["y_label_override"] == NORMALIZED_STRESS_RATIO_DISPLAY_LABEL


def test_tensile_summary_bar_keeps_metric_axis_labels() -> None:
    request = {"rule_id": "tensile_curve", "template": "bar", "render_options": {}}
    axis_info = {
        "x_label": "Sample",
        "y_label": "Tensile strength (MPa)",
        "category_positions": [1.0, 2.0],
        "category_labels": ["A", "B"],
    }

    options = _apply_domain_render_defaults({}, request=request, axis_info=axis_info)

    assert options["x_label_override"] == "Sample"
    assert "y_label_override" not in options
    assert options["size"] == "60x55"


def test_point_line_marker_density_keeps_every_measured_point() -> None:
    series = StudioSeries(
        label="E0",
        x_name="temperature",
        y_name="storage_modulus",
        x_values=tuple(float(index) for index in range(121)),
        y_values=tuple(float(index + 1) for index in range(121)),
        color="#222222",
        marker="circle",
    )

    assert _marker_thin_factor(series, template_id="point_line") == 1
    assert _marker_thin_factor(series, template_id="curve") == 1

    from sciplot_core.studio_render.curve_markers import marker_stride

    def stride(xs, width, scale="linear"):
        return marker_stride(xs, low=1, high=121, scale=scale, width_mm=width, size_pt=1.6, stroke_pt=.5)

    assert stride([1, 10, 100], 40, "log") == 1
    assert stride(range(1, 122), 40) > stride(range(1, 122), 100) > 1
    assert stride(range(1, 22), 40) > stride(range(1, 122, 6), 40)
    assert stride([None, 1, 1, 1], 40) == 1


def test_categorical_geometry_balances_categories_replicates_and_box_width() -> None:
    two_category_slot = categorical_slot_width_mm(
        category_count=2, figure_width_mm=60.0
    )
    four_category_slot = categorical_slot_width_mm(
        category_count=4, figure_width_mm=60.0
    )
    two_category_box = categorical_box_width_mm(category_count=2, figure_width_mm=60.0)
    four_category_box = categorical_box_width_mm(category_count=4, figure_width_mm=60.0)

    assert two_category_slot == pytest.approx(20.75)
    assert four_category_slot == pytest.approx(10.375)
    assert two_category_box == pytest.approx(6.64)
    assert four_category_box == pytest.approx(3.32)
    assert two_category_box / two_category_slot == pytest.approx(
        CATEGORICAL_BOX_FILL_FRACTION
    )
    assert four_category_box / four_category_slot == pytest.approx(
        CATEGORICAL_BOX_FILL_FRACTION
    )
    assert CATEGORICAL_BOX_FILL_FRACTION == pytest.approx(
        CATEGORICAL_BAR_WIDTH_FRACTION
    )
    assert categorical_box_native_fill_scale(category_count=2) == 1.0
    assert categorical_box_native_fill_scale(category_count=4) == 0.5
    two_category_ten_replicate_band = (
        2.0
        * categorical_raw_point_half_spread(
            box_fill_fraction=CATEGORICAL_BOX_FILL_FRACTION,
            replicate_count=10,
            category_slot_width_mm=two_category_slot,
        )
        * two_category_slot
    )
    four_category_five_replicate_band = (
        2.0
        * categorical_raw_point_half_spread(
            box_fill_fraction=CATEGORICAL_BOX_FILL_FRACTION,
            replicate_count=5,
            category_slot_width_mm=four_category_slot,
        )
        * four_category_slot
    )
    assert two_category_ten_replicate_band == pytest.approx(5.228888889)
    assert four_category_five_replicate_band == pytest.approx(1.908888889)
    assert two_category_ten_replicate_band < two_category_box
    assert four_category_five_replicate_band < four_category_box
    assert (
        categorical_raw_point_half_spread(
            box_fill_fraction=CATEGORICAL_BOX_FILL_FRACTION,
            replicate_count=1,
            category_slot_width_mm=two_category_slot,
        )
        == 0.0
    )
    assert categorical_raw_point_half_spread(
        box_fill_fraction=CATEGORICAL_BOX_FILL_FRACTION, replicate_count=3
    ) < categorical_raw_point_half_spread(
        box_fill_fraction=CATEGORICAL_BOX_FILL_FRACTION, replicate_count=10
    )
    assert (
        categorical_raw_point_half_spread(
            box_fill_fraction=CATEGORICAL_BOX_FILL_FRACTION,
            replicate_count=10,
            category_slot_width_mm=two_category_slot,
        )
        < CATEGORICAL_BOX_FILL_FRACTION * 0.5
    )
    assert categorical_raw_point_half_spread(
        box_fill_fraction=CATEGORICAL_BOX_FILL_FRACTION, replicate_count=100
    ) == pytest.approx(CATEGORICAL_BOX_FILL_FRACTION * 0.90 * 0.5)


def test_categorical_positions_are_symmetric_and_not_row_ordered_linear() -> None:
    positions = _deterministic_category_positions(
        2.0, 10, fraction=0.14, seed_key="sample-a"
    )
    offsets = [value - 2.0 for value in positions]

    assert sum(offsets) == pytest.approx(0.0)
    assert max(offsets) == pytest.approx(0.14)
    assert min(offsets) == pytest.approx(-0.14)
    assert offsets != sorted(offsets)
    assert [abs(value) for value in offsets] != sorted(abs(value) for value in offsets)
    assert positions == _deterministic_category_positions(
        2.0, 10, fraction=0.14, seed_key="sample-a"
    )
    assert positions != _deterministic_category_positions(
        2.0, 10, fraction=0.14, seed_key="sample-b"
    )


@pytest.mark.comprehensive
def test_categorical_box_width_is_independent_of_iqr(tmp_path: Path) -> None:
    for name, values in (("narrow", (1., 4.99, 5., 5.01, 9.)), ("wide", (1., 2., 5., 8., 9.))):
        source = tmp_path / f"{name}.csv"
        rows = [["Strength", "Strength"], ["MPa", "MPa"], ["A", "B"]]
        rows.extend([[str(value), str(value + 1.)] for value in values])
        pd.DataFrame(rows).to_csv(source, header=False, index=False)
        result = render_to_dir(source, template="box_strip", output_dir=tmp_path / name,
                               options={"size": "60x55", "y_min": 0., "y_max": 11.},
                               export_formats=("pdf",))
        spec = json.loads(Path(result["veusz_specs"][0]).read_text())
        group = spec["categorical"]["groups"][0]
        assert (group["descriptive_statistics"]["q1"], group["descriptive_statistics"]["q3"]) == values[1::2]
        assert spec["categorical"]["visual_style"]["box_width_mm"] == pytest.approx(6.64)


def test_categorical_bar_headroom_targets_mean_and_error_extent() -> None:
    series = [
        StudioSeries(
            label="E0",
            x_name="x_e0",
            y_name="y_e0",
            x_values=(1.0, 1.0, 1.0),
            y_values=(30.0, 36.0, 42.0),
            color="#222222",
            presentation_kind="categorical_replicates",
            category_position=1.0,
        ),
        StudioSeries(
            label="E2",
            x_name="x_e2",
            y_name="y_e2",
            x_values=(2.0, 2.0, 2.0),
            y_values=(20.0, 22.0, 24.0),
            color="#3568C0",
            presentation_kind="categorical_replicates",
            category_position=2.0,
        ),
    ]
    options = _apply_readability_render_defaults(
        {},
        request={"template": "bar", "render_options": {}},
        axis_info={"x_label": "Sample", "y_label": "Strength"},
        series=series,
        template_id="bar",
    )
    mean = 36.0
    sample_sd = 6.0

    assert mean / options["y_max"] == pytest.approx(
        CATEGORICAL_BAR_TARGET_MEAN_FRACTION
    )
    assert (mean + sample_sd) / options["y_max"] <= (
        CATEGORICAL_BAR_MAX_ERROR_FRACTION + 1e-12
    )
    explicit = _apply_readability_render_defaults(
        {"y_max": 80.0},
        request={
            "template": "bar",
            "render_options": {"y_max": 80.0},
            "explicit_render_option_keys": ["y_max"],
        },
        axis_info={"x_label": "Sample", "y_label": "Strength"},
        series=series,
        template_id="bar",
    )
    assert explicit["y_max"] == 80.0


def test_categorical_axis_labels_are_owned_by_shared_native_axis() -> None:
    categorical = {
        "native_veusz_boxplot": True,
        "groups": [
            {"label": label, "position": float(index)}
            for index, label in enumerate(("E0", "E2", "E3", "E4"), start=1)
        ],
    }

    labels = _categorical_axis_label_contracts(
        categorical,
        axis_contract=_VeuszAxisContract(y_min=-2.5, y_max=10.0),
        style=_VeuszStyleContract(),
    )

    assert labels == []


def test_ftir_stacked_defaults_keep_source_extent_and_auto_ticks() -> None:
    request = {
        "rule_id": "ftir_spectrum",
        "template": "stacked_curve",
        "render_options": {},
    }
    axis_info = {
        "x_label": "Wavenumber",
        "x_unit": "cm^-1",
        "y_label": "Transmittance (%)",
        "series_count": 4,
    }
    series = [
        StudioSeries(
            label=label,
            x_name=f"x_{label}",
            y_name=f"y_{label}",
            x_values=(350.0, 1000.0, 4100.0),
            y_values=(80.0, 70.0, 90.0),
            color="#374E55",
        )
        for label in ("E0", "E2", "E3", "E4")
    ]

    options = _apply_domain_render_defaults({}, request=request, axis_info=axis_info)
    options = _apply_readability_render_defaults(
        options,
        request=request,
        axis_info=axis_info,
        series=series,
        template_id="stacked_curve",
    )

    assert options["x_label_override"] == "Wavenumber (cm⁻¹)"
    assert options["reverse_x"] is True
    assert "x_min" not in options
    assert "x_max" not in options
    assert "x_ticks" not in options
    assert options["y_label_override"] == "Transmittance (%)"
    assert "offset" not in options["y_label_override"].casefold()
    axis = _veusz_axis_contract(
        options,
        template_id="stacked_curve",
        series=series,
        explicit_render_options={},
    )
    assert axis.x_min is not None
    assert axis.x_max is not None
    assert min(axis.x_min, axis.x_max) < 350.0
    assert max(axis.x_min, axis.x_max) > 4100.0
    assert axis.x_ticks != (400.0, 1000.0, 2000.0, 3000.0, 4000.0)


def test_autoplot_writes_a_canonical_default_render_request(
    tmp_path, monkeypatch
) -> None:
    from sciplot_core.workflow import one_step_entry

    captured: dict[str, object] = {}

    def fake_run_request(request_path: Path, *, _new_creation: bool = False) -> dict[str, object]:
        assert _new_creation is True
        captured.update(json.loads(request_path.read_text(encoding="utf-8")))
        return {"state": "ready", "one_step": {}}

    monkeypatch.setattr(one_step_entry, "run_request", fake_run_request)
    source = tmp_path / "input.csv"
    source.write_text("x,y\n1,2\n")
    result = workflow.run_one_step(
        source,
        output_root=tmp_path / "outputs",
        project_name="canonical_request",
    )

    assert result["status"] == "ready"
    assert captured["render_options"] == normalize_render_options(
        AUTOPLOT_RENDER_OPTIONS
    )
    assert captured["explicit_render_option_keys"] == []
    assert "legend_position" not in captured["render_options"]
    assert "series_label_mode" not in captured["render_options"]


def test_autoplot_preserves_an_explicit_rule_and_supported_presentation_template(
    tmp_path, monkeypatch
) -> None:
    from sciplot_core.workflow import one_step_entry

    captured: dict[str, object] = {}

    def fake_run_request(request_path: Path, *, _new_creation: bool = False) -> dict[str, object]:
        assert _new_creation is True
        captured.update(json.loads(request_path.read_text(encoding="utf-8")))
        return {"state": "ready", "one_step": {}}

    monkeypatch.setattr(one_step_entry, "run_request", fake_run_request)
    source = tmp_path / "impact.csv"
    source.write_text("Sample,Impact strength\nA,4\nB,5\n")
    result = workflow.run_one_step(
        source,
        output_root=tmp_path / "outputs",
        project_name="impact_bar",
        rule_id="impact_metric",
        template="bar",
    )

    assert result["status"] == "ready"
    assert captured["recipe"] == "auto"
    assert captured["rule_id"] == "impact_metric"
    assert captured["template"] == "bar"
    assert captured["explicit_render_option_keys"] == []
    assert "explicit_rule_selection" not in captured


def test_autoplot_rejects_an_empty_explicit_rule_before_project_creation(
    tmp_path,
) -> None:
    with pytest.raises(ValueError, match="non-empty canonical identifier"):
        workflow.run_one_step(
            tmp_path / "input.csv",
            output_root=tmp_path / "outputs",
            rule_id=" ",
        )

    assert not (tmp_path / "outputs").exists()


def test_style_and_template_contract_audit_passes_current_registry() -> None:
    payload = audit_style_template_contract()

    assert payload["status"] == "passed"
    assert payload["issues"] == []
    assert set(payload["implemented_veusz_templates"]) == (
        VEUSZ_IMPLEMENTED_TEMPLATE_IDS
    )
    assert (
        set(payload["template_color_options"]["heatmap"])
        == (VEUSZ_TEMPLATE_COLOR_OPTIONS["heatmap"])
    )
    assert (
        VEUSZ_TEMPLATE_COLOR_OPTIONS["heatmap"] & UNIFIED_HARD_OPTION_KEYS
    ) == frozenset()


def test_contract_audit_reports_private_style_and_rule_template_drift() -> None:
    payload = audit_style_template_contract(
        ready_rule_templates=("curve", "violin"),
        render_defaults={"font_size_pt": 12.0},
    )

    assert payload["status"] == "failed"
    assert {issue["code"] for issue in payload["issues"]} >= {
        "render_default_style_drift",
        "ready_rule_uses_unimplemented_template",
    }


@pytest.mark.parametrize("template", sorted(VEUSZ_IMPLEMENTED_TEMPLATE_IDS))
def test_request_contract_accepts_only_implemented_veusz_templates(
    template: str,
) -> None:
    assert normalize_render_options({}, template=template) == {}


def test_request_contract_rejects_reference_only_template() -> None:
    with pytest.raises(ValueError, match="not implemented by SciPlot"):
        normalize_render_options({}, template="violin")


def test_heatmap_request_contract_accepts_the_runtime_scalar_contract() -> None:
    options = {
        "data_variables": {"x": "x", "y": "y", "z": "z"},
        "z_min": 1.0,
        "z_max": 4.0,
        "colormap_name": "sciplot_cividis",
        "colormap_colors": ["#00204C", "#FFEA46"],
        "color_invert": False,
        "contour_levels": [2.0, 3.0],
        "highlight_contour_levels": [2.5],
        "colorbar_foreground_color": "#223344",
        "colorbar_background_color": "#F7F7F7",
    }

    assert normalize_render_options(options, template="heatmap") == options


def test_request_template_is_validated_even_without_an_explicit_template_argument() -> (
    None
):
    with pytest.raises(ValueError, match="not implemented by SciPlot"):
        apply_request_patch({"template": "violin"})


def test_direct_render_and_studio_generation_share_the_fail_closed_allowlist(
    tmp_path,
) -> None:
    assert validate_veusz_template_id("curve") == "curve"
    assert validate_veusz_template_id("bar") == "bar"
    with pytest.raises(ValueError, match="not implemented by SciPlot"):
        _request_template({"template": "violin"})
    with pytest.raises(ValueError, match="not implemented by SciPlot"):
        render_to_dir(
            tmp_path / "unused.csv",
            template="violin",
            output_dir=tmp_path / "out",
        )


def test_recipe_ids_resolve_to_supported_templates() -> None:
    assert _request_template({"recipe": "tensile"}) == "curve"
    assert _request_template({"recipe": "metrics_swelling"}) == "box_strip"
    assert get_recipe_spec("metrics_swelling").default_template == "box_strip"


def test_named_profiles_use_the_global_horizontal_frame() -> None:
    payload = audit_style_template_contract()
    assert payload["hard_style_values"]["global_frame"]["left_margin_mm"] == (
        UNIFIED_LEFT_MARGIN_MM
    )
    assert payload["hard_style_values"]["global_frame"]["right_margin_mm"] == (
        UNIFIED_RIGHT_MARGIN_MM
    )


@pytest.mark.comprehensive
def test_bar_template_materializes_long_form_stacked_components(
    tmp_path: Path,
) -> None:
    source = tmp_path / "stacked_components.csv"
    pd.DataFrame(
        {
            "Sample": ["E0", "E0", "E2", "E2", "E3", "E3", "E4", "E4"],
            "Component": ["PA66", "PA6"] * 4,
            "Relative crystallinity (%)": [
                16.037619,
                7.383810,
                15.480000,
                5.327619,
                13.491429,
                5.257619,
                13.005238,
                4.309571,
            ],
        }
    ).to_csv(source, index=False)
    sample_colors = list(DEFAULT_PALETTE_COLORS[:4])
    explicit_options = {
        "size": "60x55",
        "y_min": 0.0,
        "y_max": 25.0,
        "y_ticks": [0.0, 5.0, 10.0, 15.0, 20.0, 25.0],
        "x_label_override": "Sample",
        "y_label_override": "Relative crystallinity (%)",
    }
    assert (
        normalize_render_options(
            explicit_options,
            template="bar",
        )
        == explicit_options
    )

    result = render_to_dir(
        source,
        template="bar",
        output_dir=tmp_path / "rendered_stack",
        options=explicit_options,
        export_formats=("pdf",),
    )
    document = Path(result["veusz_documents"][0])
    spec = json.loads(Path(result["veusz_specs"][0]).read_text(encoding="utf-8"))
    text = document.read_text(encoding="utf-8")
    categorical = spec["categorical"]

    assert result["qa_reports"][0]["issues"] == []
    assert categorical["kind"] == "sciplot_categorical_component_contract"
    assert categorical["presentation_kind"] == "stacked_components"
    assert categorical["component_labels"] == ["PA66", "PA6"]
    assert [group["label"] for group in categorical["groups"]] == [
        "E0",
        "E2",
        "E3",
        "E4",
    ]
    assert [group["stack_total"] for group in categorical["groups"]] == pytest.approx(
        [23.421429, 20.807619, 18.749048, 17.314809]
    )
    for sample_color, group in zip(
        sample_colors,
        categorical["groups"],
        strict=True,
    ):
        assert [component["fill_color"] for component in group["components"]] == [
            sample_color,
            categorical_component_fill_color(
                sample_color,
                component_index=1,
                component_count=2,
            ),
        ]
        assert all(
            component["keyline_color"] == sample_color
            for component in group["components"]
        )
    assert spec["direct_labels"] == []
    assert spec["legend"]["show"] is True
    assert spec["legend"]["presentation_kind"] == "segmented_component"
    assert spec["legend"]["native_key"] is False
    assert spec["legend"]["component_order"] == "visible_stack_top_to_bottom"
    assert [row["label"] for row in spec["legend"]["rows"]] == [
        "PA6",
        "PA66",
    ]
    assert spec["legend"]["rows"][0]["colors"] == [
        categorical_component_fill_color(
            color,
            component_index=1,
            component_count=2,
        )
        for color in sample_colors
    ]
    assert spec["legend"]["rows"][1]["colors"] == sample_colors
    assert all(item["legend_key"] == "" for item in spec["series"])
    assert text.count("Add('bar', name='categorical_bar'") == 1
    assert "Set('mode', 'stacked')" in text
    assert "Set('keys', ('', '', '', '', '', '', '', ''))" in text
    assert "Add('key', name='key1'" not in text
    assert text.count("Add('label', name='component_legend_label_") == 2
    assert text.count("Add('rect', name='component_legend_swatch_") == 8
    assert text.count("Add('line', name='categorical_stack_outline_") == 24
    assert f", {CATEGORICAL_BAR_FILL_TRANSPARENCY}, '0.5pt'" in text


@pytest.mark.comprehensive
def test_bar_template_materializes_grouped_replicates_with_segmented_legend(
    tmp_path: Path,
) -> None:
    source = tmp_path / "grouped_specific_toughness.csv"
    rows: list[dict[str, object]] = []
    values = {
        ("E0", "33% weight reduction"): [2.0, 2.5, 2.6],
        ("E0", "50% weight reduction"): [4.0, 5.0, 6.0],
        ("E2", "33% weight reduction"): [14.0, 16.0, 18.0],
        ("E2", "50% weight reduction"): [12.0, 15.0, 18.0],
        ("E3", "33% weight reduction"): [17.0, 19.0, 21.0],
        ("E3", "50% weight reduction"): [18.0, 20.0, 22.0],
        ("E4", "33% weight reduction"): [23.0, 25.0, 27.0],
        ("E4", "50% weight reduction"): [25.0, 28.0, 31.0],
    }
    for (sample, condition), replicates in values.items():
        rows.extend(
            {
                "Sample": sample,
                "Condition": condition,
                "Specific tensile toughness (J/g)": value,
            }
            for value in replicates
        )
    pd.DataFrame(rows).to_csv(source, index=False)

    result = render_to_dir(
        source,
        template="bar",
        output_dir=tmp_path / "rendered_grouped",
        options={
            "size": "120x55",
            "legend_position": "upper_right",
        },
        export_formats=("pdf",),
    )
    spec = json.loads(Path(result["veusz_specs"][0]).read_text(encoding="utf-8"))
    text = Path(result["veusz_documents"][0]).read_text(encoding="utf-8")
    categorical = spec["categorical"]

    assert result["qa_reports"][0]["issues"] == []
    assert spec["axes"]["y"]["label"] == ("Specific tensile toughness (J g⁻¹)")
    assert "J/g" not in text
    assert categorical["presentation_kind"] == "grouped_bar_error"
    assert categorical["condition_labels"] == [
        "33% weight reduction",
        "50% weight reduction",
    ]
    assert spec["axes"]["x"]["category_labels"] == ["E0", "E2", "E3", "E4"]
    assert spec["axes"]["x"]["category_positions"] == [1.0, 2.0, 3.0, 4.0]
    assert [group["position"] for group in categorical["groups"][:2]] == [
        pytest.approx(0.84),
        pytest.approx(1.16),
    ]
    assert spec["legend"]["show"] is True
    assert spec["legend"]["presentation_kind"] == "segmented_component"
    assert spec["legend"]["component_order"] == "visible_group_left_to_right"
    assert [row["label"] for row in spec["legend"]["rows"]] == [
        "33% weight reduction",
        "50% weight reduction",
    ]
    assert spec["legend"]["rows"][0]["colors"] == list(
        categorical_component_fill_color(
            color,
            component_index=1,
            component_count=2,
        )
        for color in DEFAULT_PALETTE_COLORS[:4]
    )
    assert spec["legend"]["rows"][1]["colors"] == list(DEFAULT_PALETTE_COLORS[:4])
    fill_rects = _categorical_grouped_bar_fill_rect_contracts(spec)
    assert len(fill_rects) == 8
    x_span = spec["axes"]["x"]["max"] - spec["axes"]["x"]["min"]
    y_span = spec["axes"]["y"]["max"] - spec["axes"]["y"]["min"]
    outline_lines = {
        item["name"]: item
        for item in _categorical_line_contracts(spec)
        if item["name"].startswith("categorical_bar_outline_")
    }
    for index, (fill_rect, group) in enumerate(
        zip(fill_rects, categorical["groups"], strict=True),
        start=1,
    ):
        position = group["position"]
        mean = group["bar_mean"]
        bar_width = categorical["visual_style"]["bar_width_fraction"]
        left = position - bar_width / 2.0
        right = position + bar_width / 2.0
        assert fill_rect["positioning"] == "axes"
        assert fill_rect["xPos"] == [pytest.approx(position)]
        assert fill_rect["yPos"] == [pytest.approx(mean / 2.0)]
        assert fill_rect["width"] == [pytest.approx(bar_width / x_span)]
        assert fill_rect["height"] == [pytest.approx(mean / y_span)]
        assert fill_rect["fill_color"] == group["fill_color"]
        assert fill_rect["fill_transparency"] == 0
        assert fill_rect["fill_hide"] is False
        assert fill_rect["border_hide"] is True
        assert fill_rect["geometry"] == pytest.approx(
            {
                "left": left,
                "right": right,
                "bottom": 0.0,
                "top": mean,
            }
        )
        expected_outline = (
            (left, 0.0, left, mean),
            (right, 0.0, right, mean),
            (left, mean, right, mean),
        )
        for outline_index, expected in enumerate(expected_outline, start=1):
            line = outline_lines[f"categorical_bar_outline_{index}_{outline_index}"]
            actual = (
                line["xPos"][0],
                line["yPos"][0],
                line["xPos2"][0],
                line["yPos2"][0],
            )
            assert actual == pytest.approx(expected)
    assert text.count("Add('bar', name='categorical_bar_") == 8
    assert text.count("Add('rect', name='categorical_bar_fill_") == 8
    assert text.count("Set('hide', True)") >= 8


def test_grouped_bar_omits_zero_sd_error_caps(tmp_path: Path) -> None:
    source = tmp_path / "single_value_groups.csv"
    pd.DataFrame(
        {
            "Sample": ["E0", "E0", "E2", "E2"],
            "Condition": ["33%", "50%", "33%", "50%"],
            "Cell size (µm)": [147.6, 107.1, 32.0, 56.4],
        }
    ).to_csv(source, index=False)

    result = render_to_dir(
        source,
        template="bar",
        output_dir=tmp_path / "rendered_single_value_groups",
        options={"size": "60x55", "y_min": 0.0, "y_max": 200.0},
        export_formats=("pdf",),
    )
    spec = json.loads(Path(result["veusz_specs"][0]).read_text(encoding="utf-8"))
    text = Path(result["veusz_documents"][0]).read_text(encoding="utf-8")

    assert all(group["bar_error"] is None for group in spec["categorical"]["groups"])
    assert "categorical_bar_error_" not in text
    assert not any(
        item["name"].startswith("categorical_bar_error_")
        for item in _categorical_line_contracts(spec)
    )
    assert result["qa_reports"][0]["issues"] == []


def test_point_line_binds_source_sample_labels_to_numeric_positions(
    tmp_path: Path,
) -> None:
    source = tmp_path / "categorical_point_line.csv"
    pd.DataFrame(
        {
            "Position": [0.0, 1.0, 2.0, 3.0],
            "Sample": ["E0", "E2", "E3", "E4"],
            "33%": [6.2e5, 5.3e7, 3.9e7, 2.8e9],
            "50%": [3.3e6, 1.7e7, 1.8e7, 1.3e9],
        }
    ).to_csv(source, index=False)

    result = render_to_dir(
        source,
        template="point_line",
        output_dir=tmp_path / "rendered_categorical_point_line",
        options={
            "size": "120x55",
            "yscale": "log",
            "x_min": -0.3,
            "x_max": 3.3,
            "x_ticks": [0.0, 1.0, 2.0, 3.0],
            "legend_position": "upper_left",
        },
        export_formats=("pdf",),
    )
    spec = json.loads(Path(result["veusz_specs"][0]).read_text(encoding="utf-8"))
    text = Path(result["veusz_documents"][0]).read_text(encoding="utf-8")

    assert spec["categorical"]["presentation_kind"] == "categorical_point_line"
    assert spec["axes"]["x"]["category_labels"] == ["E0", "E2", "E3", "E4"]
    assert spec["axes"]["x"]["category_positions"] == [0.0, 1.0, 2.0, 3.0]
    assert all(
        item["x_values"] == [0.0, 1.0, 2.0, 3.0]
        and item["component_labels"] == ["E0", "E2", "E3", "E4"]
        for item in spec["series"]
    )
    assert "Set('mode', 'labels')" in text
    assert "Set('labels', 'category_axis_labels')" in text
    assert result["qa_reports"][0]["issues"] == []


def test_legacy_native_tick_provider_contributes_labels_but_no_bar_marks(tmp_path):
    import pymupdf

    from sciplot_core.veusz_worker.document_edit import loaded_native_document
    from sciplot_core.veusz_worker.spec_audit import audit_spec_data

    source = tmp_path / "replicates.csv"
    source.write_text("Sample,Impact strength\nA,10\nA,12\nA,15\nB,20\nB,22\nB,25\n")
    result = render_to_dir(
        source, template="box", output_dir=tmp_path / "original",
        options={"size": "60x55", "summary_statistic": "median_iqr"}, export_formats=("pdf",),
    )
    document, spec = Path(result["veusz_documents"][0]), Path(result["veusz_specs"][0])
    baseline = audit_spec_data(document, spec)
    name = "category_axis_tick_label_provider"
    renders = {}
    for mode in ("original", "tick_only", "visible"):
        pdf_path = tmp_path / f"{mode}.pdf"
        with loaded_native_document(document) as native:
            from veusz.document import CommandInterface

            interface = CommandInterface(native)
            if mode != "original":
                interface.To("/page1/graph1")
                interface.Add("bar", name=name)
                interface.To(name)
                labels = "category_axis_display_labels" if "category_axis_display_labels" in native.data else "category_axis_labels"
                interface.Set("labels", labels)
                interface.Set("posn", "category_axis_x")
                interface.Set("lengths", ["category_axis_y"])
                interface.Set("errorstyle", "none")
                if mode == "tick_only":
                    interface.Set("barfill", 0.0)
                    interface.Set("BarFill/fills", [("solid", "auto", True)])
                    interface.Set("BarLine/lines", [("solid", "0.5pt", "black", True)])
                provider = native.resolveWidgetPath(None, f"/page1/graph1/{name}")
                ticks, positions = provider.getAxisLabels("horizontal")
                assert list(ticks) == list(native.data[labels].data)
                assert list(positions) == list(native.data["category_axis_x"].data)
                interface.Save(str(tmp_path / f"{mode}.vsz"))
            interface.Export(str(pdf_path), page=[0], pdfdpi=72)
        with pymupdf.open(pdf_path) as pdf:
            renders[mode] = pdf[0].get_pixmap(dpi=72).samples, pdf[0].get_text()
    assert renders["tick_only"] == renders["original"]
    assert renders["visible"][0] != renders["original"][0]
    assert audit_spec_data(tmp_path / "tick_only.vsz", spec)["units"] == baseline["units"]
    with pytest.raises(ValueError, match=f"unapproved visible data-bearing or overlay widget: .*{name}"):
        audit_spec_data(tmp_path / "visible.vsz", spec)


@pytest.mark.comprehensive
@pytest.mark.parametrize(
    ("template", "expected_widget"),
    [
        ("curve", "Add('xy'"),
        ("point_line", "Add('xy'"),
        ("stacked_curve", "Add('xy'"),
        ("bar", "Add('bar', name='categorical_bar'"),
        ("box", "Add('boxplot'"),
        ("box_strip", "Add('boxplot'"),
        ("heatmap", "Add('image'"),
    ],
)
def test_each_production_template_materializes_its_declared_veusz_semantics(
    tmp_path,
    template: str,
    expected_widget: str,
) -> None:
    source = tmp_path / f"{template}.csv"
    options: dict[str, object] = {"size": "60x55"}
    if template == "heatmap":
        pd.DataFrame(
            {
                "x": [0.0, 1.0, 0.0, 1.0],
                "y": [0.0, 0.0, 1.0, 1.0],
                "z": [1.0, 2.0, 2.0, 3.0],
            }
        ).to_csv(source, index=False)
        options.update(
            {
                "data_variables": {"x": "x", "y": "y", "z": "z"},
                "z_min": 1.0,
                "z_max": 3.0,
            }
        )
    elif template in {"bar", "box", "box_strip"}:
        pd.DataFrame(
            {
                # Two-point groups deliberately put mean + sample SD above the
                # raw maximum, exercising the visual error-bar extent rather
                # than relying on raw-data padding to hide the bug.
                "Sample": ["A", "A", "B", "B"],
                "Impact strength": [10.0, 12.0, 20.0, 22.0],
            }
        ).to_csv(source, index=False)
        options["summary_statistic"] = "median_iqr"
    else:
        pd.DataFrame(
            {
                "x": [0.0, 1.0, 2.0],
                "sample_a": [1.0, 2.0, 3.0],
                "sample_b": [1.5, 2.5, 3.5],
            }
        ).to_csv(source, index=False)

    result = render_to_dir(
        source,
        template=template,
        output_dir=tmp_path / f"rendered_{template}",
        options=options,
        export_formats=("pdf",),
    )
    document = Path(result["veusz_documents"][0])
    spec = json.loads(Path(result["veusz_specs"][0]).read_text(encoding="utf-8"))

    assert spec["template"] == template
    assert expected_widget in document.read_text(encoding="utf-8")
    if template != "heatmap":
        clearance = spec["visual_extent_axis_clearance"]
        assert clearance["violations"] == []
        assert clearance["axes"]["x"]["status"] == "safe"
        assert clearance["axes"]["y"]["status"] == "safe"
        assert (
            clearance["axes"]["y"]["upper_clearance_mm"]
            >= clearance["axes"]["y"]["required_extent_mm"] - 1e-6
        )
        if template in {"curve", "point_line", "stacked_curve"}:
            text = document.read_text(encoding="utf-8")
            series_chunks = [
                chunk.split("To('..')", 1)[0]
                for chunk in text.split("Add('xy', name='series_")[1:]
            ]
            assert series_chunks
            for series_chunk in series_chunks:
                assert "Set('ErrorBarLine/hide', True)" in series_chunk
    else:
        assert spec["scalar_field"]["colormap_colors"] == list(
            DEFAULT_SCALAR_FIELD_COLORS
        )
    if template == "bar":
        text = document.read_text(encoding="utf-8")
        assert text.count("Add('bar', name='categorical_bar'") == 1
        assert "Set('mode', 'stacked')" in text
        expected_bar_width = CATEGORICAL_GROUPED_BAR_WIDTH_FRACTION * min(len(spec["axes"]["x"]["category_labels"]), 4) / 4
        assert spec["categorical"]["visual_style"]["bar_width_fraction"] == expected_bar_width
        assert f"Set('barfill', {expected_bar_width})" in text
        assert (
            "('solid', '#6F6F6F', False, "
            f"{CATEGORICAL_BAR_FILL_TRANSPARENCY}, '0.5pt', 'solid', "
            "'5pt', 'white', 0, True)"
        ) in text
        cap_half_width = (
            expected_bar_width * CATEGORICAL_ERROR_CAP_TO_BAR_RATIO / 2.0
        )
        assert f"Set('xPos', [{1.0 - cap_half_width}])" in text
        assert f"Set('xPos2', [{1.0 + cap_half_width}])" in text
        error_line_count = text.count("Add('line', name='categorical_bar_error_")
        assert error_line_count >= 3
        assert error_line_count % 3 == 0
        for chunk in text.split("Add('line', name='categorical_bar_error_")[1:]:
            assert "Set('Line/color', '#111111')" in chunk.split("To('..')", 1)[0]
        bar_groups = spec["categorical"]["groups"]
        assert text.count("Add('line', name='categorical_bar_outline_") == (
            3 * len(bar_groups)
        )
        for group, chunks in zip(
            bar_groups,
            [
                text.split(f"Add('line', name='categorical_bar_outline_{index}_")[1:]
                for index in range(1, len(bar_groups) + 1)
            ],
            strict=True,
        ):
            assert len(chunks) == 3
            for chunk in chunks:
                outline_chunk = chunk.split("To('..')", 1)[0]
                assert "Set('Line/hide', True)" in outline_chunk
                assert f"Set('Line/color', '{group['keyline_color']}')" in outline_chunk
                assert (
                    f"Set('Line/width', '{CATEGORICAL_BAR_LINE_WIDTH_PT}pt')"
                    in outline_chunk
                )
        assert (
            f"('solid', '{CATEGORICAL_BAR_LINE_WIDTH_PT}pt', "
            f"'{categorical_keyline_color('#222222')}', True)"
        ) in text
        assert text.find("Add('xy', name='series_1'") < text.find(
            "Add('bar', name='categorical_bar'"
        )
        label_provider_chunk = text.split(
            "Add('xy', name='category_axis_label_provider'", 1
        )[1].split("To('..')", 1)[0]
        assert "Set('marker', 'none')" in label_provider_chunk
        assert "Set('MarkerFill/hide', False)" in label_provider_chunk
        assert "Set('MarkerLine/hide', False)" in label_provider_chunk
        highest_error = max(
            group["bar_mean"] + group["bar_error"]
            for group in spec["categorical"]["groups"]
        )
        assert spec["axes"]["y"]["max"] > highest_error
    if template in {"box", "box_strip"}:
        text = document.read_text(encoding="utf-8")
        expected_box_fraction = spec["categorical"]["visual_style"]["box_fill_fraction"]
        expected_native_scale = categorical_box_native_fill_scale(
            category_count=len(spec["categorical"]["groups"])
        )
        assert f"Set('Fill/transparency', {CATEGORICAL_BOX_FILL_TRANSPARENCY})" in text
        assert (
            f"Set('fillfraction', "
            f"{expected_box_fraction * expected_native_scale})" in text
        )
        assert spec["categorical"]["version"] == 2
        assert (
            spec["categorical"]["quartile_method"]
            == "linear_interpolation_at_(n_minus_1)_times_p"
        )
        assert spec["categorical"]["visual_style"]["raw_point_layout"] == "adaptive"
        assert (
            spec["categorical"]["visual_style"]["box_width_policy"]
            == "fixed_fraction_of_category_slot"
        )
        assert (
            spec["categorical"]["visual_style"]["raw_point_position_policy"]
            == "stable_hash_shuffled_even_slots"
        )
        assert spec["categorical"]["visual_style"]["box_width_mm"] == pytest.approx(
            spec["categorical"]["visual_style"]["category_slot_width_mm"] * CATEGORICAL_BAR_WIDTH_FRACTION
        )
        assert all(
            group["raw_points_within_box_width"]
            for group in spec["categorical"]["groups"]
        )
        assert all(
            group["raw_marker_glyphs_within_box_width"]
            for group in spec["categorical"]["groups"]
        )
        assert spec["categorical"]["visual_style"][
            "raw_marker_diameter_mm"
        ] == pytest.approx(2.0 * UNIFIED_MARKER_SIZE_PT * 25.4 / 72.0)
        box_chunks = [
            chunk.split("To('..')", 1)[0]
            for chunk in text.split("Add('boxplot', name='categorical_boxplot_")[1:]
        ]
        assert len(box_chunks) == len(
            [
                group
                for group in spec["categorical"]["groups"]
                if group["boxplot_eligible"]
            ]
        )
        for group, box_chunk in zip(
            [
                group
                for group in spec["categorical"]["groups"]
                if group["boxplot_eligible"]
            ],
            box_chunks,
            strict=True,
        ):
            assert f"Set('Fill/color', '{group['fill_color']}')" in box_chunk
            assert f"Set('Border/color', '{group['keyline_color']}')" in box_chunk
            assert (
                f"Set('Border/width', '{CATEGORICAL_BOX_LINE_WIDTH_PT}pt')" in box_chunk
            )
            assert "Set('Border/hide', False)" in box_chunk
            assert "Set('Whisker/color', '#111111')" in box_chunk
        for group in spec["categorical"]["groups"]:
            assert f"Set('MarkerFill/color', '{group['color']}')" in text
            assert f"Set('MarkerLine/color', '{group['color']}')" in text
        assert "Set('MarkerFill/transparency', 20)" in text
        assert "Set('MarkerLine/transparency', 20)" in text
        if template == "box_strip":
            for chunk in text.split("Add('xy', name='series_")[1:]:
                series_chunk = chunk.split("To('..')", 1)[0]
                if "Set('PlotLine/hide', True)" in series_chunk:
                    assert "Set('MarkerFill/hide', True)" not in series_chunk
                    assert "Set('MarkerLine/hide', True)" in series_chunk
        assert text.count("Add('line', name='categorical_box_median_") == len(
            box_chunks
        )
        for chunk in text.split("Add('line', name='categorical_box_median_")[1:]:
            median_chunk = chunk.split("To('..')", 1)[0]
            assert "Set('Line/color', '#111111')" in median_chunk
        assert "Add('line', name='categorical_box_outline_" not in text
        assert text.find("Add('xy', name='series_1'") < text.find(
            "Add('boxplot', name='categorical_boxplot_"
        )
        assert "Set('labels', 'category_axis_labels')" in text
        assert "Add('label', name='category_label_" not in text
    if template == "curve":
        text = document.read_text(encoding="utf-8")
        assert "Set('keyLength', '0.40cm')" in text
        for chunk in text.split("Add('xy', name=")[1:]:
            series_chunk = chunk.split("To('..')", 1)[0]
            if "Set('marker', 'none')" in series_chunk:
                assert "Set('MarkerFill/hide', True)" in series_chunk
                assert "Set('MarkerLine/hide', True)" in series_chunk


def test_explicit_axis_that_clips_marker_reports_visual_extent_violation() -> None:
    series = [
        StudioSeries(
            label="edge",
            x_name="x",
            y_name="y",
            x_values=(1.0, 10.0),
            y_values=(1.0, 100.0),
            color="#374E55",
            marker="circle",
            marker_size=2.0,
        )
    ]
    request = {"render_options": {"y_max": 100.0}}
    expanded, diagnostics = _expand_axis_for_visual_extents(
        _VeuszAxisContract(x_min=1.0, x_max=11.0, y_min=1.0, y_max=100.0),
        request=request,
        render_options={"xscale": "linear", "yscale": "linear"},
        template_id="point_line",
        series=series,
        categorical_contract=None,
        style=_VeuszStyleContract(),
        width_mm=60.0,
        height_mm=55.0,
    )

    assert expanded.y_max == 100.0
    assert diagnostics["axes"]["y"]["status"] == "unsafe_explicit_bound"
    assert any(
        item["axis"] == "y" and item["side"] == "upper"
        for item in diagnostics["violations"]
    )


def test_auto_log_axis_compacts_empty_outer_decades_before_glyph_clearance() -> None:
    series = [
        StudioSeries(
            label="log",
            x_name="x",
            y_name="y",
            x_values=(0.1, 100.0),
            y_values=(240.76, 142190.0),
            color="#374E55",
            marker="circle",
            marker_size=2.0,
        )
    ]

    axis = _veusz_axis_contract(
        {
            "xscale": "log",
            "yscale": "log",
            "y_min": 1.0,
            "y_max": 500000.0,
            "y_ticks": [1.0, 10.0, 100.0, 1000.0, 10000.0, 100000.0],
        },
        template_id="point_line",
        series=series,
        explicit_render_options={},
    )

    assert axis.y_min == 100.0
    assert axis.y_max == pytest.approx(142190.0 * 1.10)


def test_auto_log_axis_preserves_internal_legend_clearance_reserve() -> None:
    series = [
        StudioSeries(
            label="log",
            x_name="x",
            y_name="y",
            x_values=(0.0017, 3.0104),
            y_values=(0.000719357, 1.86749e14),
            color="#374E55",
        )
    ]

    axis = _veusz_axis_contract(
        {
            "xscale": "log",
            "yscale": "log",
            "y_min": 1.885997683632129e-05,
            "y_max": 2.054239e14,
            "_legend_placement_diagnostics": {"axis_reserve": {"side": "bottom"}},
        },
        template_id="curve",
        series=series,
        explicit_render_options={},
    )

    assert axis.y_min == pytest.approx(1.885997683632129e-05)


@pytest.mark.parametrize("rule_id", ["torque_curve", None])
@pytest.mark.parametrize("explicit_bounds", [False, True])
def test_torque_auto_legend_measures_overlap_and_respects_explicit_bounds(
    rule_id: str | None, explicit_bounds: bool
) -> None:
    from sciplot_core.studio_core.veusz_spec_layout import build_veusz_layout_issues

    trace = (2, 43, 20, 8, 38, 20, 2, 41, 20, 2, 35, 5)
    series = [
        StudioSeries(
            label=f"A{index}ZN{index}",
            x_name=f"x_{index}",
            y_name=f"y_{index}",
            x_values=tuple(float(point * 500) for point in range(len(trace))),
            y_values=tuple(value + index * 0.1 for value in trace),
            color="#222222",
        )
        for index in range(6)
    ]
    original_points = [(item.x_values, item.y_values) for item in series]
    options = {
        "legend_position": "auto",
        "series_label_mode": "legend",
        "size": "60x55",
        **({"y_min": 0.0, "y_max": 50.0} if explicit_bounds else {}),
    }
    request = {
        "rule_id": rule_id,
        "render_options": options,
        "explicit_render_option_keys": ["y_min", "y_max"] if explicit_bounds else [],
    }
    axis_info = {"x_label": "Time (s)", "y_label": "Screw torque (N·m)"}

    resolved = _apply_readability_render_defaults(
        options,
        request=request,
        axis_info=axis_info,
        series=series,
        template_id="curve",
    )
    placement = resolved["_legend_placement_diagnostics"]
    issues = build_veusz_layout_issues(
        request=request,
        render_options=resolved,
        template_id="curve",
        series=series,
        axis_info=axis_info,
        axis_contract=_veusz_axis_contract(
            resolved, template_id="curve", series=series
        ),
        categorical_contract=None,
        factor_legend=None,
        show_key=True,
    )
    legend_issues = [item for item in issues if item["id"].startswith("legend_")]

    assert resolved["size"] == "60x55"
    assert [(item.x_values, item.y_values) for item in series] == original_points
    if explicit_bounds:
        assert (resolved["y_min"], resolved["y_max"]) == (0.0, 50.0)
        assert placement["minimum_curve_clearance_mm"] == 0.0
        assert "axis_reserve" not in placement
        assert any(
            item["id"] == "legend_curve_clearance_below_target"
            and item["severity"] == "critical"
            for item in legend_issues
        )
    else:
        assert placement["clearance_status"] == "safe"
        assert placement["minimum_curve_clearance_mm"] >= 2.0
        assert placement["axis_reserve"]["side"] == "top"
        assert legend_issues == []
