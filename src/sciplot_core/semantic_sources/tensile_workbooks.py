"""Read tensile workbook curves and specimen summaries."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sciplot_core.semantic_sources.curated_mechanical_workbooks import (
    legacy_curated_mechanical_tables, read_curated_mechanical_workbooks,
)
from sciplot_core.semantic_sources.mechanical_fact_models import fail_mechanical_source_facts as fail
from sciplot_core.semantic_sources.models import CurveSeriesPayload
from sciplot_core.semantic_sources.table_scanning import _scan_curve_series_source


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


def _read_tensile_workbook_directory(
    source: Path,
) -> tuple[list[CurveSeriesPayload], list[dict[str, Any]]]:
    """Named reduced tensile workbooks are not individual specimen curves."""
    workbooks = read_curated_mechanical_workbooks(source, rule_id="tensile_curve")
    if not workbooks:
        fail("mechanical_source_contract_invalid", f"No curated tensile workbook files found under {source}.")
    return legacy_curated_mechanical_tables(workbooks, rule_id="tensile_curve")
