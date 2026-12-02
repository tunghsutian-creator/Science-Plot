"""Compute rheology, tensile, creep, and torque analysis metrics."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import numpy as np
import pandas as pd

# Existing imports retain the legacy metric entry; the analysis itself has one owner.
from sciplot_core.materials_rules.stress_relaxation_metrics import (
    _interpolated_threshold_time as _interpolated_threshold_time,
    _stress_relaxation_metrics as _stress_relaxation_metrics,
    stress_relaxation_analysis as stress_relaxation_analysis,
    stress_relaxation_legacy_metrics as stress_relaxation_legacy_metrics,
)

from sciplot_core.materials_rules.models import (
    ELONGATION_AT_BREAK_METRIC,
    LEGACY_STRAIN_AT_BREAK_METRIC,
    ELONGATION_AT_BREAK_IQR_METRIC,
)

from sciplot_core.materials_rules.metric_tables import (
    _metric,
    _read_labeled_paired_curve_table,
    _read_paired_curve_table,
    tensile_curve_metric_values,
)


def _creep_metrics(processed_source: Path) -> list[dict[str, Any]]:
    frames = _read_labeled_paired_curve_table(processed_source)
    if not frames:
        return [_metric("final_strain", None, "%", "skipped", "No creep curve found.")]
    return [
        _metric("final_strain" + (f"[{sample}]" if len(frames) > 1 else ""), float(frame["y"].iloc[-1]), "%")
        for sample, frame in frames
    ] + [_metric("recovery_ratio", None, "fraction", "skipped", "Recovery calculation requires explicit interval boundaries.")]


def _tensile_summary_metrics(summary_source: Path) -> list[dict[str, Any]]:
    summary = pd.read_csv(summary_source)
    if (
        ELONGATION_AT_BREAK_METRIC not in summary.columns
        and LEGACY_STRAIN_AT_BREAK_METRIC in summary.columns
    ):
        summary[ELONGATION_AT_BREAK_METRIC] = summary[LEGACY_STRAIN_AT_BREAK_METRIC]
    if "sample" not in summary.columns:
        return []
    samples = [
        str(value) for value in summary["sample"].dropna().drop_duplicates().tolist()
    ]
    rows: list[dict[str, Any]] = []
    metric_contract = (
        ("strength_MPa", "MPa", "strength_iqr_MPa"),
        (ELONGATION_AT_BREAK_METRIC, "%", ELONGATION_AT_BREAK_IQR_METRIC),
        ("modulus_MPa", "MPa", "modulus_iqr_MPa"),
        ("toughness_MJ_m3", "MJ/m3", "toughness_iqr_MJ_m3"),
    )
    for sample in samples:
        group = summary[summary["sample"].astype(str) == sample]
        suffix = "" if len(samples) == 1 else f"[{sample}]"
        rows.append(_metric(f"replicate_count{suffix}", int(len(group)), "count"))
        for metric_name, unit, iqr_name in metric_contract:
            values = (
                pd.to_numeric(
                    group.get(metric_name, pd.Series(dtype=float)), errors="coerce"
                )
                .replace([np.inf, -np.inf], np.nan)
                .dropna()
                .to_numpy(dtype=float)
            )
            if values.size == 0:
                reason_field = {
                    ELONGATION_AT_BREAK_METRIC: "elongation_at_break_reason",
                    "modulus_MPa": "modulus_reason",
                    "toughness_MJ_m3": "toughness_reason",
                }.get(metric_name, "")
                reasons = group.get(reason_field, pd.Series(dtype=str)).dropna()
                reason = "; ".join(
                    dict.fromkeys(str(value) for value in reasons if str(value))
                )
                reason = reason or "No finite replicate metric."
                rows.append(
                    _metric(
                        f"{metric_name}{suffix}",
                        None,
                        unit,
                        "skipped",
                        reason,
                    )
                )
                rows.append(
                    _metric(
                        f"{iqr_name}{suffix}",
                        None,
                        unit,
                        "skipped",
                        reason,
                    )
                )
                continue
            reason = f"Median of {values.size} retained raw specimen value(s)."
            rows.append(
                _metric(
                    f"{metric_name}{suffix}",
                    float(np.median(values)),
                    unit,
                    reason=reason,
                )
            )
            if values.size >= 2:
                iqr = float(np.quantile(values, 0.75) - np.quantile(values, 0.25))
                rows.append(_metric(f"{iqr_name}{suffix}", iqr, unit))
            else:
                rows.append(
                    _metric(
                        f"{iqr_name}{suffix}",
                        None,
                        unit,
                        "skipped",
                        "At least two specimens are required for an IQR.",
                    )
                )
    return rows


def _mechanical_strength_summary_metrics(
    summary_source: Path,
    *,
    metric_name: str,
    iqr_name: str,
) -> list[dict[str, Any]]:
    """Report the same specimen-level median/IQR used by mechanical figures."""

    summary = pd.read_csv(summary_source)
    if not {"sample", metric_name} <= set(summary.columns):
        return []
    samples = [
        str(value) for value in summary["sample"].dropna().drop_duplicates().tolist()
    ]
    rows: list[dict[str, Any]] = []
    for sample in samples:
        values = (
            pd.to_numeric(
                summary.loc[summary["sample"].astype(str) == sample, metric_name],
                errors="coerce",
            )
            .dropna()
            .to_numpy(dtype=float)
        )
        suffix = "" if len(samples) == 1 else f"[{sample}]"
        rows.append(_metric(f"replicate_count{suffix}", int(values.size), "count"))
        if values.size == 0:
            reason = "No finite retained specimen strength."
            rows.append(
                _metric(f"{metric_name}{suffix}", None, "MPa", "skipped", reason)
            )
            rows.append(_metric(f"{iqr_name}{suffix}", None, "MPa", "skipped", reason))
            continue
        rows.append(
            _metric(
                f"{metric_name}{suffix}",
                float(np.median(values)),
                "MPa",
                reason=f"Median of {values.size} retained raw specimen value(s).",
            )
        )
        if values.size >= 2:
            rows.append(
                _metric(
                    f"{iqr_name}{suffix}",
                    float(np.quantile(values, 0.75) - np.quantile(values, 0.25)),
                    "MPa",
                )
            )
        else:
            rows.append(
                _metric(
                    f"{iqr_name}{suffix}",
                    None,
                    "MPa",
                    "skipped",
                    "At least two specimens are required for an IQR.",
                )
            )
    return rows


def _tensile_metrics(processed_source: Path) -> list[dict[str, Any]]:
    summary_source = processed_source.with_name(f"{processed_source.stem}_summary.csv")
    if summary_source.exists():
        summary_rows = _tensile_summary_metrics(summary_source)
        if summary_rows:
            return summary_rows
    frames = _read_paired_curve_table(processed_source)
    rows: list[dict[str, Any]] = []
    if not frames:
        return [
            _metric("strength_MPa", None, "MPa", "skipped", "No tensile curve found.")
        ]
    data = frames[0].replace([np.inf, -np.inf], np.nan).dropna()
    values = tensile_curve_metric_values(
        list(zip(data["x"].astype(float), data["y"].astype(float), strict=True)),
        x_unit="%",
    )
    modulus = float(values["modulus_MPa"])
    elongation = float(values[ELONGATION_AT_BREAK_METRIC])
    toughness = float(values["toughness_MJ_m3"])
    modulus_status = "ok" if np.isfinite(modulus) else "skipped"
    modulus_reason = "" if modulus_status == "ok" else str(values["modulus_reason"])
    rows.extend(
        [
            _metric("strength_MPa", float(values["strength_MPa"]), "MPa"),
            _metric(
                ELONGATION_AT_BREAK_METRIC,
                elongation if np.isfinite(elongation) else None,
                "%",
                "ok" if np.isfinite(elongation) else "skipped",
                str(values["elongation_at_break_reason"]),
            ),
            _metric(
                "modulus_MPa",
                modulus if modulus_status == "ok" else None,
                "MPa",
                modulus_status,
                modulus_reason,
            ),
            _metric(
                "toughness_MJ_m3",
                toughness if np.isfinite(toughness) else None,
                "MJ/m3",
                "ok" if np.isfinite(toughness) else "skipped",
                "" if np.isfinite(toughness) else str(values["toughness_reason"]),
            ),
        ]
    )
    return rows


def _torque_metrics(processed_source: Path) -> list[dict[str, Any]]:
    raw = pd.read_csv(processed_source, header=None)
    rows: list[dict[str, Any]] = []
    if raw.shape[0] < 4:
        return [
            _metric(
                "selected_event_mean_torque_Nm_by_sample",
                None,
                "N·m",
                "skipped",
                "No selected torque event found.",
            )
        ]
    for col in range(0, raw.shape[1] - 1, 2):
        sample = str(raw.iat[2, col]).strip() or f"series_{col // 2 + 1}"
        values = pd.to_numeric(raw.iloc[3:, col + 1], errors="coerce").dropna()
        metric_name = f"selected_event_mean_torque_Nm[{sample}]"
        if values.empty:
            rows.append(
                _metric(
                    metric_name,
                    None,
                    "N·m",
                    "skipped",
                    "No finite torque values found.",
                )
            )
        else:
            rows.append(_metric(metric_name, float(values.mean()), "N·m"))
    return rows or [
        _metric(
            "selected_event_mean_torque_Nm_by_sample",
            None,
            "N·m",
            "skipped",
            "No selected torque event found.",
        )
    ]
