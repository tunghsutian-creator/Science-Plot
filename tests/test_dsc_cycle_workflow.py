from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from sciplot_core._paths import resolve_fixture_path
from sciplot_core.materials_rules import compute_analysis_metrics, get_rule
from sciplot_core.semantic import prepare_semantic_source
from sciplot_core.studio import StudioSeries
from sciplot_core.studio_render.readability_defaults import _apply_readability_render_defaults
from sciplot_core.studio_render.series_transforms import (
    _apply_template_series_transforms,
)


def _dsc_sheet(*, cooling: bool) -> pd.DataFrame:
    temperatures = [280.0 - 2.0 * index for index in range(126)]
    if not cooling:
        temperatures = list(reversed(temperatures))
    rows: list[list[object]] = [
        ["Time", "Temperature", "Heat flow"],
        ["min", "°C", "W/g"],
    ]
    rows.extend(
        [index * 0.2, temperature, 0.002 * temperature]
        for index, temperature in enumerate(temperatures)
    )
    return pd.DataFrame(rows)


def _write_cycle_workbook(path: Path) -> None:
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        _dsc_sheet(cooling=True).to_excel(
            writer, sheet_name="Cooling", header=False, index=False
        )
        _dsc_sheet(cooling=False).to_excel(
            writer, sheet_name="Heating", header=False, index=False
        )


def _stack_source_series() -> list[StudioSeries]:
    return [
        StudioSeries(
            label="A",
            x_name="x1",
            y_name="y1",
            x_values=(30.0, 100.0, 180.0, 280.0),
            y_values=(-0.2, 0.1, 1.8, 0.0),
            color="#222222",
        ),
        StudioSeries(
            label="B",
            x_name="x2",
            y_name="y2",
            x_values=(30.0, 100.0, 180.0, 280.0),
            y_values=(-1.0, 0.2, 5.0, 0.1),
            color="#3568C0",
        ),
    ]


def test_dsc_curve_rejects_ambiguous_cycle_sheets_without_phase_projection(
    tmp_path: Path,
) -> None:
    workbook = tmp_path / "cycle.xlsx"
    _write_cycle_workbook(workbook)

    with pytest.raises(ValueError, match="More than one source table"):
        prepare_semantic_source(
            workbook,
            output_dir=tmp_path / "prepared",
            semantic={"semantic_family": "dsc_curve"},
        )

    assert not (
        tmp_path / "prepared" / "processed" / "dsc_cycle_comparison.csv"
    ).exists()


def test_dsc_curve_no_longer_selects_full_peak_stacking_implicitly() -> None:
    source_series = _stack_source_series()
    dsc_default = _apply_template_series_transforms(
        source_series,
        request={"rule_id": "dsc_curve", "template": "stacked_curve"},
        render_options={},
    )
    generic_default = _apply_template_series_transforms(
        source_series,
        request={"template": "stacked_curve"},
        render_options={},
    )
    explicit_envelope = _apply_template_series_transforms(
        source_series,
        request={"template": "stacked_curve"},
        render_options={"stack_peak_envelope": True},
    )

    assert dsc_default == generic_default
    assert dsc_default != explicit_envelope

    default_axis = _apply_readability_render_defaults(
        {},
        request={"rule_id": "dsc_curve", "template": "stacked_curve"},
        axis_info={"x_label": "Temperature", "y_label": "Heat flow"},
        series=dsc_default,
        template_id="stacked_curve",
    )
    explicit_axis = _apply_readability_render_defaults(
        {"stack_peak_envelope": True},
        request={"template": "stacked_curve"},
        axis_info={"x_label": "Temperature", "y_label": "Heat flow"},
        series=explicit_envelope,
        template_id="stacked_curve",
    )
    assert "stack_full_peak_envelope_axis" not in default_axis.get(
        "_autofixes_applied", []
    )
    assert "stack_full_peak_envelope_axis" in explicit_axis["_autofixes_applied"]


