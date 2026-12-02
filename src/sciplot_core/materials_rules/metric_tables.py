"""Read normalized curve tables and compute reusable curve-level metric values."""

from __future__ import annotations

import csv
from math import isfinite
from pathlib import Path
from typing import Any
import numpy as np
import pandas as pd

from sciplot_core.materials_rules.tokens import (
    normalize_token,
    _metric_header_matches,
)

from sciplot_core.materials_rules.unit_formatting import (
    format_unit_label,
)

from sciplot_core.materials_rules.models import (
    ELONGATION_AT_BREAK_METRIC,
    LEGACY_STRAIN_AT_BREAK_METRIC,
)
from sciplot_core.source_tables import read_raw_table as read_raw_table


def _write_metrics_csv(rows: list[dict[str, Any]], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ("metric", "value", "unit", "status", "reason")
    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in fieldnames})


def _metric(
    metric: str,
    value: float | str | None,
    unit: str = "",
    status: str = "ok",
    reason: str = "",
) -> dict[str, Any]:
    return {
        "metric": metric,
        "value": "" if value is None else value,
        "unit": format_unit_label(unit),
        "status": status,
        "reason": reason,
    }


def _read_labeled_paired_curve_series(
    source: Path | pd.DataFrame,
    *,
    x_tokens: tuple[str, ...] = (),
    y_tokens: tuple[str, ...] = (),
) -> list[tuple[str, str, pd.DataFrame]]:
    return _labeled_paired_curve_series(
        read_raw_table(source) if isinstance(source, Path) else source, x_tokens=x_tokens, y_tokens=y_tokens
    )


def _labeled_paired_curve_series(
    raw: pd.DataFrame,
    *,
    x_tokens: tuple[str, ...] = (),
    y_tokens: tuple[str, ...] = (),
) -> list[tuple[str, str, pd.DataFrame]]:
    if raw.shape[0] < 4:
        return []
    if x_tokens:
        x_columns = [
            column
            for column in range(raw.shape[1])
            if _metric_header_matches(raw.iat[0, column], x_tokens)
        ]
        y_columns = [
            column
            for column in range(raw.shape[1])
            if _metric_header_matches(raw.iat[0, column], y_tokens)
        ]
        pairs = [
            (
                max(candidate for candidate in x_columns if candidate < y_column),
                y_column,
            )
            for y_column in y_columns
            if any(candidate < y_column for candidate in x_columns)
        ]
    else:
        pairs = [(column, column + 1) for column in range(0, raw.shape[1] - 1, 2)]
    series: list[tuple[str, str, pd.DataFrame]] = []
    for x_column, y_column in pairs:
        y_header = str(raw.iat[0, y_column]).strip()
        if y_tokens and not _metric_header_matches(y_header, y_tokens):
            continue
        data = (
            raw.iloc[3:, [x_column, y_column]]
            .apply(pd.to_numeric, errors="coerce")
            .dropna()
        )
        if not data.empty:
            data.columns = ["x", "y"]
            first_pair = tuple(
                str(raw.iat[1, index]).strip() for index in (x_column, y_column)
            )
            second_pair = tuple(
                str(raw.iat[2, index]).strip() for index in (x_column, y_column)
            )
            first_is_sample = bool(first_pair[0]) and normalize_token(
                first_pair[0]
            ) == normalize_token(first_pair[1])
            second_is_sample = bool(second_pair[0]) and normalize_token(
                second_pair[0]
            ) == normalize_token(second_pair[1])
            if first_is_sample and not second_is_sample:
                sample = first_pair[0]
            else:
                # The canonical four-row CSV contract stores unit then sample.
                # This also gives a deterministic fallback for legacy tables
                # whose two metadata rows cannot be distinguished safely.
                sample = second_pair[0]
            if not sample or sample.casefold() == "nan":
                sample = f"series_{len(series) + 1}"
            series.append((sample, y_header, data.reset_index(drop=True)))
    return series


def _labeled_paired_curve_table(
    raw: pd.DataFrame,
    *,
    x_tokens: tuple[str, ...] = (),
    y_tokens: tuple[str, ...] = (),
) -> list[tuple[str, pd.DataFrame]]:
    return [(sample, frame) for sample, _header, frame in
            _labeled_paired_curve_series(raw, x_tokens=x_tokens, y_tokens=y_tokens)]


def _read_labeled_paired_curve_table(
    source: Path | pd.DataFrame,
    *,
    x_tokens: tuple[str, ...] = (),
    y_tokens: tuple[str, ...] = (),
) -> list[tuple[str, pd.DataFrame]]:
    return [
        (sample, frame)
        for sample, _y_header, frame in _read_labeled_paired_curve_series(
            source,
            x_tokens=x_tokens,
            y_tokens=y_tokens,
        )
    ]


def _read_paired_curve_table(path: Path) -> list[pd.DataFrame]:
    return [frame for _sample, frame in _read_labeled_paired_curve_table(path)]


def _tensile_loading_integral(
    points: list[tuple[float, float]] | tuple[tuple[float, float], ...],
    break_strain: float,
    strain_fraction_factor: float,
) -> float:
    """Integrate the acquired loading path, not a strain-sorted envelope."""
    missing = float("nan")
    if not isfinite(break_strain) or break_strain <= 0:
        return missing
    first = next((index for index, (x, _) in enumerate(points) if isfinite(x) and x >= 0), None)
    if first is None:
        return missing
    x, y = points[first]
    if not isfinite(y):
        return missing
    if x == 0:
        loading = [(x, y)]
        first += 1
    else:
        if first == 0:
            return missing
        x0, y0 = points[first - 1]
        if not isfinite(x0) or not isfinite(y0) or x0 >= 0:
            return missing
        loading = [(0.0, y0 - x0 * (y - y0) / (x - x0))]
    for x, y in points[first:]:
        x0, y0 = loading[-1]
        if not isfinite(x) or not isfinite(y) or x < x0:
            return missing
        if x >= break_strain:
            y_break = y if x == break_strain else y0 + (break_strain - x0) * (y - y0) / (x - x0)
            loading.append((break_strain, y_break))
            strain, stress = np.asarray(loading, dtype=float).T
            return float(np.trapezoid(stress, strain * strain_fraction_factor))
        loading.append((x, y))
    return missing


