"""A DMA temperature is an observed quantity, not any K-labelled series."""

from pathlib import Path

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.semantic_sources import dma_sources
from sciplot_core.semantic_sources.dma_temperature_transform import resolve_dma_temperature_transform


def test_dma_uses_one_exact_ordered_physical_pair_per_sample(tmp_path, monkeypatch):
    original = tmp_path / "DMA.csv"
    original.write_text("Temperature,00 Storage Modulus,Temperature,0 Storage Modulus\n"
                        "K,kPa,°C,GPa\n"
                        "283.15,3.611,10,.011\n"
                        "281.15,,9,0\n"
                        "281.15,-3.611,8,-.001\n"
                        ",,7,.005\n"
                        "277.15,0,6,.004\n"
                        ",,5,.003\n"
                        ",,4,.002\n")
    original_sha = file_sha256(original)
    reader = dma_sources.read_raw_table
    reads = []

    def read_once(*args, **kwargs):
        reads.append(args[0])
        return reader(*args, **kwargs)

    monkeypatch.setattr(dma_sources, "read_raw_table", read_once)
    report = resolve_dma_temperature_transform(original)
    assert reads == [original] and report.selected_sources == (original,)
    assert file_sha256(original) == original_sha
    first, second = report.series
    assert (first.sample, second.sample) == ("00", "0")
    x = first.diagnostics
    assert (x["source_x_column_index"], x["source_y_column_index"], x["source_header_row_index"]) == (0, 1, 0)
    assert (x["source_x_unit"], x["source_y_unit"],
            x["source_x_unit_detection_row_index"], x["source_y_unit_detection_row_index"]) == ("K", "kPa", 1, 1)
    assert [x[key] for key in ("occupied_row_count", "missing_coordinate_row_count", "trailing_padding_row_count")] == [5, 2, 2]
    assert first.dma_temperature_measurement.sample_position == "dma-temperature:0:0:1"
    assert second.dma_temperature_measurement.sample_position == "dma-temperature:0:2:3"
    assert [(row.row_index, row.temperature, row.storage_modulus) for row in first.dma_temperature_measurement.rows] == [
        (2, 283.15, 3.611), (3, 281.15, None), (4, 281.15, -3.611), (5, None, None), (6, 277.15, 0.0)]
    assert dma_sources.dma_temperature_display_rows(first) == (
        (10.0, 3.611 * .001), (8.0, None), (8.0, -3.611 * .001), (None, None), (4.0, 0.0))
    assert first.points == ((10.0, 3.611 * .001), (8.0, -3.611 * .001), (4.0, 0.))
    assert second.points[1:3] == ((9., 0.), (8., -1.))
    assert report.contract.to_payload()["output"]["series"][0]["physical_rows"] == dict(
        sample_position="dma-temperature:0:0:1", first=2, end=7, occupied=5, missing=2, trailing_padding=2)

    frame = reader(original, preserve_na_tokens=True)
    assert dma_sources._read_dma_temperature_series(original, raw=frame) == list(report.series)
    assert reads == [original]  # A held original frame does not cause another read.


@pytest.mark.parametrize("header", [
    "Temperature Ramp Rate (K)", "Temperature Derivative (K)", "Temperature Rate (°C)",
    "Programmed Temperature (K)", "Setpoint Temperature (K)", "Temperature (set) (K)",
    "Temperature (programmed) [K]", "Ambient Temperature (K)",
])
def test_dma_explicit_header_and_kelvin_alone_cannot_claim_measured_temperature(tmp_path, header):
    original = tmp_path / "DMA-rate.csv"
    original.write_text(f"{header},00 Storage Modulus (kPa)\n273.15,100\n281.15,80\n")
    frozen = file_sha256(original)
    with pytest.raises(ValueError, match="measured absolute Temperature"):
        dma_sources.require_dma_temperature_measured_pair(header, "00 Storage Modulus (kPa)")
    with pytest.raises(ValueError, match="measured absolute Temperature"):
        resolve_dma_temperature_transform(original)
    assert file_sha256(original) == frozen


@pytest.mark.parametrize(("header", "units", "expected"), [
    ("Temperature (K/min)", "K,Pa\n", "Unsupported DMA temperature unit"),
    ("Temperature (°F) (K)", "", "Unsupported DMA temperature unit"),
    ("Temperature (K) (°C)", "", "Conflicting DMA temperature units"),
    ("Temperature (K)", "°C,Pa\n", "Conflicting DMA temperature units"),
    ("Temperature (K)", "°F,Pa\n", "Unsupported DMA temperature unit"),
    ("Temperature", "", "Missing DMA temperature unit"),
])
def test_dma_rejects_contradictory_or_unsupported_temperature_evidence(tmp_path, header, units, expected):
    original = tmp_path / "evidence.csv"
    original.write_text(f"{header},00 Storage Modulus (Pa)\n{units}273.15,100\n281.15,80\n")
    with pytest.raises(ValueError, match=expected):
        resolve_dma_temperature_transform(original)


def test_dma_requires_explicit_physical_identity_for_literal_duplicate(tmp_path):
    original = tmp_path / "two physical pairs.csv"
    original.write_text("Measured temperature K,Same E′ (Pa),Temperature (°C),Same Storage Modulus (MPa)\n"
                        "273.15,2000000,0,3\n281.15,0,8,-1\n")
    first, last = dma_sources._read_dma_temperature_series(original)
    assert first.sample == last.sample == "Same"
    assert first.dma_temperature_measurement.sample_position != last.dma_temperature_measurement.sample_position
    with pytest.raises(ValueError, match="unique sample labels"):
        resolve_dma_temperature_transform(original)
    assert dma_sources.dma_temperature_physical_role("Observed storage modulus / loss modulus (Pa)") is None

    original.write_text("Temperature (°C),Unknown storage modulus (MPa)\n0,2\n4,1\n"
                        "Temperature (°C),Unknown storage modulus (MPa)\n8,0\n12,-1\n")
    with pytest.raises(ValueError, match="Multiple competing DMA header rows"):
        resolve_dma_temperature_transform(original)
