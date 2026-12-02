"""Selected decimal convention must reach every channel of the actual readers."""
import re
from pathlib import Path

import pytest

from sciplot_core.semantic_sources.ftir_sources import resolve_ftir_scientific_transform
from sciplot_core.semantic_sources.rheology_interval import _read_rheology_interval_series
from sciplot_core.semantic_sources.rheology_tts_source import read_tts_blocks
from sciplot_core.semantic_sources.torque_sources import _read_torque_series


@pytest.mark.parametrize("reader", ["ftir", "torque", "interval"])
def test_locale_preserves_measurements_and_thousands_grouping(tmp_path, reader):
    headers = {"ftir": "", "torque": "Time (s)\tScrew Torque (N m)\n",
               "interval": "Interval data:\tTime (s)\tShear stress (Pa)\n"}
    prefix = "\t" if reader == "interval" else ""
    def read(name, rows):
        source = tmp_path / (name + ".tsv")
        source.write_text(headers[reader] + "".join(
            prefix + x + "\t" + y + "\n" for x, y in rows))
        if reader == "ftir":
            return resolve_ftir_scientific_transform(source).series[0].points
        if reader == "torque":
            return _read_torque_series(source).points
        return _read_rheology_interval_series(
            source, y_candidates=("shearstress",), y_label="Shear stress", y_unit="Pa",
        ).points

    expected = ((0.5, 3.5), (1234.5, 7.125))
    assert read("period", [("0.5", "3.5"), ("1,234.5", "7.125")]) == expected
    assert read("comma", [("0,5", "3,5"), ("1.234,5", "7,125")]) == expected
    with pytest.raises(ValueError, match="mix point-decimal and comma-decimal"):
        read("conflict", [("0.5", "3,5"), ("1.5", "7.125")])
    with pytest.raises(ValueError, match="ambiguous"):
        read("ambiguous", [("1", "7,125"), ("2", "1,345")])


def test_tts_measured_temperature_and_torque_share_frequency_interval_locale(tmp_path: Path):
    from test_rheology_tts import _block

    text = _block("A", 170.5)
    def read(label, text):
        path = tmp_path / (label + ".csv")
        path.write_text(text, encoding="utf-16")
        return read_tts_blocks(path)["blocks"][0]

    point = read("point", text)
    comma_text = re.sub(r"(?<=\d)\.(?=\d)", ",", text)
    comma = read("comma", comma_text)
    assert comma["points"] == point["points"]
    assert comma["nominal_temperature_C"] == 170.5
    assert comma["actual_temperature_C"] == point["actual_temperature_C"]
    assert comma["points"][0]["temperature_C"] == pytest.approx(170.7)
    assert comma["points"][0]["torque_mNm"] == 0.01
    with pytest.raises(ValueError, match="mix point-decimal and comma-decimal"):
        read("mixed", comma_text.replace("\t0,01\t", "\t0.01\t", 1))


@pytest.mark.parametrize(
    "bad_rows, message",
    [
        ("\t0.5\t3,5\n\t1.5\t7.125\n", "mix point-decimal and comma-decimal"),
        ("\t0,5\t1.2,5\n\t1,5\t7,125\n", "malformed separator grouping"),
    ],
    ids=("mixed", "malformed"),
)
def test_interval_decimal_error_applies_only_to_selected_result(tmp_path, bad_rows, message):
    source = tmp_path / "relaxation.tsv"
    header = "Interval data:\tTime (s)\tShear stress (Pa)\n"
    good_rows = "\t0,5\t3,5\n\t1,5\t7,125\n"

    def read(preconditioning, relaxation, *, preferred=("stress relaxation",)):
        source.write_text(
            f"Result:\tPreconditioning\t\n{header}{preconditioning}"
            f"Result:\tStress relaxation\t\n{header}{relaxation}"
        )
        return _read_rheology_interval_series(
            source,
            y_candidates=("shearstress",), y_label="Shear stress", y_unit="Pa",
            preferred_result_tokens=preferred,
        )

    longer_bad_result = bad_rows + "\t2,5\t3,5\n"
    curve = read(longer_bad_result, good_rows)
    assert curve.points == ((0.5, 3.5), (1.5, 7.125))
    assert curve.diagnostics["selected_result_label"] == "Stress relaxation"
    with pytest.raises(ValueError, match=message):
        read(good_rows, bad_rows)
    with pytest.raises(ValueError, match=message):
        read(longer_bad_result, good_rows, preferred=())
