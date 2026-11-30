from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

import sciplot_core.semantic_sources.torque_sources as torque_sources
from sciplot_core.semantic import prepare_semantic_source
from sciplot_core.semantic_sources.models import CurveSeriesPayload
from sciplot_core.semantic_sources.torque_event_selection import (
    _auto_torque_event_selection,
)
from sciplot_core.semantic_sources.torque_sources import (
    _read_torque_full_series,
    _read_torque_series,
)


_CURATION_POINTS = (
    (10.0, 2.0),
    (20.0, 18.0),
    (30.0, 12.0),
    (40.0, 7.0),
    (50.0, 3.0),
)


def _confident_detector_points() -> tuple[tuple[float, float], ...]:
    responses = (
        [1.0] * 3
        + [40.0]
        + [10.0 + float(index % 11) for index in range(36)]
        + [1.0] * 8
    )
    return tuple(
        (100.0 + 10.0 * index, response) for index, response in enumerate(responses)
    )


def _write_torque_source(
    path: Path,
    points: tuple[tuple[float, float], ...],
    *,
    x_header: str = "Time",
    x_unit: str = "s",
    y_unit: str = "N.m",
) -> None:
    path.write_text(
        f"{x_header},Screw Torque\n"
        f"{x_unit},{y_unit}\n"
        + "".join(f"{time},{torque}\n" for time, torque in points),
        encoding="utf-8",
    )


def test_torque_reader_uses_shared_utf16_text_fallback(tmp_path: Path) -> None:
    source = tmp_path / "utf16_tab.txt"
    source.write_text(
        "Time\tScrew Torque\tComment\ns\tN.m\t\nmetadata only\n0\t1\n1\t2\n",
        encoding="utf-16",
    )

    series = _read_torque_full_series(source)

    assert series.points == ((0.0, 1.0), (1.0, 2.0))


