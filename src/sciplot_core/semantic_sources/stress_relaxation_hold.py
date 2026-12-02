"""Detect and normalize the terminal strain-controlled relaxation hold."""

from __future__ import annotations

import math
from typing import Any

from sciplot_core.semantic_sources.models import (
    CurveSeriesPayload,
    StressRelaxationMeasurement,
    StressRelaxationObservation,
    _StressRelaxationHoldError,
)
from sciplot_core.semantic_sources.stress_relaxation_evidence import (
    build_stress_relaxation_hold_diagnostics,
    interval_candidate_counts,
    interval_numeric_x_counts,
    unmatched_interval_identity_counts,
)

from sciplot_core.semantic_sources.stress_relaxation_protocol import measured_onset


def _row_by_time(points: tuple[tuple[float, float], ...], intervals: tuple[int, ...],
                 rows: Any, hold: int) -> dict[float, int]:
    if not isinstance(rows, list) or len(rows) != len(points):
        return {}
    return {point[0]: row for point, interval, row in zip(points, intervals, rows, strict=True) if interval == hold}


def _column(diagnostics: Any, interval: int, axis: str) -> dict[str, Any]:
    return next(item[axis] for item in diagnostics["selected_interval_columns"] if item["interval_index"] == interval)


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    midpoint = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[midpoint]
    return (ordered[midpoint - 1] + ordered[midpoint]) / 2.0


