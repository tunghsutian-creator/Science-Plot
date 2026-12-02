"""Dispatch rule-specific analysis metric computation and materialize metric artifacts."""

from __future__ import annotations

from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pandas as pd

import sciplot_core.materials_rules.metric_tables as metric_tables
from sciplot_core.materials_rules.metric_tables import (
    _write_metrics_csv,
    _metric,
)

from sciplot_core.materials_rules.mechanical_metrics import (
    _mechanical_strength_summary_metrics,
    _stress_relaxation_metrics,
    stress_relaxation_legacy_metrics,
    _creep_metrics,
    _tensile_metrics,
    _torque_metrics,
)

from sciplot_core.materials_rules.curve_extrema_metrics import (
    _tga_metrics,
    _paired_extreme_position_metrics,
    _paired_extreme_position_metrics_from_series,
    _paired_steepest_drop_position_metrics,
    _paired_steepest_drop_position_metrics_from_series,
)
from sciplot_core.materials_rules.curve_peak_metrics import (
    _ftir_peak_position_metrics,
    _interior_local_peak_position_metrics,
    _terminal_y_metrics,
    terminal_y_metrics_from_series,
    _peak_y_metrics,
    _peak_y_metrics_from_series,
)

from sciplot_core.materials_rules.thermal_metrics import (
    _dsc_metrics,
    _swelling_metrics,
)

from sciplot_core.materials_rules.impact_metrics import (
    _impact_metrics,
)


if TYPE_CHECKING:
    from sciplot_core.semantic_sources.scientific_transform import ResolvedScientificTransform


def _analysis_metric_name(semantic: dict[str, Any], fallback: str) -> str:
    analysis_plan = semantic.get("analysis_plan") or []
    if analysis_plan and isinstance(analysis_plan[0], dict):
        metric = str(analysis_plan[0].get("metric") or "").strip()
        if metric:
            return metric
    return fallback


def frequency_terminal_analysis(
    series: list[tuple[str, list[float | None], list[float | None]]],
    *, semantic: dict[str, Any], output: Path,
) -> list[dict[str, Any]]:
    """Write frequency analysis from the ordered canonical storage-modulus pairs."""
    import pandas as pd

    rows = terminal_y_metrics_from_series(
        [(name, pd.DataFrame({"x": x, "y": y}, dtype=float)) for name, x, y in series],
        metric_name=_analysis_metric_name(semantic, "terminal_modulus"),
        y_unit=semantic["axis_plan"]["y"]["canonical_unit"], x_boundary="lowest")
    _write_metrics_csv(rows, output)
    return rows


