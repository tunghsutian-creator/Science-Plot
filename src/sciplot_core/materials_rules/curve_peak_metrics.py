"""Compute spectral peaks, local peaks, terminal values, and peak magnitudes."""

from __future__ import annotations

from collections.abc import Iterable
from math import isfinite
from pathlib import Path
from typing import Any
import numpy as np
import pandas as pd
from sciplot_core.materials_rules.tokens import (
    normalize_token,
)
from sciplot_core.materials_rules.metric_tables import (
    _metric,
    _read_labeled_paired_curve_series,
    _read_labeled_paired_curve_table,
)


def _ftir_peak_position_metrics(
    source_path: Path | pd.DataFrame,
    *,
    metric_name: str = "observed_response_extremum_wavenumber_cm-1",
) -> list[dict[str, Any]]:
    """Report only a mode-explicit observed FTIR response extremum."""

    series = _read_labeled_paired_curve_series(source_path)
    rows: list[dict[str, Any]] = []
    for sample, y_header, data in series:
        finite = data.replace([np.inf, -np.inf], np.nan).dropna()
        suffix = "" if len(series) == 1 else f"[{sample}]"
        if finite.empty:
            rows.append(
                _metric(
                    f"{metric_name}{suffix}",
                    None,
                    "cm^-1",
                    "skipped",
                    "No finite observed spectral response is available.",
                )
            )
            continue
        mode = normalize_token(y_header)
        if "transmittance" in mode or mode in {"t", "percentt"}:
            index = finite["y"].idxmin()
            reason = (
                "Observed wavenumber of the minimum finite transmittance response; "
                "this descriptive extremum makes no spectral-band or chemical "
                "assignment."
            )
        elif "absorbance" in mode:
            index = finite["y"].idxmax()
            reason = (
                "Observed wavenumber of the maximum finite absorbance response; "
                "this descriptive extremum makes no spectral-band or chemical "
                "assignment."
            )
        else:
            rows.append(
                _metric(
                    f"{metric_name}{suffix}",
                    None,
                    "cm^-1",
                    "skipped",
                    "Observed response extremum skipped because the response mode "
                    f"`{y_header}` is not explicitly Transmittance or Absorbance; "
                    "no spectral-band or chemical assignment is made.",
                )
            )
            continue
        rows.append(
            _metric(
                f"{metric_name}{suffix}",
                float(finite.loc[index, "x"]),
                "cm^-1",
                reason=reason,
            )
        )
    return rows or [
        _metric(
            metric_name,
            None,
            "cm^-1",
            "skipped",
            "No canonical paired observed spectral response is available.",
        )
    ]