def tensile_curve_metric_values(
    points: list[tuple[float, float]] | tuple[tuple[float, float], ...],
    *,
    x_unit: str = "%",
    reported: dict[str, float] | None = None,
) -> dict[str, float | str]:
    """Return publication-safe tensile metrics from one engineering curve.

    Finite instrument reports take precedence. A curve endpoint alone does not
    establish fracture, and a modulus fit needs the declared 0.05--0.25 percent
    strain interval. Missing evidence remains a non-finite metric with a reason.
    Descriptive endpoint and available-curve integral values remain separate.
    """

    data = pd.DataFrame(points, columns=["strain", "stress"])
    data = data.replace([np.inf, -np.inf], np.nan).dropna()
    if data.empty:
        raise ValueError(
            "A tensile metric calculation needs at least one finite stress-strain point."
        )
    terminal_strain = float(data["strain"].iloc[-1])
    curve_strength = float(data["stress"].max())
    data = data.sort_values("strain", kind="stable").drop_duplicates(
        subset="strain", keep="last"
    )
    reported = reported or {}

    def finite_report(metric: str) -> float | None:
        value = reported.get(metric)
        return float(value) if value is not None and np.isfinite(float(value)) else None

    reported_strength = finite_report("strength_MPa")
    strength = (
        float(reported_strength)
        if reported_strength is not None
        else curve_strength
    )
    strength_source = (
        "instrument_report" if reported_strength is not None else "curve_maximum"
    )

    reported_break = finite_report(ELONGATION_AT_BREAK_METRIC)
    if reported_break is None:
        reported_break = finite_report(LEGACY_STRAIN_AT_BREAK_METRIC)
    elongation_at_break = (
        float(reported_break) if reported_break is not None else float("nan")
    )
    break_source = "instrument_report" if reported_break is not None else "unavailable"
    break_reason = (
        ""
        if reported_break is not None
        else "No finite instrument-reported elongation at break or verified fracture "
        "event is available; the recorded curve endpoint does not prove fracture."
    )

    unit_token = str(x_unit or "%").strip().casefold()
    strain_is_percent = "%" in unit_token or "percent" in unit_token
    strain_fraction_factor = 0.01 if strain_is_percent else 1.0
    fit_low, fit_high = (0.05, 0.25) if strain_is_percent else (0.0005, 0.0025)
    fit = data[(data["strain"] >= fit_low) & (data["strain"] <= fit_high)]
    derived_modulus = float("nan")
    covers_fit_interval = (
        float(data["strain"].iloc[0]) <= fit_low
        and float(data["strain"].iloc[-1]) >= fit_high
    )
    if covers_fit_interval and len(fit) >= 2 and fit["strain"].nunique() >= 2:
        try:
            slope = float(
                np.polyfit(
                    fit["strain"].to_numpy(dtype=float),
                    fit["stress"].to_numpy(dtype=float),
                    deg=1,
                )[0]
            )
            derived_modulus = slope / strain_fraction_factor
        except (ValueError, np.linalg.LinAlgError):
            derived_modulus = float("nan")
    reported_modulus = finite_report("modulus_MPa")
    modulus = (
        float(reported_modulus) if reported_modulus is not None else derived_modulus
    )
    modulus_source = (
        "instrument_report"
        if reported_modulus is not None
        else "curve_fit_0.05_to_0.25_percent"
        if np.isfinite(derived_modulus)
        else "unavailable"
    )
    modulus_reason = (
        ""
        if np.isfinite(modulus)
        else "No finite instrument-reported modulus; the curve must cover "
        "0.05--0.25 percent strain with at least two distinct finite fit points."
    )

    break_coordinate = (
        elongation_at_break if strain_is_percent else elongation_at_break / 100.0
    )
    toughness = _tensile_loading_integral(points, break_coordinate, strain_fraction_factor)

    toughness_source = (
        "curve_integral_to_reported_break" if np.isfinite(toughness) else "unavailable"
    )
    toughness_reason = (
        ""
        if np.isfinite(toughness)
        else "Toughness requires a verified break and a continuous nondecreasing "
        "loading path from measured or bracketed zero strain through that break; "
        "an excerpt or unloading integral is not toughness."
    )
    available_integral = (
        float(
            np.trapezoid(
                data["stress"].to_numpy(dtype=float),
                data["strain"].to_numpy(dtype=float) * strain_fraction_factor,
            )
        )
        if len(data) >= 2
        else float("nan")
    )

    return {
        "strength_MPa": strength,
        "strength_source": strength_source,
        ELONGATION_AT_BREAK_METRIC: elongation_at_break,
        "elongation_at_break_source": break_source,
        "elongation_at_break_reason": break_reason,
        "modulus_MPa": modulus,
        "modulus_source": modulus_source,
        "modulus_reason": modulus_reason,
        "toughness_MJ_m3": toughness,
        "toughness_source": toughness_source,
        "toughness_reason": toughness_reason,
        "curve_terminal_strain_percent": terminal_strain
        if strain_is_percent
        else terminal_strain * 100.0,
        "available_curve_integral_MJ_m3": available_integral,
    }