def compute_analysis_metrics(
    *,
    source_path: Path,
    processed_source: Path | None,
    semantic: dict[str, Any],
    output_dir: Path,
    summary_statistic: str | None = None,
    resolved_transform: ResolvedScientificTransform | None = None,
) -> list[dict[str, Any]]:
    rule_id = str(semantic.get("rule_id") or "")
    processed = (
        processed_source if processed_source and processed_source.exists() else None
    )
    canonical_source = processed or source_path
    if rule_id in _SINGLE_CURVE_METRIC_RULES:
        rows = (
            compute_resolved_curve_metrics(resolved_transform, semantic=semantic)
            if resolved_transform is not None and processed is not None
            else _single_curve_metrics(canonical_source, semantic)
        )
    elif rule_id == "rheology_stress_relaxation" and (resolved_transform is not None or processed is not None):
        known = stress_relaxation_legacy_metrics(resolved_transform.series) if resolved_transform is not None else None
        rows = known if known is not None else _stress_relaxation_metrics(processed) if processed is not None else []
    elif rule_id == "rheology_creep" and processed is not None:
        rows = _creep_metrics(processed)
    elif rule_id == "tensile_curve" and processed is not None:
        rows = _tensile_metrics(processed)
    elif rule_id == "torque_curve" and processed is not None:
        rows = _torque_metrics(processed)
    elif rule_id == "rheology_frequency_sweep":
        rows = _terminal_y_metrics(
            canonical_source,
            metric_name=_analysis_metric_name(semantic, "terminal_modulus"),
            y_unit=semantic["axis_plan"]["y"]["canonical_unit"],
            x_boundary="lowest",
            x_tokens=("angular frequency", "frequency"),
            y_tokens=("storage modulus",),
        )
    elif rule_id == "dma_frequency_sweep":
        rows = _terminal_y_metrics(
            canonical_source,
            metric_name=_analysis_metric_name(
                semantic,
                "terminal_storage_modulus_frequency",
            ),
            y_unit=semantic["axis_plan"]["y"]["canonical_unit"],
            x_boundary="highest",
            x_tokens=("angular frequency", "frequency"),
            y_tokens=("storage modulus",),
        )
    elif rule_id == "rheology_temperature_sweep":
        raw = metric_tables.read_raw_table(canonical_source)
        loss_factor = metric_tables._labeled_paired_curve_table(
            raw, x_tokens=("temperature",), y_tokens=("loss factor", "tan delta")
        )
        rows = _peak_y_metrics_from_series(
            loss_factor,
            metric_name="maximum_tan_delta",
            y_unit="1",
            reason=(
                "Maximum finite loss factor in the canonical trace; "
                "this value is not interpreted as Tg."
            ),
        )
        x_unit = semantic["axis_plan"]["x"]["canonical_unit"]
        rows.extend(
            _paired_extreme_position_metrics_from_series(
                loss_factor,
                metric_name="temperature_at_maximum_tan_delta_C",
                x_unit=x_unit,
                extreme="maximum",
                reason=(
                    "Temperature of the maximum finite loss factor; endpoint "
                    "maxima are retained and this is not interpreted as Tg."
                ),
            )
        )
        storage_modulus = metric_tables._labeled_paired_curve_table(
            raw, x_tokens=("temperature",), y_tokens=("storage modulus",)
        )
        rows.extend(
            _paired_steepest_drop_position_metrics_from_series(
                storage_modulus,
                metric_name="softening_temperature_candidate",
                x_unit=x_unit,
            )
        )
    elif rule_id == "compression_curve":
        summary_source = canonical_source.with_name(
            f"{canonical_source.stem}_summary.csv"
        )
        rows = (
            _mechanical_strength_summary_metrics(
                summary_source,
                metric_name="compressive_strength_MPa",
                iqr_name="compressive_strength_iqr_MPa",
            )
            if summary_source.is_file()
            else []
        )
        if not rows:
            rows = _peak_y_metrics(
                canonical_source,
                metric_name="compressive_strength_MPa",
                y_unit=semantic["axis_plan"]["y"]["canonical_unit"],
                magnitude=True,
                y_tokens=("stress",),
            )
    elif rule_id == "flexural_curve":
        summary_source = canonical_source.with_name(
            f"{canonical_source.stem}_summary.csv"
        )
        rows = (
            _mechanical_strength_summary_metrics(
                summary_source,
                metric_name="flexural_strength_MPa",
                iqr_name="flexural_strength_iqr_MPa",
            )
            if summary_source.is_file()
            else []
        )
        if not rows:
            rows = _peak_y_metrics(
                canonical_source,
                metric_name="flexural_strength_MPa",
                y_unit=semantic["axis_plan"]["y"]["canonical_unit"],
                y_tokens=("stress",),
            )
    elif rule_id == "rheology_time_sweep":
        rows = _paired_extreme_position_metrics(
            canonical_source,
            metric_name=_analysis_metric_name(semantic, "peak_response_position"),
            x_unit=semantic["axis_plan"]["x"]["canonical_unit"],
            extreme="maximum",
            x_tokens=("time", "elapsed time"),
            y_tokens=("complex modulus", "complex shear modulus"),
        )
    elif rule_id in {"rheology_strain_sweep", "rheology_stress_sweep"}:
        rows = _paired_extreme_position_metrics(
            canonical_source,
            metric_name=_analysis_metric_name(semantic, "peak_response_position"),
            x_unit=semantic["axis_plan"]["x"]["canonical_unit"],
            extreme="maximum",
            x_tokens=(
                ("strain", "shear strain")
                if rule_id == "rheology_strain_sweep"
                else ("stress", "shear stress")
            ),
            y_tokens=("storage modulus",),
        )
    elif rule_id == "dma_temperature_sweep":
        rows = _paired_steepest_drop_position_metrics(
            canonical_source,
            metric_name=_analysis_metric_name(
                semantic, "storage_modulus_drop_temperature_C"
            ),
            x_unit=semantic["axis_plan"]["x"]["canonical_unit"],
            x_tokens=("temperature",),
            y_tokens=("storage modulus",),
        )
    elif rule_id == "impact_metric" and processed is not None:
        rows = [] if summary_statistic == "raw_only" else _impact_metrics(processed)
    else:
        rows = [
            _metric(
                item["metric"],
                None,
                item.get("unit", ""),
                "skipped",
                "Metric is registered but no deterministic calculator is available yet.",
            )
            for item in semantic.get("analysis_plan", [])
        ]
    _write_metrics_csv(rows, output_dir / "tables" / "analysis_metrics.csv")
    return rows