def _normalize_strain_controlled_hold(
    response: CurveSeriesPayload,
    control: CurveSeriesPayload,
    *,
    y_label: str = "Normalized stress",
    y_unit: str = "sigma/sigma0",
    protocol: dict[str, Any] | None = None,
) -> CurveSeriesPayload:
    """Crop loading and normalize from a retained, source-time hold onset."""

    response_result = (response.diagnostics or {}).get("selected_result_index")
    control_result = (control.diagnostics or {}).get("selected_result_index")
    if response_result != control_result:
        raise _StressRelaxationHoldError(
            "Stress-relaxation response and shear-strain control were selected "
            "from different result sections."
        )

    response_diagnostics = response.diagnostics or {}
    control_diagnostics = control.diagnostics or {}
    response_intervals = tuple(
        int(value)
        for value in response_diagnostics.get("selected_interval_indexes", [])
    )
    control_intervals = tuple(
        int(value) for value in control_diagnostics.get("selected_interval_indexes", [])
    )
    if response_intervals != control_intervals:
        raise _StressRelaxationHoldError(
            "Stress-relaxation response and shear-strain control expose "
            "different interval indexes."
        )
    response_point_intervals = tuple(
        int(value)
        for value in response_diagnostics.get(
            "selected_point_interval_indexes",
            [],
        )
    )
    control_point_intervals = tuple(
        int(value)
        for value in control_diagnostics.get(
            "selected_point_interval_indexes",
            [],
        )
    )
    if response_intervals:
        if len(response_point_intervals) != len(response.points):
            raise _StressRelaxationHoldError(
                "Stress-relaxation response interval identity is incomplete."
            )
        if len(control_point_intervals) != len(control.points):
            raise _StressRelaxationHoldError(
                "Shear-strain control interval identity is incomplete."
            )
        hold_interval_index = response_intervals[-1]
    else:
        hold_interval_index = 0
        response_point_intervals = (hold_interval_index,) * len(response.points)
        control_point_intervals = (hold_interval_index,) * len(control.points)

    if protocol is not None:
        if protocol.get("result") is None and (
            response_diagnostics.get("detected_result_count") != 1
            or control_diagnostics.get("detected_result_count") != 1
        ):
            raise _StressRelaxationHoldError("More than one measured result is possible; select the original result explicitly.")
        hold_interval_index = protocol["interval"]
        if hold_interval_index not in response_intervals:
            raise _StressRelaxationHoldError("The declared interval has no common measured strain/stress observations.")

    response_rows = _row_by_time(response.points, response_point_intervals,
                                 response_diagnostics.get("selected_point_rows"), hold_interval_index)
    control_rows = _row_by_time(control.points, control_point_intervals,
                                control_diagnostics.get("selected_point_rows"), hold_interval_index)
    control_unit = (_column(control_diagnostics, hold_interval_index, "y")["unit"]
                    if protocol is not None else control.y_unit)

    response_numeric_x_counts = interval_numeric_x_counts(
        response_diagnostics,
        response_intervals,
        response_point_intervals,
    )
    control_numeric_x_counts = interval_numeric_x_counts(
        control_diagnostics,
        control_intervals,
        control_point_intervals,
    )
    response_candidate_counts = interval_candidate_counts(
        response_diagnostics,
        response_intervals,
        response_numeric_x_counts,
    )
    control_candidate_counts = interval_candidate_counts(
        control_diagnostics,
        control_intervals,
        control_numeric_x_counts,
    )

    control_by_identity: dict[tuple[int, float], float] = {}
    for interval_index, (x_value, y_value) in zip(
        control_point_intervals,
        control.points,
        strict=True,
    ):
        if (
            interval_index != hold_interval_index
            or not math.isfinite(x_value)
            or not math.isfinite(y_value)
        ):
            continue
        identity = (interval_index, x_value)
        if identity in control_by_identity:
            raise _StressRelaxationHoldError(
                "Shear-strain control contains duplicate time values inside "
                f"interval {interval_index}."
            )
        control_by_identity[identity] = y_value
    response_identities = [
        (interval_index, time_value)
        for interval_index, (time_value, response_value) in zip(
            response_point_intervals,
            response.points,
            strict=True,
        )
        if (
            interval_index == hold_interval_index
            and math.isfinite(time_value)
            and math.isfinite(response_value)
        )
    ]
    if len(response_identities) != len(set(response_identities)):
        raise _StressRelaxationHoldError(
            "Stress-relaxation response contains duplicate time values inside "
            f"interval {hold_interval_index}."
        )
    unmatched_response_count, unmatched_control_count = (
        unmatched_interval_identity_counts(response_identities, control_by_identity)
    )
    aligned = [
        (
            time_value,
            response_value,
            control_by_identity[(interval_index, time_value)],
        )
        for interval_index, (time_value, response_value) in zip(
            response_point_intervals,
            response.points,
            strict=True,
        )
        if (
            interval_index == hold_interval_index
            and math.isfinite(time_value)
            and math.isfinite(response_value)
            and (interval_index, time_value) in control_by_identity
        )
    ]
    if len(aligned) < 2:
        raise _StressRelaxationHoldError(
            "A strain-controlled stress-relaxation hold needs at least two "
            "aligned time, response, and shear-strain points."
        )

    aligned_control = [control_value for _time, _response, control_value in aligned]
    target_strain = _median(aligned_control)
    control_scale = max(
        (abs(control_value) for _time, _response, control_value in aligned),
        default=0.0,
    )
    near_zero_control = max(1.0e-12, control_scale * 1.0e-9)
    if protocol is None and abs(target_strain) <= near_zero_control:
        raise _StressRelaxationHoldError(
            "The terminal shear-strain target is zero or too close to zero to "
            "define a strain-controlled hold."
        )

    onset_index = 0
    anchor_row = None
    if protocol is not None:
        if len(control_rows) != len(control_by_identity):
            raise _StressRelaxationHoldError("The selected control does not retain exact original row identities.")
        anchor_row, target_strain = measured_onset(
            protocol, control_unit,
            [(time, value, control_rows[time]) for (_interval, time), value in control_by_identity.items()],
        )
        selected = [i for i, (time, _, _) in enumerate(aligned)
                    if response_rows.get(time) == anchor_row and control_rows.get(time) == anchor_row]
        if not selected:
            raise _StressRelaxationHoldError("The first measured strain-target row has no finite matching stress.")
        onset_index = selected[0]
        if any(response_rows.get(time) is None or response_rows.get(time) != control_rows.get(time)
               for time, _, _ in aligned[onset_index:]):
            raise _StressRelaxationHoldError("Selected strain and stress are not observations of the same original rows.")
    onset_time, baseline, onset_strain = aligned[onset_index]
    response_scale = max(
        (abs(response_value) for _time, response_value, _control in aligned),
        default=0.0,
    )
    near_zero_response = max(1.0e-12, response_scale * 1.0e-9)
    if protocol is not None and baseline == 0:
        raise _StressRelaxationHoldError("The first measured strain-target stress is zero; sigma0 is undefined.")
    if protocol is None and abs(baseline) <= near_zero_response:
        raise _StressRelaxationHoldError(
            "The response at the final common interval boundary is zero or too "
            "close to zero to define sigma0."
        )

    normalized_points = tuple(
        (time_value, response_value / baseline)
        for time_value, response_value, _control_value in aligned[onset_index:]
    )
    if protocol is not None and not all(math.isfinite(value) for _, value in normalized_points):
        raise _StressRelaxationHoldError("The exact measured strain-target stress gives a nonfinite normalized response.")
    if len(normalized_points) < 2:
        raise _StressRelaxationHoldError(
            "The final common interval has fewer than two aligned response points."
        )
    normalized_values = [value for _time, value in normalized_points]
    peak_index = max(
        range(len(normalized_values)),
        key=normalized_values.__getitem__,
    )
    post_peak_sides = [value > 0.5 for value in normalized_values[peak_index:]]
    threshold_crossing_count = sum(
        left != right
        for left, right in zip(
            post_peak_sides,
            post_peak_sides[1:],
            strict=False,
        )
    )
    negative_response_count = sum(value < 0.0 for value in normalized_values)
    diagnostics = build_stress_relaxation_hold_diagnostics(
        response_diagnostics=response_diagnostics,
        control_diagnostics=control_diagnostics,
        response_result=response_result,
        response_intervals=response_intervals,
        response_point_intervals=response_point_intervals,
        response_numeric_x_counts=response_numeric_x_counts,
        control_numeric_x_counts=control_numeric_x_counts,
        response_candidate_counts=response_candidate_counts,
        control_candidate_counts=control_candidate_counts,
        hold_interval_index=hold_interval_index,
        target_strain=target_strain,
        interval_control=aligned_control,
        onset_time=onset_time,
        onset_strain=onset_strain,
        onset_index=onset_index,
        response_x_unit=response.x_unit,
        response_y_unit=response.y_unit,
        control_y_unit=control_unit,
        unmatched_response_count=unmatched_response_count,
        unmatched_control_count=unmatched_control_count,
        response_identity_count=len(response_identities),
        control_identity_count=len(control_by_identity),
        aligned_point_count=len(aligned),
        normalized_values=normalized_values,
        baseline=baseline,
        threshold_crossing_count=threshold_crossing_count,
        negative_response_count=negative_response_count,
    )
    if protocol is not None:
        raw_control = _column(control_diagnostics, hold_interval_index, "y")
        raw_time = _column(response_diagnostics, hold_interval_index, "x")
        raw_response = _column(response_diagnostics, hold_interval_index, "y")
        diagnostics.update(
            normalization_protocol=protocol,
            normalization_baseline_source_row_index=anchor_row,
            source_x_column_index=raw_time["column_index_zero_based"],
            source_x_header=raw_time["header"],
            source_x_unit=raw_time["unit"],
            source_y_column_index=raw_response["column_index_zero_based"],
            source_y_header=raw_response["header"],
            source_y_unit=raw_response["unit"],
            source_control_column_index=raw_control["column_index_zero_based"],
            source_control_header=raw_control["header"],
            source_control_unit=control_unit,
            hold_interval_selection_policy="explicit_common_interval",
            time_coordinate_definition="time = source_time; retain selected observations at and after the measured strain target",
            normalization_definition="divide by the stress measured on the first row reaching the declared strain target",
        )
    diagnostics.pop("selected_point_rows", None)  # Full row evidence belongs to the one measurement value.
    observations = []
    previous_row = None
    for (time, stress, strain), (_, normalized) in zip(aligned[onset_index:], normalized_points, strict=True):
        row = response_rows.get(time)
        observations.append(StressRelaxationObservation(
            row, time, normalized, stress, strain,
            row is not None and previous_row is not None and row == previous_row + 1,
        ))
        previous_row = row
    return CurveSeriesPayload(
        sample=response.sample,
        x_label="Time",
        x_unit=response.x_unit,
        y_label=y_label,
        y_unit=y_unit,
        points=normalized_points,
        diagnostics=diagnostics,
        relaxation_measurement=StressRelaxationMeasurement(
            tuple(observations), onset_time,
            "first_measured_strain_target" if protocol is not None else "legacy_interval_boundary",
            tuple(range(len(observations))), 0,
        ),
    )