def test_torque_reader_does_not_retry_programming_failures(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.csv"

    def fail_reader(_source: Path) -> pd.DataFrame:
        raise RuntimeError("reader invariant failed")

    monkeypatch.setattr(torque_sources, "read_raw_table", fail_reader)

    with pytest.raises(RuntimeError, match="reader invariant failed"):
        _read_torque_full_series(source)


@pytest.mark.parametrize(
    ("cadence", "unit", "expected_factor", "expected_method"),
    [
        (1.0, "s", 1.0, "index_cadence_identity"),
        (2.0, "min", 120.0, "index_cadence_minute_to_second"),
    ],
)
def test_torque_reader_uses_explicit_vendor_index_cadence(
    tmp_path: Path,
    cadence: float,
    unit: str,
    expected_factor: float,
    expected_method: str,
) -> None:
    source = tmp_path / "instrument_index.txt"
    _write_torque_source(
        source,
        ((0.0, 1.0), (1.0, 2.0), (2.0, 3.0)),
        x_header="Index",
        x_unit=f"Index counts every {cadence:g} {unit}",
    )

    series = _read_torque_full_series(source)

    assert series.points == (
        (0.0, 1.0),
        (expected_factor, 2.0),
        (2.0 * expected_factor, 3.0),
    )
    assert series.x_unit == "s"
    assert (series.diagnostics or {})["x_unit_conversion"] == {
        "source_unit": f"{cadence:g} {unit} per index",
        "canonical_unit": "s",
        "factor": expected_factor,
        "method": expected_method,
        "unit_detection": "detected_from_index_cadence",
    }


def test_prepare_without_curation_preserves_full_absolute_torque_source(
    tmp_path: Path,
) -> None:
    source = tmp_path / "synthetic_curve.csv"
    source_points = _confident_detector_points()
    _write_torque_source(source, source_points)

    candidate = _auto_torque_event_selection(_read_torque_full_series(source))
    assert candidate["source"] == "auto_detected"
    assert candidate["needs_human_review"] is False

    resolved = _read_torque_series(source)
    assert resolved.points == source_points
    assert (resolved.x_unit, resolved.y_unit) == ("s", "N·m")
    diagnostics = dict(resolved.diagnostics or {})
    assert diagnostics["x_unit_conversion"] == {
        "source_unit": "s",
        "canonical_unit": "s",
        "factor": 1.0,
        "method": "identity",
        "unit_detection": "detected_from_adjacent_unit_row",
    }
    assert diagnostics["y_unit_conversion"] == {
        "source_unit": "N.m",
        "canonical_unit": "N·m",
        "factor": 1.0,
        "method": "identity",
        "unit_detection": "detected_from_adjacent_unit_row",
    }
    assert diagnostics["event_selection"]["source"] == "full_curve"
    assert diagnostics["event_selection"]["start_s"] == source_points[0][0]
    assert diagnostics["event_selection"]["end_s"] == source_points[-1][0]
    assert diagnostics["event_selection"]["time_zero"] == "absolute"
    assert diagnostics["source_point_count"] == len(source_points)
    assert diagnostics["selected_point_count"] == len(source_points)

    prepared = prepare_semantic_source(
        source,
        output_dir=tmp_path / "prepared",
        semantic={"semantic_family": "torque_curve", "rule_id": "torque_curve"},
    )
    parameters = prepared["transform_steps"][0]["parameters"]
    assert parameters["automatic_event_selection_applied"] is False
    assert parameters["event_selection_policy"] == "explicit_curation_or_full_source"
    assert parameters["event_selections"][0]["source"] == "full_curve"
    assert (
        parameters["event_selections"][0]["x_unit_conversion"]
        == diagnostics["x_unit_conversion"]
    )
    assert (
        parameters["event_selections"][0]["y_unit_conversion"]
        == diagnostics["y_unit_conversion"]
    )

    table = pd.read_csv(prepared["processed_source"], header=None)
    output_points = tuple(
        (float(time), float(torque))
        for time, torque in table.iloc[3:, :2].itertuples(index=False, name=None)
    )
    assert output_points == source_points


def test_explicit_torque_window_does_not_substitute_full_trace(tmp_path: Path):
    source = tmp_path / "elapsed.csv"
    points = ((0.0, 2.0), (1.0, 18.0), (2.0, 12.0))
    _write_torque_source(source, points)
    original = source.read_bytes()

    def read_window(start, end):
        return _read_torque_series(
            source,
            curation={"samples": [{
                "source_path": str(source.resolve()),
                "start_s": start,
                "end_s": end,
                "time_zero": "absolute",
            }]},
        )

    assert read_window(0, 1).points == points[:2]
    with pytest.raises(ValueError, match=r"\[4, 5\] s.*contains no acquired points"):
        read_window(4, 5)
    assert _read_torque_series(source).points == points
    assert source.read_bytes() == original


def test_torque_minutes_are_converted_before_second_based_curation(
    tmp_path: Path,
) -> None:
    source = tmp_path / "minutes.csv"
    _write_torque_source(
        source,
        ((0.0, 2.0), (1.0, 18.0), (2.0, 12.0)),
        x_unit="min",
    )

    full = _read_torque_full_series(source)
    assert full.points == ((0.0, 2.0), (60.0, 18.0), (120.0, 12.0))
    assert (full.diagnostics or {})["x_unit_conversion"] == {
        "source_unit": "min",
        "canonical_unit": "s",
        "factor": 60.0,
        "method": "minute_to_second",
        "unit_detection": "detected_from_adjacent_unit_row",
    }

    curated = _read_torque_series(
        source,
        curation={
            "samples": [
                {
                    "source_path": str(source.resolve()),
                    "start_s": 60.0,
                    "end_s": 120.0,
                    "time_zero": "absolute",
                    "source": "explicit_curation",
                }
            ]
        },
    )
    assert curated.points == ((60.0, 18.0), (120.0, 12.0))
    assert (curated.diagnostics or {})["event_selection"]["x_unit_conversion"][
        "factor"
    ] == 60.0


@pytest.mark.parametrize(
    ("x_header", "x_unit", "y_unit", "error"),
    (
        ("Index", "count", "N.m", "Index alone is not time evidence"),
        (
            "Index",
            "Index counts every 0 s",
            "N.m",
            "Index cadence must be positive",
        ),
        (
            "Index",
            "Index counts every -1 s",
            "N.m",
            "Index cadence must be positive",
        ),
        (
            "Index",
            f"Index counts every {'1' + ('0' * 400)} s",
            "N.m",
            "Index cadence must be positive and finite",
        ),
        (
            "Index",
            f"Index counts every {'1' + ('0' * 307)} h",
            "N.m",
            "Index cadence must convert to finite seconds",
        ),
        (
            "Index",
            "Index counts every 1 fortnight",
            "N.m",
            "Unsupported torque time unit",
        ),
        ("Time", "", "N.m", "Torque time unit is missing"),
        ("Time", "day", "N.m", "Unsupported torque time unit"),
        ("Time", "s", "", "Torque response unit is missing"),
        ("Time", "s", "lbf.ft", "Unsupported torque response unit"),
    ),
    ids=[None, None, None, "non-finite-index-cadence", "index-hours-overflow-seconds", None, None, None, None, None],
)
def test_torque_prepare_rejects_unverified_units_before_processed_write(
    tmp_path: Path,
    x_header: str,
    x_unit: str,
    y_unit: str,
    error: str,
) -> None:
    source = tmp_path / "unverified.csv"
    _write_torque_source(
        source,
        ((0.0, 1.0), (1.0, 2.0)),
        x_header=x_header,
        x_unit=x_unit,
        y_unit=y_unit,
    )
    output_dir = tmp_path / "prepared"

    with pytest.raises(ValueError, match=error):
        prepare_semantic_source(
            source,
            output_dir=output_dir,
            semantic={"semantic_family": "torque_curve", "rule_id": "torque_curve"},
        )

    assert not (output_dir / "processed" / "torque_comparison.csv").exists()


def test_explicit_torque_curation_honors_each_time_zero_mode(tmp_path: Path) -> None:
    source = tmp_path / "synthetic_curve.csv"
    _write_torque_source(source, _CURATION_POINTS)

    def curated(mode: str) -> CurveSeriesPayload:
        return _read_torque_series(
            source,
            curation={
                "samples": [
                    {
                        "source_path": str(source.resolve()),
                        "start_s": 20.0,
                        "end_s": 40.0,
                        "time_zero": mode,
                        "source": "explicit_curation",
                    }
                ]
            },
        )

    assert curated("absolute").points == (
        (20.0, 18.0),
        (30.0, 12.0),
        (40.0, 7.0),
    )
    expected_rebased = ((0.0, 18.0), (10.0, 12.0), (20.0, 7.0))
    assert curated("start_s").points == expected_rebased
    assert curated("selected_first").points == expected_rebased