def test_dsc_declared_source_polarity_preserves_peak_heights_and_house_y_axis() -> None:
    from dataclasses import replace

    from sciplot_core.request_contract import normalize_render_options
    from sciplot_core.studio_core.guide_contracts import reference_guide_line_contracts
    from sciplot_core.studio_core.semantic_validation import _visual_data_transforms
    from sciplot_core.studio_render.domain_defaults import _apply_domain_render_defaults

    template = "stacked_curve"
    request = {"rule_id": "dsc_curve", "template": template}
    axes = {"x_label": "Temperature", "y_label": "Heat flow (W/g)"}
    source_up = _stack_source_series()
    source_down = [replace(item, y_values=tuple(-y for y in item.y_values)) for item in source_up]
    output = []
    for polarity, source, factor in (("up", source_up, 1), ("down", source_down, -1)):
        options = normalize_render_options(
            {"dsc_source_endotherm": polarity, "show_y_ticks": False}, template=template
        )
        options = _apply_domain_render_defaults(options, request=request, axis_info=axes)
        assert options["show_y_ticks"] is True
        assert "y_ticks" not in options  # no substitute for house tick density
        displayed = _apply_template_series_transforms(
            source, request=request, render_options=options
        )
        for actual, original in zip(displayed, source, strict=True):
            assert actual.x_values == original.x_values
            assert [value - actual.y_values[0] for value in actual.y_values] == pytest.approx(
                [factor * (value - original.y_values[0]) for value in original.y_values]
            )
        output.append(displayed)
        assert options["dsc_arrow_placement"] == "title_text"
        assert reference_guide_line_contracts({"render_options": options}) == []
        witness = _visual_data_transforms(
            template_id=template, render_options=options, series_count=len(source)
        )[0]
        assert (witness["source_endotherm"], witness["display_endotherm"], witness["multiplier"]) == (
            polarity, "up", factor
        )
    assert output[0] == output[1]
    assert source_down[1].y_values == (1.0, -0.2, -5.0, -0.1)
    assert reference_guide_line_contracts({"render_options": {}}) == []
    with pytest.raises(ValueError, match="DSC polarity"):
        _apply_domain_render_defaults(
            {"dsc_source_endotherm": "down"},
            request={"template": template, "rule_id": "ftir_spectrum"},
            axis_info=axes,
        )
    with pytest.raises(ValueError, match="declared by the source"):
        normalize_render_options({"dsc_source_endotherm": "unknown"}, template=template)


def test_dsc_gutter_key_preserves_physical_anchor_and_plain_title() -> None:
    from sciplot_core.request_contract import normalize_render_options
    from sciplot_core.studio_render.axes_spec import _dsc_gutter_label, _dsc_title_glyph
    from sciplot_core.studio_render.models import _VeuszStyleContract

    style = _VeuszStyleContract()
    for direction in ("up", "down"):
        opts = normalize_render_options({"dsc_source_endotherm": direction},
                                        template="stacked_curve")
        assert _dsc_title_glyph("Heat flow", opts) == "Heat flow, Exo down"
        assert _dsc_gutter_label(opts, style, 60) == []
        opts["dsc_arrow_placement"] = "gutter"
        assert _dsc_title_glyph("Heat flow", opts) == "Heat flow"
        for width in (60, 120, 180):
            key, = _dsc_gutter_label(opts, style, width)
            plot_width = width - style.left_margin_mm - style.right_margin_mm
            assert style.left_margin_mm + key["x"] * plot_width == pytest.approx(2.5)
            assert key["label"] == "Exo ↓" and key["y"] == 0.86
            assert key["text_size_pt"] == style.legend_font_size_pt
            assert key["clip"] is False and key["positioning"] == "relative"
    assert _dsc_gutter_label({}, style, 60) == []
    assert _dsc_gutter_label({"dsc_source_endotherm": "up", "dsc_arrow_placement": "margin"}, style, 60) == []