def _interior_local_peak_position_metrics(
    source_path: Path | pd.DataFrame,
    *,
    metric_name: str,
    x_unit: str,
    x_tokens: tuple[str, ...] = (),
    y_tokens: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    series = _read_labeled_paired_curve_table(
        source_path,
        x_tokens=x_tokens,
        y_tokens=y_tokens,
    )
    rows: list[dict[str, Any]] = []
    for sample, data in series:
        finite = (
            data.replace([np.inf, -np.inf], np.nan)
            .dropna()
            .sort_values("x", kind="stable")
            .drop_duplicates(subset="x", keep="last")
            .reset_index(drop=True)
        )
        suffix = "" if len(series) == 1 else f"[{sample}]"
        if len(finite) < 3:
            rows.append(
                _metric(
                    f"{metric_name}{suffix}",
                    None,
                    x_unit,
                    "skipped",
                    "No interior peak: at least three finite paired points are required.",
                )
            )
            continue
        y_values = finite["y"].to_numpy(dtype=float)
        local = (
            np.flatnonzero(
                (y_values[1:-1] >= y_values[:-2])
                & (y_values[1:-1] >= y_values[2:])
                & ((y_values[1:-1] > y_values[:-2]) | (y_values[1:-1] > y_values[2:]))
            )
            + 1
        )
        if local.size == 0:
            rows.append(
                _metric(
                    f"{metric_name}{suffix}",
                    None,
                    x_unit,
                    "skipped",
                    "No interior peak; the boundary maximum is not reported as a scattering peak.",
                )
            )
            continue
        peak_index = int(local[np.argmax(y_values[local])])
        rows.append(
            _metric(
                f"{metric_name}{suffix}",
                float(finite.iloc[peak_index]["x"]),
                x_unit,
                reason="Highest discrete interior local-intensity maximum; boundary maxima are excluded.",
            )
        )
    return rows or [
        _metric(
            metric_name,
            None,
            x_unit,
            "skipped",
            "No canonical paired scattering trace found.",
        )
    ]


def _terminal_y_metrics(
    source_path: Path,
    *,
    metric_name: str,
    y_unit: str,
    x_boundary: str,
    x_tokens: tuple[str, ...] = (),
    y_tokens: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    series = _read_labeled_paired_curve_table(
        source_path,
        x_tokens=x_tokens,
        y_tokens=y_tokens,
    )
    return terminal_y_metrics_from_series(
        [(name, data["x"].to_numpy(), data["y"].to_numpy()) for name, data in series],
        metric_name=metric_name, y_unit=y_unit, x_boundary=x_boundary,
    )


def terminal_observation_index(
    x: Iterable[float | None], y: Iterable[float | None], *, x_boundary: str = "lowest",
) -> int | None:
    """Return the original index of the finite paired observation at one boundary."""
    if x_boundary not in {"lowest", "highest"}:
        raise ValueError(f"Unsupported frequency boundary mode: {x_boundary}")
    selected, bound = None, None
    for index, (frequency, value) in enumerate(zip(x, y, strict=True)):
        if frequency is None or value is None or not (isfinite(frequency) and isfinite(value)):
            continue
        # Match the stable legacy sort: first lowest, last highest among ties.
        if bound is None or (frequency < bound if x_boundary == "lowest" else frequency >= bound):
            selected, bound = index, frequency
    return selected


def terminal_y_metrics_from_series(
    series: list[tuple[str, Any, Any]], *, metric_name: str, y_unit: str, x_boundary: str,
) -> list[dict[str, Any]]:
    """Measure the same boundary from canonical paired arrays or legacy tables."""
    rows: list[dict[str, Any]] = []
    for sample, x, y in series:
        index = terminal_observation_index(x, y, x_boundary=x_boundary)
        suffix = "" if len(series) == 1 else f"[{sample}]"
        if index is None:
            rows.append(_metric(f"{metric_name}{suffix}", None, y_unit, "skipped", "No finite curve found."))
        else:
            rows.append(_metric(f"{metric_name}{suffix}", float(y[index]), y_unit,
                                reason=f"Storage modulus at the {x_boundary} finite frequency."))
    return rows or [
        _metric(metric_name, None, y_unit, "skipped", "No finite curve found.")
    ]


def _peak_y_metrics(
    source_path: Path,
    *,
    metric_name: str,
    y_unit: str,
    magnitude: bool = False,
    x_tokens: tuple[str, ...] = (),
    y_tokens: tuple[str, ...] = (),
    reason: str = "",
) -> list[dict[str, Any]]:
    series = _read_labeled_paired_curve_table(
        source_path,
        x_tokens=x_tokens,
        y_tokens=y_tokens,
    )
    return _peak_y_metrics_from_series(
        series, metric_name=metric_name, y_unit=y_unit, magnitude=magnitude, reason=reason
    )


def _peak_y_metrics_from_series(
    series: list[tuple[str, pd.DataFrame]],
    *,
    metric_name: str,
    y_unit: str,
    magnitude: bool = False,
    reason: str = "",
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for sample, data in series:
        finite = data.replace([np.inf, -np.inf], np.nan).dropna()
        suffix = "" if len(series) == 1 else f"[{sample}]"
        if finite.empty:
            rows.append(
                _metric(
                    f"{metric_name}{suffix}",
                    None,
                    y_unit,
                    "skipped",
                    "No finite curve found.",
                )
            )
            continue
        value = float(finite["y"].abs().max() if magnitude else finite["y"].max())
        rows.append(
            _metric(
                f"{metric_name}{suffix}",
                value,
                y_unit,
                reason=reason,
            )
        )
    return rows or [
        _metric(metric_name, None, y_unit, "skipped", "No finite curve found.")
    ]