_SINGLE_CURVE_METRIC_RULES = frozenset({
    "tga_curve", "dsc_curve", "dtg_curve", "swelling_curve", "ftir_spectrum",
    "uvvis_spectrum", "xrd_pattern", "saxs_profile", "gpc_sec_chromatogram",
})


def compute_resolved_curve_metrics(
    transform: ResolvedScientificTransform, *, semantic: dict[str, Any],
) -> list[dict[str, Any]]:
    """Apply existing metric definitions to the same ordered canonical curve data."""

    from sciplot_core.semantic_sources.curve_output import curve_table_frame

    if transform.contract.semantic_family != semantic.get("semantic_family"):
        raise ValueError("Resolved curve metrics require the same scientific family.")
    # Legacy normalized tables have text-valued metadata plus decimal cells.
    # Keep that same projection, including the same to_numeric policy, in memory.
    parser_na = cast(set[str], import_module("pandas._libs.parsers").STR_NA_VALUES)
    frame = curve_table_frame(transform.series).map(str)
    return _single_curve_metrics(frame.replace(list(parser_na), float("nan")), semantic)


def _single_curve_metrics(source: Path | pd.DataFrame, semantic: dict[str, Any]) -> list[dict[str, Any]]:
    rule_id = str(semantic.get("rule_id") or "")
    if rule_id == "tga_curve":
        rows = _tga_metrics(source)
    elif rule_id == "dsc_curve":
        rows = _dsc_metrics(source)
    elif rule_id == "dtg_curve":
        rows = _paired_extreme_position_metrics(
            source,
            metric_name=_analysis_metric_name(semantic, "dtg_peak_temperature_C"),
            x_unit=semantic["axis_plan"]["x"]["canonical_unit"],
            extreme="maximum",
            x_tokens=("temperature",),
            y_tokens=("derivative mass", "dtg", "derivative"),
            reason=(
                "Temperature of the maximum finite -d(mass)/dT response in "
                "the canonical paired trace."
            ),
        )
    elif rule_id == "swelling_curve":
        rows = _swelling_metrics(source)
    elif rule_id == "ftir_spectrum":
        rows = _ftir_peak_position_metrics(
            source,
            metric_name=_analysis_metric_name(
                semantic,
                "observed_response_extremum_wavenumber_cm-1",
            ),
        )
    elif rule_id == "uvvis_spectrum":
        rows = _paired_extreme_position_metrics(
            source,
            metric_name=_analysis_metric_name(semantic, "strongest_peak_position"),
            x_unit=semantic["axis_plan"]["x"]["canonical_unit"],
            extreme="maximum",
            x_tokens=("wavelength",),
            y_tokens=("absorbance",),
        )
    elif rule_id == "xrd_pattern":
        rows = _paired_extreme_position_metrics(
            source,
            metric_name=_analysis_metric_name(semantic, "main_peak_2theta"),
            x_unit=semantic["axis_plan"]["x"]["canonical_unit"],
            extreme="maximum",
            x_tokens=("diffraction angle", "angle", "2theta", "2 theta"),
            y_tokens=("intensity",),
            reason=(
                "Diffraction angle of the maximum finite observed intensity; "
                "this descriptive position does not assign a crystalline phase."
            ),
        )
    elif rule_id == "saxs_profile":
        rows = _interior_local_peak_position_metrics(
            source,
            metric_name=_analysis_metric_name(semantic, "main_scattering_peak_q"),
            x_unit=semantic["axis_plan"]["x"]["canonical_unit"],
            x_tokens=("q",),
            y_tokens=("intensity",),
        )
    elif rule_id == "gpc_sec_chromatogram":
        rows = _paired_extreme_position_metrics(
            source,
            metric_name=_analysis_metric_name(
                semantic,
                "peak_molar_mass_g_mol",
            ),
            x_unit=semantic["axis_plan"]["x"]["canonical_unit"],
            extreme="maximum",
            x_tokens=("molar mass", "molecular weight", "mw"),
            y_tokens=(
                "differential weight fraction",
                "dwdlogm",
                "weight distribution",
            ),
            reason=(
                "Molar mass at the maximum finite instrument-exported dW/dlog M "
                "value; no molecular-weight calibration is inferred from RI."
            ),
        )
    else:
        raise ValueError(f"No deterministic single-curve metrics for {rule_id!r}.")
    return rows
