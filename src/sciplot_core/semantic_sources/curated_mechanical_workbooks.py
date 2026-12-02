"""Read named mechanical worksheets once, with original cell identities."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import math
from typing import Any
from pathlib import Path

import pandas as pd

from sciplot_core.foundation.text_values import clean_text, token
from sciplot_core.materials_rules.catalog_axes import (
    COMPRESSION_STRAIN_AXIS, COMPRESSION_STRESS_AXIS,
    FLEXURAL_STRAIN_AXIS, FLEXURAL_STRESS_AXIS, TENSILE_STRAIN_AXIS, TENSILE_STRESS_AXIS,
)
from sciplot_core.materials_rules.mechanical_metrics import ELONGATION_AT_BREAK_METRIC
from sciplot_core.materials_rules.models import AxisSpec
from sciplot_core.mechanical_figure_contract import mechanical_figure_contract
from sciplot_core.semantic_sources.mechanical_fact_models import fail_mechanical_source_facts as fail
from sciplot_core.semantic_sources.models import CurveSeriesPayload
from sciplot_core.semantic_sources.paired_curve_table_metadata import explicit_header_unit, header_quantity_text

REPRESENTATIVE_SHEET = "Representative_Curve"
SPECIMEN_SHEET = "All_Specimens"
_METADATA_SHEET = "DataStudio_Metadata"
_SHEETS = {REPRESENTATIVE_SHEET, SPECIMEN_SHEET}
_WORKBOOK_SUFFIXES = {".xlsx", ".xls"}

_AXES = {
    "flexural_curve": (FLEXURAL_STRAIN_AXIS, FLEXURAL_STRESS_AXIS),
    "compression_curve": (COMPRESSION_STRAIN_AXIS, COMPRESSION_STRESS_AXIS),
    "tensile_curve": (TENSILE_STRAIN_AXIS, TENSILE_STRESS_AXIS),
}
_METRICS = {
    "flexural_curve": (
        ("flexural_strength_MPa", "MPa", {"strength", "flexuralstrength", "bendingstrength", "弯曲强度"}),
    ),
    "compression_curve": (
        ("compressive_strength_MPa", "MPa", {"strength", "compressivestrength", "compressionstrength", "压缩强度"}),
    ),
    "tensile_curve": (
        ("strength_MPa", "MPa", {"strength", "tensilestrength", "ultimatetensilestrength"}),
        ("modulus_MPa", "MPa", {"modulus", "tensilemodulus", "youngsmodulus"}),
        (ELONGATION_AT_BREAK_METRIC, "%", {"elongation", "elongationatbreak", "strainatbreak", "tensilestrainatbreak"}),
    ),
}
_IDENTIFIERS = {"specimen", "specimenid", "specimenname", "filename", "replicate", "replicateid", "试样", "试样编号", "文件名"}


@dataclass(frozen=True, slots=True)
class CuratedMechanicalColumn:
    quantity: str
    column_index: int
    header: str
    unit: str
    unit_row_index: int | None = None


@dataclass(frozen=True, slots=True)
class CuratedMechanicalSpecimen:
    row_index: int
    specimen: str
    metrics: tuple[tuple[str, float | None], ...]


@dataclass(frozen=True, slots=True)
class CuratedMechanicalWorkbook:
    source: Path
    sha256: str
    sample: str
    x_column: CuratedMechanicalColumn
    y_column: CuratedMechanicalColumn
    specimen_column: CuratedMechanicalColumn | None
    metric_columns: tuple[CuratedMechanicalColumn, ...]
    curve_rows: tuple[tuple[int, float | None, float | None], ...]
    specimens: tuple[CuratedMechanicalSpecimen, ...]


def _quantity(value: object) -> str:
    return " ".join(header_quantity_text(value).casefold().split())


def _axis_column(headers: list[object], units: list[object], axis: AxisSpec,
                 quantity: str, source: Path) -> CuratedMechanicalColumn:
    aliases = {value.casefold() for value in (axis.canonical_label, *axis.aliases)}
    matches = [index for index, name in enumerate(headers) if _quantity(name) in aliases]
    if len(matches) != 1:
        fail("mechanical_source_contract_invalid",
             f"{source.name} {REPRESENTATIVE_SHEET} needs one unambiguous original {axis.canonical_label!r} column; found {len(matches)}.")
    index = matches[0]
    header = clean_text(headers[index])
    header_unit = explicit_header_unit(header)
    adjacent = clean_text(units[index]).strip("[]() ").strip()
    declarations = {item for item in (header_unit, adjacent) if item}
    if declarations != {axis.canonical_unit}:
        fail("mechanical_curve_unit_or_points_invalid",
             f"{source.name} {REPRESENTATIVE_SHEET} column {index + 1} needs explicit unit {axis.canonical_unit!r} and no conflicting units.")
    return CuratedMechanicalColumn(quantity, index, header, axis.canonical_unit, 1 if adjacent else 0)


def _specimen_columns(table: pd.DataFrame, rule_id: str,
                      source: Path) -> tuple[CuratedMechanicalColumn | None, tuple[CuratedMechanicalColumn, ...]]:
    headers = table.iloc[0].tolist() if len(table) else []
    columns: list[CuratedMechanicalColumn] = []
    for quantity, unit, accepted in _METRICS[rule_id]:
        matches = [index for index, header in enumerate(headers) if token(header_quantity_text(header)) in accepted]
        if len(matches) > 1:
            fail("mechanical_source_contract_invalid",
                 f"Ambiguous {SPECIMEN_SHEET} {quantity} in {source.name}: {[headers[i] for i in matches]!r}.")
        if not matches:
            continue
        index = matches[0]
        header = clean_text(headers[index])
        if explicit_header_unit(header) != unit:
            fail("mechanical_summary_unit_unverified",
                 f"{source.name} {SPECIMEN_SHEET} {header!r} does not declare required unit {unit!r}.")
        columns.append(CuratedMechanicalColumn(quantity, index, header, unit, 0))
    if not columns and rule_id != "tensile_curve":
        fail("mechanical_source_contract_invalid",
             f"{source.name} {SPECIMEN_SHEET} needs an exact {rule_id.removesuffix('_curve')} strength column, not yield or a different measurement.")
    if not columns:
        return None, ()
    ids = [i for i, value in enumerate(headers) if token(value) in _IDENTIFIERS]
    if len(ids) != 1:
        fail("mechanical_source_contract_invalid",
             f"{source.name} {SPECIMEN_SHEET} needs one exact specimen identity column; found {len(ids)}.")
    index = ids[0]
    return CuratedMechanicalColumn("specimen", index, clean_text(headers[index]), ""), tuple(columns)


def _number(value: object, *, source: Path, sheet: str, row: int, column: int) -> float | None:
    label = clean_text(value)
    if not label:
        return None
    try:
        number = float(label)
    except ValueError:
        number = math.nan
    if not math.isfinite(number):
        fail("mechanical_source_contract_invalid",
             f"{source.name} {sheet} row {row + 1}, column {column + 1} is not a finite numeric cell.")
    return number


def _curve_rows(table: pd.DataFrame, x: CuratedMechanicalColumn, y: CuratedMechanicalColumn,
                source: Path) -> tuple[tuple[int, float | None, float | None], ...]:
    indices = [x.column_index, y.column_index]
    rows = list(enumerate(table.iloc[3:, indices].itertuples(index=False, name=None), start=3))
    # Empty trailing selected columns are padding, not a hole in the observed interval.
    relevant = [i for i, (_, cells) in enumerate(rows) if any(clean_text(value) for value in cells)]
    rows = rows[relevant[0]:relevant[-1] + 1] if relevant else []
    measured = tuple(
        (row, _number(xx, source=source, sheet=REPRESENTATIVE_SHEET, row=row, column=x.column_index),
         _number(yy, source=source, sheet=REPRESENTATIVE_SHEET, row=row, column=y.column_index))
        for row, (xx, yy) in rows
    )
    if sum(xx is not None and yy is not None for _, xx, yy in measured) < 2:
        fail("mechanical_curve_unit_or_points_invalid",
             f"{source.name} {REPRESENTATIVE_SHEET} needs at least two complete numeric coordinate pairs.")
    return measured


def _specimens(table: pd.DataFrame, specimen: CuratedMechanicalColumn | None,
               metrics: tuple[CuratedMechanicalColumn, ...], source: Path) -> tuple[CuratedMechanicalSpecimen, ...]:
    if specimen is None:
        return ()
    selected = [specimen.column_index, *(column.column_index for column in metrics)]
    rows = []
    seen = set()
    values = table.iloc[1:, selected].itertuples(index=False, name=None)
    for index, (identity, *numbers) in enumerate(values, start=1):
        name = clean_text(identity)
        if not name and not any(clean_text(value) for value in numbers):
            continue
        if not name or name in seen:
            fail("mechanical_source_contract_invalid",
                 f"{source.name} {SPECIMEN_SHEET} row {index + 1} is missing a unique specimen identity.")
        seen.add(name)
        rows.append(CuratedMechanicalSpecimen(index, name, tuple(
            (metric.quantity, _number(number, source=source, sheet=SPECIMEN_SHEET, row=index, column=metric.column_index))
            for metric, number in zip(metrics, numbers, strict=True)
        )))
    return tuple(rows)


def _sample(workbook: pd.ExcelFile, source: Path) -> str:
    if _METADATA_SHEET not in workbook.sheet_names:
        return source.stem
    table = workbook.parse(_METADATA_SHEET, header=None, keep_default_na=False)
    labels = {clean_text(row[1]) for row in table.itertuples(index=False, name=None)
              if len(row) > 1 and clean_text(row[0]).casefold() == "label" and clean_text(row[1])}
    if len(labels) > 1:
        fail("mechanical_source_contract_invalid", f"{source.name} has conflicting {_METADATA_SHEET} sample labels.")
    return next(iter(labels), source.stem)


def _read(workbook: pd.ExcelFile, source: Path, file_sha: str, rule_id: str) -> CuratedMechanicalWorkbook:
    table = workbook.parse(REPRESENTATIVE_SHEET, header=None, keep_default_na=False)
    if table.shape[0] < 4 or table.shape[1] < 2:
        fail("mechanical_source_contract_invalid", f"{source.name} {REPRESENTATIVE_SHEET} has no two-column curve.")
    headers, units = table.iloc[0].tolist(), table.iloc[1].tolist()
    x_axis, y_axis = _AXES[rule_id]
    contract = mechanical_figure_contract(rule_id).primary_task
    x = _axis_column(headers, units, x_axis, contract.x_metric, source)
    y = _axis_column(headers, units, y_axis, contract.y_metric, source)
    specimen_table = workbook.parse(SPECIMEN_SHEET, header=None, keep_default_na=False)
    specimen, metrics = _specimen_columns(specimen_table, rule_id, source)
    return CuratedMechanicalWorkbook(
        source, file_sha, _sample(workbook, source), x, y, specimen, metrics,
        _curve_rows(table, x, y, source), _specimens(specimen_table, specimen, metrics, source),
    )


def read_curated_mechanical_workbooks(source: Path, *, rule_id: str) -> tuple[CuratedMechanicalWorkbook, ...] | None:
    """Read one immutable original snapshot per workbook; None denotes an unrelated workbook layout."""
    if rule_id not in _AXES:
        raise ValueError(f"Unsupported mechanical rule {rule_id!r}.")
    paths = (sorted(source.rglob("*")) if source.is_dir() else [source])
    workbooks: list[CuratedMechanicalWorkbook] = []
    unrelated = []
    for path in paths:
        if not path.is_file() or path.suffix.casefold() not in _WORKBOOK_SUFFIXES:
            continue
        original = path.read_bytes()
        with BytesIO(original) as stream, pd.ExcelFile(stream) as workbook:
            names = _SHEETS.intersection(workbook.sheet_names)
            if not names:
                unrelated.append(path.name)
                continue
            if names != _SHEETS:
                fail("mechanical_source_contract_invalid",
                     f"{path.name} is missing curated sheet(s) {sorted(_SHEETS - names)}; it cannot fall back to unmapped curve scanning.")
            workbooks.append(_read(workbook, path.resolve(), sha256(original).hexdigest(), rule_id))
    if workbooks and unrelated:
        fail("mechanical_source_contract_invalid",
             f"Curated and other layouts are mixed: {', '.join(unrelated)}. Select only the intended curated workbooks.")
    return tuple(workbooks) if workbooks else None


def legacy_curated_mechanical_tables(
    workbooks: tuple[CuratedMechanicalWorkbook, ...], *, rule_id: str,
) -> tuple[list[CurveSeriesPayload], list[dict[str, Any]]]:
    """Project legacy fully observed curves; safe missing values need the reviewed portable path."""
    contract = mechanical_figure_contract(rule_id).primary_task
    curves = []
    summaries = []
    for workbook in workbooks:
        if rule_id == "flexural_curve":
            missing = [row + 1 for row, x, y in workbook.curve_rows if x is None or y is None]
            if missing:
                fail("mechanical_curated_curve_gap_requires_review",
                     f"{workbook.source.name} {REPRESENTATIVE_SHEET} has missing coordinates at row(s) {missing}; this legacy route cannot draw a verified gap.")
            missing = [item.row_index + 1 for item in workbook.specimens if any(v is None for _, v in item.metrics)]
            if missing:
                fail("mechanical_curated_specimen_missing_requires_review",
                     f"{workbook.source.name} {SPECIMEN_SHEET} has missing strengths at row(s) {missing}; review them before reducing n.")
        curves.append(CurveSeriesPayload(
            workbook.sample, contract.source_x_label, workbook.x_column.unit, contract.source_y_label, workbook.y_column.unit,
            tuple((x, y) for _, x, y in workbook.curve_rows if x is not None and y is not None),
            {"source_file": str(workbook.source), "source_table": REPRESENTATIVE_SHEET,
             "representative_source": "workbook Representative_Curve sheet",
             "source_x_label": workbook.x_column.header, "source_y_label": workbook.y_column.header,
             "source_x_unit": workbook.x_column.unit, "source_y_unit": workbook.y_column.unit},
        ))
        for record in workbook.specimens:
            metrics = {metric: abs(value) if rule_id == "compression_curve" else value
                       for metric, value in record.metrics if value is not None}
            if metrics:
                summaries.append({
                    "sample": workbook.sample, "replicate": record.specimen, **metrics,
                    "source_file": f"{workbook.source}:{record.specimen}",
                    **({"strength_source": "instrument_report"} if rule_id != "tensile_curve" else {}),
                    "reported_metric_headers": json.dumps(
                        {column.quantity: column.header for column in workbook.metric_columns}, ensure_ascii=False, sort_keys=True),
                })
    if not summaries:
        noun = "tensile specimen metrics" if rule_id == "tensile_curve" else f"{rule_id.removesuffix('_curve')} specimen strengths"
        fail("mechanical_source_contract_invalid", f"No {noun} found in selected workbooks.")
    return curves, summaries
