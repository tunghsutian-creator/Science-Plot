"""Project an already normalized source onto the explicitly selected time display."""

from __future__ import annotations

from dataclasses import replace
import math

from sciplot_core.semantic_sources.models import (
    CurveSeriesPayload, StressRelaxationMeasurement, StressRelaxationObservation,
)


def _positive_point(point: tuple[float, float]) -> bool:
    time, response = point
    return math.isfinite(time) and math.isfinite(response) and time > 0


def _measurement(series: CurveSeriesPayload) -> StressRelaxationMeasurement | None:
    if series.relaxation_measurement is not None:
        return series.relaxation_measurement
    if series.x_unit != "s":
        return None  # The historical rendering route does not imply a time conversion.
    diagnostics = series.diagnostics or {}
    rows = diagnostics.get("source_paired_row_indices")
    originals = rows if isinstance(rows, (list, tuple)) and len(rows) == len(series.points) else (None,) * len(series.points)
    baseline = diagnostics.get("normalization_baseline_time")
    anchor_index = next((i for i, (time, _) in enumerate(series.points) if time == baseline), None)
    previous = None
    observations = []
    for row, (time, value) in zip(originals, series.points, strict=True):
        observations.append(StressRelaxationObservation(
            row, time, value, None, None,
            row is not None and previous is not None and row == previous + 1,
        ))
        previous = row
    return StressRelaxationMeasurement(
        tuple(observations), float(baseline) if anchor_index is not None else 0.0,
        "legacy_first_nonzero_stress" if anchor_index is not None else "supplied_clock_zero",
        tuple(range(len(observations))), anchor_index,
    )


def _retain_positive_stress_relaxation_time(
    series: CurveSeriesPayload, *, require_positive_anchor: bool = True,
) -> CurveSeriesPayload:
    baseline_time = (series.diagnostics or {}).get(
        "normalization_baseline_source_time",
        (series.diagnostics or {}).get("normalization_baseline_time"),
    )
    if (
        require_positive_anchor and isinstance(baseline_time, int | float)
        and math.isfinite(float(baseline_time))
        and float(baseline_time) <= 0.0
    ):
        raise ValueError(
            "The normalization anchor is not compatible with logarithmic time: "
            "its retained source time must be greater than zero."
        )
    retained = tuple(point for point in series.points if _positive_point(point))
    excluded_nonpositive_time = sum(
        math.isfinite(time_value) and time_value <= 0.0
        for time_value, _response_value in series.points
    )
    excluded_nonfinite_points = sum(
        not (math.isfinite(time_value) and math.isfinite(response_value))
        for time_value, response_value in series.points
    )
    if len(retained) < 2:
        raise ValueError(
            "Stress-relaxation logarithmic time rendering needs at least two "
            "finite points with time > 0."
        )
    return CurveSeriesPayload(
        sample=series.sample,
        x_label=series.x_label,
        x_unit=series.x_unit,
        y_label=series.y_label,
        y_unit=series.y_unit,
        points=retained,
        diagnostics={
            **(series.diagnostics or {}),
            "log_domain_source_point_count": len(series.points),
            "excluded_nonpositive_time_count": excluded_nonpositive_time,
            "excluded_nonfinite_log_domain_point_count": excluded_nonfinite_points,
            "log_domain_selected_point_count": len(retained),
            "time_log_domain_policy": (
                "retain only finite time > 0 for logarithmic time rendering"
            ),
        },
    )


def _project_stress_relaxation_time(
    series: CurveSeriesPayload, *, xscale: str, require_positive_anchor: bool = True,
) -> CurveSeriesPayload:
    if xscale not in {"log", "linear"}:
        raise ValueError("Stress-relaxation xscale must be log or linear.")
    selected = (_retain_positive_stress_relaxation_time(
        series, require_positive_anchor=require_positive_anchor,
    ) if xscale == "log" else series)
    measurement = _measurement(series)
    if measurement is not None and xscale == "log":
        measurement = replace(measurement, display_indices=tuple(
            i for i, point in enumerate(series.points) if _positive_point(point)
        ))
    return replace(
        selected, relaxation_measurement=measurement,
        diagnostics={**(selected.diagnostics or {}),
            "pre_display_point_count": len(series.points),
            "pre_display_first_point": list(series.points[0]),
            "active_display_scale": xscale,
            "display_excluded_point_count": len(series.points) - len(selected.points)},
    )
