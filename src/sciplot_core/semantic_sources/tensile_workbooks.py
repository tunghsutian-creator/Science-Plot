"""Read tensile workbook curves and specimen summaries."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
import pandas as pd
from sciplot_core.foundation.text_values import (
    clean_text as _clean_text,
    token as _token,
)
from sciplot_core.materials_rules import (
    ELONGATION_AT_BREAK_METRIC,
)
from sciplot_core.materials_rules.catalog_axes import (
    TENSILE_STRAIN_AXIS,
    TENSILE_STRESS_AXIS,
)
from sciplot_core.materials_rules.models import AxisSpec


from sciplot_core.semantic_sources.models import (
    CurveSeriesPayload,
)

from sciplot_core.semantic_sources.paired_curve_table_metadata import header_quantity_text
from sciplot_core.semantic_sources.table_scanning import (
    _float,
    _scan_curve_series_source,
)


def _read_tensile_workbook_series(source: Path, *, selected_sheet: str | None = None) -> list[CurveSeriesPayload]:
    series_list = _scan_curve_series_source(
        source,
        x_aliases=("strain", "拉伸应变"),
        y_aliases=("stress", "σ", "sigma", "拉伸应力", "应力"),
        x_label="Tensile strain",
        y_label="Tensile stress",
        default_x_unit="%",
        default_y_unit="MPa",
        sample_prefix=source.stem,
        selected_sheet=selected_sheet,
    )
    if not series_list:
        raise ValueError("No tensile curves found by structure scan.")
    for series in series_list:
        header = str((series.diagnostics or {}).get("source_y_header", "")).casefold()
        if "specific stress" in header or "比应力" in header:
            raise ValueError("Specific stress is a different quantity and cannot be relabelled as stress.")
    return series_list


def _curated_axis_label(label: str, axis: AxisSpec) -> str:
    # Curated sheets retain their original headers below; only the rule's exact
    # aliases may acquire its scientific identity. Never use substring matching.
    accepted = {value.casefold() for value in (axis.canonical_label, *axis.aliases)}
    if label and label.casefold() not in accepted:
        raise ValueError(f"Unrecognized {axis.canonical_label} header: {label!r}.")
    return axis.canonical_label


# Plain labels are the historical All_Specimens contract, not substring aliases.
_CURATED_SUMMARY_QUANTITIES = {
    "strength_MPa": {"strength", "tensilestrength", "ultimatetensilestrength"},
    "modulus_MPa": {"modulus", "tensilemodulus", "youngsmodulus"},
    ELONGATION_AT_BREAK_METRIC: {"elongation", "elongationatbreak", "strainatbreak",
                                 "tensilestrainatbreak"},
}


def _summary_columns(headers: list[object]) -> dict[str, int]:
    columns: dict[str, int] = {}
    for index, header in enumerate(headers):
        quantity = _token(header_quantity_text(header))
        for metric, accepted in _CURATED_SUMMARY_QUANTITIES.items():
            if quantity not in accepted:
                continue
            if metric in columns:
                raise ValueError(
                    f"Ambiguous All_Specimens {metric}: {headers[columns[metric]]!r} and {header!r}."
                )
            columns[metric] = index
    return columns


def _read_tensile_workbook_directory(
    source: Path,
) -> tuple[list[CurveSeriesPayload], list[dict[str, Any]]]:
    """Read curated tensile workbooks as representative curves plus repeats.

    These workbooks are already reduced exports: ``Representative_Curve`` is
    the authoritative curve for each sample, while ``All_Specimens`` is the
    authoritative replicate table for summary metrics.  Do not scan
    ``All_Curves`` here, because that would replace the requested
    representative-only presentation with every specimen trace.
    """

    workbook_paths = sorted(
        path
        for path in source.rglob("*")
        if path.is_file() and path.suffix.casefold() in {".xlsx", ".xls"}
    )
    if not workbook_paths:
        raise ValueError(f"No tensile workbook files found under {source}.")

    representatives: list[CurveSeriesPayload] = []
    summary_rows: list[dict[str, Any]] = []
    for workbook_path in workbook_paths:
        try:
            representative = (
                pd.read_excel(
                    workbook_path,
                    sheet_name="Representative_Curve",
                    header=None,
                )
                .dropna(how="all")
                .dropna(axis=1, how="all")
            )
            if representative.shape[0] < 4 or representative.shape[1] < 2:
                raise ValueError("Representative_Curve has no two-column data.")
            points = tuple(
                (x_value, y_value)
                for x_value, y_value in (
                    (
                        _float(representative.iat[row_index, 0]),
                        _float(representative.iat[row_index, 1]),
                    )
                    for row_index in range(3, representative.shape[0])
                )
                if x_value is not None and y_value is not None
            )
            if len(points) < 2:
                raise ValueError(
                    "Representative_Curve has fewer than two numeric points."
                )
            sample = workbook_path.stem
            try:
                metadata = pd.read_excel(
                    workbook_path, sheet_name="DataStudio_Metadata", header=None
                )
                for row_index in range(metadata.shape[0]):
                    if _clean_text(metadata.iat[row_index, 0]).casefold() == "label":
                        metadata_sample = _clean_text(metadata.iat[row_index, 1])
                        if metadata_sample:
                            sample = metadata_sample
                        break
            except (KeyError, ValueError, IndexError):
                pass
            source_x_label = _clean_text(representative.iat[0, 0])
            source_y_label = _clean_text(representative.iat[0, 1])
            source_x_unit = _clean_text(representative.iat[1, 0])
            source_y_unit = _clean_text(representative.iat[1, 1])
            representatives.append(
                CurveSeriesPayload(
                    sample=sample,
                    x_label=_curated_axis_label(source_x_label, TENSILE_STRAIN_AXIS),
                    x_unit=source_x_unit or "%",
                    y_label=_curated_axis_label(source_y_label, TENSILE_STRESS_AXIS),
                    y_unit=source_y_unit or "MPa",
                    points=points,
                    diagnostics={
                        "source_file": str(workbook_path),
                        "source_table": "Representative_Curve",
                        "representative_source": "workbook Representative_Curve sheet",
                        "source_x_label": source_x_label,
                        "source_y_label": source_y_label,
                        "source_x_unit": source_x_unit,
                        "source_y_unit": source_y_unit,
                    },
                )
            )

            specimens = pd.read_excel(workbook_path, sheet_name="All_Specimens", header=None)
            if specimens.empty:
                continue
            headers = specimens.iloc[0].tolist()
            metric_columns = _summary_columns(headers)
            for row_index, row in enumerate(specimens.iloc[1:].itertuples(index=False, name=None)):
                metrics = {
                    metric: _float(row[column])
                    for metric, column in metric_columns.items()
                }
                metrics = {
                    metric: value
                    for metric, value in metrics.items()
                    if value is not None
                }
                if not metrics:
                    continue
                replicate = _clean_text(row[0])
                summary_rows.append(
                    {
                        "sample": sample,
                        "replicate": replicate
                        or f"{workbook_path.stem}_{row_index + 1}",
                        **metrics,
                        "source_file": f"{workbook_path}:{replicate or row_index + 1}",
                        "reported_metric_headers": json.dumps(
                            {
                                metric: str(headers[column])
                                for metric, column in metric_columns.items()
                            },
                            ensure_ascii=False,
                            sort_keys=True,
                        ),
                    }
                )
        except (KeyError, ValueError, IndexError) as exc:
            raise ValueError(
                f"Could not read tensile workbook {workbook_path.name}: {exc}"
            ) from exc

    if not summary_rows:
        raise ValueError(f"No tensile specimen metrics found under {source}.")
    return representatives, summary_rows
