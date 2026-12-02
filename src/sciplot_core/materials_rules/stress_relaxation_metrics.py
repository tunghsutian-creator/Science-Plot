"""Evaluate the same source-bound stress relaxation independently of its plotted time domain."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise
from math import exp, isfinite
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

from sciplot_core.foundation.json_hashing import canonical_json_sha256
from sciplot_core.materials_rules.metric_tables import _metric, _read_labeled_paired_curve_table

if TYPE_CHECKING:
    from sciplot_core.semantic_sources.models import (
        CurveSeriesPayload,
        StressRelaxationMeasurement,
        StressRelaxationObservation,
    )

FIRST_REACH_THRESHOLD = exp(-1.0)


def _interpolated_threshold_time(
    data: pd.DataFrame, threshold: float = 0.5
) -> float | None:
    below = data[data["y"] <= threshold]
    if below.empty:
        return None
    index = int(below.index[0])
    if index == 0:
        return float(data.loc[index, "x"])
    x0, y0 = float(data.loc[index - 1, "x"]), float(data.loc[index - 1, "y"])
    x1, y1 = float(data.loc[index, "x"]), float(data.loc[index, "y"])
    if y1 == y0:
        return x1
    return x0 + (threshold - y0) * (x1 - x0) / (y1 - y0)


def _stress_relaxation_metrics(processed_source: Path) -> list[dict[str, Any]]:
    series = _read_labeled_paired_curve_table(
        processed_source,
        y_tokens=("normalized stress", "normalized modulus", "stress", "modulus"),
    )
    return _legacy_table_metrics(series)


def _legacy_table_metrics(series: Sequence[tuple[str, pd.DataFrame]]) -> list[dict[str, Any]]:
    if not series:
        return [
            _metric(
                "final_normalized_value",
                None,
                "sigma/sigma0",
                "skipped",
                "No normalized curve found.",
            )
        ]
    rows: list[dict[str, Any]] = []
    multiple = len(series) > 1
    for sample, data in series:
        rows.extend(_legacy_curve_metrics(data, f"[{sample}]" if multiple else ""))
    return rows


def _legacy_curve_metrics(data: pd.DataFrame, suffix: str) -> list[dict[str, Any]]:
    rows = []
    finite = (
        data.replace([np.inf, -np.inf], np.nan)
        .dropna()
        .sort_values("x", kind="stable")
        .drop_duplicates(subset="x", keep="last")
        .reset_index(drop=True)
    )
    if finite.empty:
        reason = "No finite normalized values found in this canonical pair."
        rows.append(
            _metric(
                f"final_normalized_value{suffix}",
                None,
                "sigma/sigma0",
                "skipped",
                reason,
            )
        )
        rows.append(_metric(f"t50_s{suffix}", None, "s", "skipped", reason))
        return rows
    final_value = float(finite["y"].iloc[-1])
    peak_index = int(finite["y"].idxmax())
    post_peak = finite.iloc[peak_index:].reset_index(drop=True)
    post_peak_values = post_peak["y"].to_numpy(dtype=float)
    threshold_sides = post_peak_values > 0.5
    threshold_crossing_count = int(
        np.count_nonzero(threshold_sides[:-1] != threshold_sides[1:])
    )
    t50 = (
        _interpolated_threshold_time(post_peak, 0.5)
        if threshold_crossing_count == 1
        else None
    )
    rows.append(
        _metric(f"final_normalized_value{suffix}", final_value, "sigma/sigma0")
    )
    if threshold_crossing_count == 0:
        t50_reason = "Post-maximum curve has no unique crossing of 0.5."
    elif threshold_crossing_count > 1:
        t50_reason = (
            "Post-maximum curve crosses 0.5 more than once; t50 is "
            "not reported for a noisy or non-monotonic trace."
        )
    elif t50 is None:
        t50_reason = "Post-maximum curve never reached 0.5."
    else:
        t50_reason = ""
    rows.append(
        _metric(
            f"t50_s{suffix}",
            t50,
            "s",
            "ok" if t50 is not None else "skipped",
            t50_reason,
        )
    )
    return rows


def _normalization_domain(measurement: StressRelaxationMeasurement) -> tuple[StressRelaxationObservation, ...]:
    return measurement.points[measurement.anchor_index or 0:]


def _measurement_frame(measurement: StressRelaxationMeasurement) -> pd.DataFrame:
    return pd.DataFrame([(point.time_s, point.normalized_stress) for point in _normalization_domain(measurement)],
                        columns=["x", "y"], dtype=float)


def stress_relaxation_legacy_metrics(series: Sequence[CurveSeriesPayload]) -> list[dict[str, Any]] | None:
    """Use full measured time/value pairs; None leaves old detached prepared tables readable."""
    curves = []
    for item in series:
        measured = item.relaxation_measurement
        if measured is None:
            return None
        curves.append((item.sample, _measurement_frame(measured)))
    return _legacy_table_metrics(curves)


def _witness(point: StressRelaxationObservation) -> dict[str, Any]:
    return {"physical_row": point.row_index, "source_time_s": point.time_s,
            "normalized_value": point.normalized_stress, "source_stress": point.source_stress,
            "source_strain": point.source_strain}


def _first_reach(measurement: StressRelaxationMeasurement) -> dict[str, Any]:
    origin = measurement.origin_s
    points = _normalization_domain(measurement)
    base: dict[str, Any] = {"threshold": FIRST_REACH_THRESHOLD, "unit": "s", "elapsed_s": None, "source_time_s": None,
                            "lower_bound_s": None, "upper_bound_s": None, "observations": [], "recross_count": None}

    def result(status: str, reason: str, *rows: StressRelaxationObservation, **evidence: Any) -> dict[str, Any]:
        return {**base, "status": status, "reason": reason, "observations": [_witness(point) for point in rows], **evidence}

    if not points:
        return result("indeterminate", "no_observations_after_origin")
    if any(not (isfinite(p.time_s) and isfinite(p.normalized_stress)) for p in points):
        return result("indeterminate", "nonfinite_observation")
    previous = None
    for point in points:
        if previous is not None and point.time_s < previous.time_s:
            return result("indeterminate", "nonmonotonic_source_clock", previous, point)
        if (previous is not None and point.time_s == previous.time_s
                and point.normalized_stress != previous.normalized_stress):
            return result("indeterminate", "conflicting_observations_at_same_time", previous, point)
        previous = point

    first = next((i for i, point in enumerate(points) if point.time_s >= origin), len(points))
    points = points[first:]
    if not points:
        return result("indeterminate", "no_observations_after_origin")
    threshold = FIRST_REACH_THRESHOLD
    reach = next((i for i, point in enumerate(points) if point.normalized_stress <= threshold), None)
    if reach is None:
        return result("right_censored", "last_observation_above_threshold", points[-1],
                      lower_bound_s=points[-1].time_s - origin)

    point = points[reach]
    time = point.time_s
    recrosses = sum(earlier.normalized_stress <= threshold < later.normalized_stress and later.adjacent_to_previous
                    for earlier, later in pairwise(points[reach:]))
    if point.normalized_stress == threshold:
        return result("exact", "measured_at_threshold", point, elapsed_s=time - origin, source_time_s=time,
                      recross_count=recrosses)
    if reach == 0:
        return result("left_censored", "first_observation_below_threshold", point,
                      upper_bound_s=time - origin, recross_count=recrosses)
    prior = points[reach - 1]
    if not point.adjacent_to_previous:
        return result("indeterminate", "missing_support_between_threshold_observations", prior, point,
                      lower_bound_s=prior.time_s - origin, upper_bound_s=time - origin)
    fraction = ((prior.normalized_stress - threshold)
                / (prior.normalized_stress - point.normalized_stress))
    elapsed = (prior.time_s - origin) + fraction * (time - prior.time_s)
    return result("interpolated", "first_adjacent_downward_bracket", prior, point, elapsed_s=elapsed,
                  source_time_s=origin + elapsed, recross_count=recrosses)


def _source_series_identity(source_sha256: str, item: CurveSeriesPayload, first: int | None, origin: int | None) -> str:
    diagnostics = item.diagnostics or {}
    source_fields = ["source_x_column_index", "source_y_column_index", "source_control_column_index"]
    locations = [diagnostics.get(key) for key in source_fields]
    return "relaxation:" + canonical_json_sha256([source_sha256, locations, first, origin])


def stress_relaxation_analysis(series: Sequence[CurveSeriesPayload], *, source_sha256: str) -> dict[str, Any]:
    """Report measured threshold evidence for already admitted series and their exact raw source."""
    records = []
    for item in series:
        measurement = item.relaxation_measurement
        if measurement is None:
            raise ValueError("Relaxation analysis requires retained original-time normalized measurements.")
        diagnostics = item.diagnostics or {}
        anchor = measurement.points[measurement.anchor_index] if measurement.anchor_index is not None else None
        anchor_witness = _witness(anchor) if anchor is not None else {"physical_row": None, "source_stress": None}
        if measurement.time_reference == "supplied_clock_zero":
            mode = "already_normalized"
        else:
            mode = "legacy_final_common_interval_start"
        normalization = {"mode": mode, **(diagnostics.get("normalization_protocol") or {})}
        for target, key in (("source_stress_unit", "baseline_response_unit"), ("source_strain_unit", "control_signal_unit")):
            if diagnostics.get(key) is not None:
                normalization[target] = diagnostics[key]
        source_row = measurement.points[0].row_index if measurement.points else None
        records.append({
            "series_id": _source_series_identity(source_sha256, item, source_row, anchor_witness["physical_row"]),
            "sample": item.sample, "source_sha256": source_sha256, "normalization": normalization,
            "origin": {"source_time_s": measurement.origin_s, "physical_row": anchor_witness["physical_row"],
                       "source_stress": anchor_witness["source_stress"], "time_reference": measurement.time_reference},
            "display_clock": "source_time_s", "tau_1e": _first_reach(measurement),
            "legacy_metrics": _legacy_curve_metrics(_measurement_frame(measurement), f"[{item.sample}]" if len(series) > 1 else ""),
        })
    return {"kind": "sciplot_stress_relaxation_analysis", "version": 1, "series": records}