def test_dsc_title_glyph_is_opt_in_and_replaces_the_margin_arrow() -> None:
    from sciplot_core.request_contract import normalize_render_options
    from sciplot_core.studio_core.guide_contracts import reference_guide_line_contracts
    from sciplot_core.studio_render.axes_spec import _dsc_title_glyph

    label = "Heat flow (W g⁻¹)"
    default = {"dsc_source_endotherm": "down"}
    assert _dsc_title_glyph(label, default) == label
    assert len(reference_guide_line_contracts({"render_options": default})) == 1
    options = normalize_render_options(
        {**default, "dsc_arrow_placement": "axis_title"}, template="stacked_curve"
    )
    title = _dsc_title_glyph(label, options)
    assert title.strip() == f"← {label}"
    assert reference_guide_line_contracts({"render_options": options}) == []
    with pytest.raises(ValueError, match="declared source polarity"):
        normalize_render_options({"dsc_arrow_placement": "axis_title"}, template="stacked_curve")
    with pytest.raises(ValueError, match="does not support"):
        normalize_render_options(options, template="point_line")


def test_dsc_analysis_metrics_remain_algorithmic_without_transition_identity(
    tmp_path: Path,
) -> None:
    fixture = resolve_fixture_path(str(get_rule("dsc_curve").fixture_path or ""))
    metrics = compute_analysis_metrics(
        source_path=fixture,
        processed_source=None,
        semantic={"rule_id": "dsc_curve", "axis_plan": {}},
        output_dir=tmp_path,
    )
    metric_ids = {str(item["metric"]) for item in metrics}

    assert all("tg" not in metric.casefold() for metric in metric_ids)
    assert metric_ids == {
        f"maximum_absolute_heat_flow_slope_temperature_C[{sample}]"
        for sample in ("UDC 2", "UDC 3", "UDC 4")
    } | {
        f"maximum_absolute_heat_flow_temperature_C[{sample}]"
        for sample in ("UDC 2", "UDC 3", "UDC 4")
    }


def test_dsc_explicit_physical_scan_feeds_plot_and_analysis_from_same_bound_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sciplot_core import task_control as control, task_execution as execution
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.materials_rules.analysis import compute_resolved_curve_metrics

    source = tmp_path / "cycle.csv"
    source.write_text("Temperature,Heat flow\n°C,W/g\nTrial,Trial\n"
                      "90,0\n100,2\n110,0\n100,-3\n95,-7\n90,0\n")
    original = source.read_bytes()
    semantic = {"rule_id": "dsc_curve", "semantic_family": "dsc_curve", "axis_plan": {}}
    unselected = compute_analysis_metrics(
        source_path=source, processed_source=None, semantic=semantic,
        output_dir=tmp_path / "full_cycle",
    )
    assert [value["status"] for value in unselected] == ["skipped", "skipped"]

    admitted = []

    def stop_before_native(_source, **options):
        admitted.append(options["_observed_plan"])
        return {"project_dir": str(tmp_path / "native"),
                "studio_run": {"ready_to_use": True, "failure_reason": None}}

    monkeypatch.setattr(execution, "create_project", stop_before_native)
    monkeypatch.setattr(control, "inspect_project", lambda _: {"source": {"current": True}})
    request = {"version": 1, "action": "create", "source": str(source), "rule_id": "dsc_curve"}
    for name, start, end, points, peak in (
        ("heat", 3, 6, ((90, 0), (100, 2), (110, 0)), 100),
        ("cool", 5, 9, ((110, 0), (100, -3), (95, -7), (90, 0)), 95),
    ):
        selected = {"sheet": None, "header_rows": [0], "unit_row": 1, "sample_row": 2,
                    "data_start_row": start, "data_end_row": end}
        result = control.start_task(
            {**request, "mapping": {"source_sha256": file_sha256(source),
                                    "table_selection": selected,
                                    "column_mapping": {"x_column": 0, "y_column": 1}}},
            task_dir=tmp_path / name,
        )
        assert result["status"] == "complete"
        observation = admitted[-1]
        transform = observation.scientific_source.transform
        assert len(transform.series) == 1
        trace = transform.series[0]
        assert trace.points == points
        metrics = compute_resolved_curve_metrics(transform, semantic=semantic)
        assert all(value["status"] == "ok" for value in metrics)
        assert metrics[1]["value"] == peak
    assert source.read_bytes() == original
