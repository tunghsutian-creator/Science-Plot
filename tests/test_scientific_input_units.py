"""Public source unit identity survives parsing and source previews."""
from pathlib import Path

import pytest

from sciplot_core.semantic_sources.rheology_sweep_sources import (
    _read_rheology_frequency_comparison_samples,
)
from sciplot_core.source_inspection import inspect_input_file
from sciplot_core.source_tables import load_curve_table, normalize_unit


def test_paired_source_keeps_pressure_and_viscosity_prefix_case(tmp_path: Path):
    source = tmp_path / "pressure.csv"
    source.write_text(
        "Time,Stress,Time,Stress,Time,Complex Viscosity,Time,Complex Viscosity\n"
        "s,[mPa],s,[MPa],s,mPa s,s,MPa·s\n"
        "A,A,B,B,C,C,D,D\n"
        "1,15,1,15,1,15,1,15\n"
    )
    curves = load_curve_table(source)
    assert [curve.y_unit for curve in curves] == [
        "mPa", "MPa", r"mPa$\cdot$s", r"MPa$\cdot$s",
    ]
    assert [curve.data.iloc[0]["y"] for curve in curves] == [15] * 4
    assert normalize_unit("mPa/s") == r"mPa$\cdot$s$^{-1}$"
    assert normalize_unit("MPa/s") == r"MPa$\cdot$s$^{-1}$"
    assert normalize_unit("mpa") == "mpa"  # No unambiguous SI prefix case was given.


@pytest.mark.parametrize(
    ("unit", "label"), [("Hz", "Frequency"), ("rad/s", "ω")],
)
def test_source_preview_distinguishes_hz_from_angular_frequency(tmp_path: Path, unit, label):
    source = tmp_path / "frequency.csv"
    source.write_text(
        f"Frequency,Storage Modulus\n{unit},Pa\nA,A\n11,15\n21,25\n"
    )
    curve, = load_curve_table(source)
    assert curve.x_label == label
    assert curve.data["x"].tolist() == [11, 21]
    preview = inspect_input_file(source)
    assert preview.model == "frequency_metric_sheet"
    assert preview.recommendations[0].inferred_mapping["x"] == label
    assert any(
        ("angular frequency" if unit == "rad/s" else "cyclic frequency") in line.lower()
        for line in preview.signals
    )


@pytest.mark.parametrize(
    ("unit", "value", "expected_method"),
    [("Pa s", 2500, "Pa_s_to_mPa_s"), ("mPa s", 2.5, "identity")],
)
def test_rheology_sweep_accepts_space_viscosity_product_and_converts_only_when_needed(
    tmp_path: Path, unit, value, expected_method,
):
    source = tmp_path / "viscosity.csv"
    source.write_text(
        f"Angular Frequency,Complex Viscosity\nrad/s,{unit}\n2,2.5\n"
    )
    sample, = _read_rheology_frequency_comparison_samples(source)
    assert sample.metric_units["complex_viscosity"] == "mPa·s"
    assert sample.rows[0]["complex_viscosity"] == value
    assert sample.metric_conversions["complex_viscosity"]["method"] == expected_method
    source.write_text(source.read_text().replace(f",{unit}\n", ",MPa s\n"))
    with pytest.raises(ValueError, match="Unsupported rheology unit"):
        _read_rheology_frequency_comparison_samples(source)
