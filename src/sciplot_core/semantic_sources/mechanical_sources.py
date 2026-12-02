"""Read non-tensile mechanical curves and specimen summaries."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from sciplot_core.policy import (
    COMPRESSION_X_AXIS_LABEL,
    COMPRESSION_Y_AXIS_LABEL,
    FLEXURAL_X_AXIS_LABEL,
    FLEXURAL_Y_AXIS_LABEL,
)


from sciplot_core.semantic_sources.models import (
    CurveSeriesPayload,
)

from sciplot_core.semantic_sources.curated_mechanical_workbooks import (
    legacy_curated_mechanical_tables, read_curated_mechanical_workbooks,
)
from sciplot_core.semantic_sources.table_scanning import _scan_curve_series_source

_NON_TENSILE_MECHANICAL_CONTRACTS: dict[str, dict[str, Any]] = {
    "compression_curve": {
        "x_label": COMPRESSION_X_AXIS_LABEL.removesuffix(" (%)"),
        "y_label": COMPRESSION_Y_AXIS_LABEL.removesuffix(" (MPa)"),
        "x_aliases": ("strain", "compressive strain", "compression strain", "压缩应变"),
        "y_aliases": (
            "stress",
            "compressive stress",
            "compression stress",
            "压缩应力",
            "σ",
        ),
        "strength_metric": "compressive_strength_MPa",
        "magnitude": True,
    },
    "flexural_curve": {
        "x_label": FLEXURAL_X_AXIS_LABEL.removesuffix(" (%)"),
        "y_label": FLEXURAL_Y_AXIS_LABEL.removesuffix(" (MPa)"),
        "x_aliases": ("strain", "flexural strain", "bending strain", "弯曲应变"),
        "y_aliases": ("stress", "flexural stress", "bending stress", "弯曲应力", "σ"),
        "strength_metric": "flexural_strength_MPa",
        "magnitude": False,
    },
}


def _read_non_tensile_mechanical_series(
    source: Path,
    *,
    family: str,
) -> list[CurveSeriesPayload]:
    contract = _NON_TENSILE_MECHANICAL_CONTRACTS[family]
    paths = (
        [
            path
            for path in sorted(source.rglob("*"))
            if path.is_file()
            and path.suffix.casefold() in {".csv", ".tsv", ".txt", ".xlsx", ".xls"}
        ]
        if source.is_dir()
        else [source]
    )
    series_list: list[CurveSeriesPayload] = []
    errors: list[str] = []
    for path in paths:
        try:
            parsed = _scan_curve_series_source(
                path,
                x_aliases=contract["x_aliases"],
                y_aliases=contract["y_aliases"],
                x_label=str(contract["x_label"]),
                y_label=str(contract["y_label"]),
                default_x_unit="%",
                default_y_unit="MPa",
                sample_prefix=path.stem,
            )
        except (OSError, ValueError) as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        series_list.extend(
            CurveSeriesPayload(
                sample=series.sample,
                x_label=series.x_label,
                x_unit=series.x_unit,
                y_label=series.y_label,
                y_unit=series.y_unit,
                points=series.points,
                diagnostics={
                    **(series.diagnostics or {}),
                    "source_file": str(path.resolve()),
                },
            )
            for series in parsed
        )
    if not series_list:
        detail = "; ".join(errors[:3])
        raise ValueError(
            f"No {family.removesuffix('_curve')} stress-strain curves found under "
            f"{source}. {detail}".strip()
        )
    return series_list


def _read_non_tensile_mechanical_workbook_directory(
    source: Path,
    *,
    family: str,
) -> tuple[list[CurveSeriesPayload], list[dict[str, Any]]] | None:
    """Project the shared named-workbook reader onto the legacy source shape."""
    workbooks = read_curated_mechanical_workbooks(source, rule_id=family)
    return legacy_curated_mechanical_tables(workbooks, rule_id=family) if workbooks else None
