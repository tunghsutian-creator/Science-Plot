"""Validate and read canonical impact replicate tables."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from sciplot_core.foundation.source_locations import literal_source_path, resolve_source_path
from sciplot_core.foundation.text_values import (
    clean_text as _clean_text,
    token as _token,
)

from sciplot_core.semantic_sources.impact_units import (
    _canonical_impact_unit, _impact_unit_candidate_from_header, _is_impact_metric, _validated_impact_unit,
)
from sciplot_core.source_tables import (
    read_raw_table,
)

from sciplot_core.semantic_sources.models import (
    ImpactReplicatePayload,
    _ImpactDataValidationError,
)

from sciplot_core.semantic_sources.table_scanning import (
    _float,
)
from sciplot_core.semantic_sources.table_candidate_sources import read_candidate_tables as _read_candidate_tables


def _impact_payload(
    groups: dict[str, list[float]], *, unit: str
) -> ImpactReplicatePayload:
    populated = [(sample, values) for sample, values in groups.items() if values]
    if not populated:
        raise ValueError("Impact table did not contain numeric impact values.")
    max_len = max(len(values) for _sample, values in populated)
    rows: list[tuple[object, ...]] = [
        tuple("Impact strength" for _sample, _values in populated),
        tuple(unit for _sample, _values in populated),
        tuple(sample for sample, _values in populated),
    ]
    for row_index in range(max_len):
        rows.append(
            tuple(
                values[row_index] if row_index < len(values) else ""
                for _sample, values in populated
            )
        )
    return ImpactReplicatePayload(
        rows=tuple(rows),
        samples=tuple(sample for sample, _values in populated),
        replicate_counts=tuple(len(values) for _sample, values in populated),
        values=tuple(tuple(values) for _sample, values in populated),
        unit=unit,
    )


class ImpactConditionConflict(_ImpactDataValidationError):
    """A proposed sample group includes differently declared original metrics."""


def _impact_metric_identity(header: str) -> str:
    unit = _impact_unit_candidate_from_header(header)
    if unit is not None and _canonical_impact_unit(unit) is not None:
        head, _, tail = header.rpartition(unit)
        if not tail.strip(" ])") and head:
            header = head.rstrip(" ([")
    label = " ".join(header.casefold().split())
    # Decimal suffixes on bare instrument Re headers identify repeated columns,
    # not test conditions. Do not strip qualifiers such as notch or temperature.
    if re.fullmatch(r"re\.[1-9]\d*", label) or _token(label) in {"re", "impact", "impactstrength", "冲击", "冲击强度"}:
        return "impact strength"
    return label


def require_same_impact_metric(
    selected: dict[str, tuple[str, int]],
    *,
    table: str,
    sample: str,
    header: str,
    column: int,
) -> None:
    """Use original metric evidence without inferring condition equivalence."""
    previous_header, previous_column = selected.setdefault(sample, (header, column))
    if _impact_metric_identity(previous_header) != _impact_metric_identity(header):
        raise ImpactConditionConflict(
            f"Impact table {table!r}, sample {sample!r}: original columns "
            f"{previous_column + 1} ({previous_header!r}) and {column + 1} ({header!r}) "
            "declare different metrics or conditions. Select compatible original "
            "replicate columns separately; no values were pooled."
        )


@dataclass(frozen=True)
class _WideImpactMetric:
    table: str
    header: str
    column: int


def _wide_impact_columns(
    table_name: str, raw_table: pd.DataFrame,
) -> Iterator[tuple[str, list[float], object, _WideImpactMetric]]:
    if raw_table.shape[0] < 4:
        return
    selected: dict[str, tuple[str, int]] = {}
    for column in range(raw_table.shape[1]):
        header = _clean_text(raw_table.iat[0, column])
        sample = _clean_text(raw_table.iat[2, column])
        if not sample or not _is_impact_metric(_token(header)):
            continue
        values = [
            value
            for row_index in range(3, raw_table.shape[0])
            if (value := _float(raw_table.iat[row_index, column])) is not None
        ]
        if values:
            physical_column = int(raw_table.columns[column])
            require_same_impact_metric(selected, table=table_name, sample=sample,
                                       header=header, column=physical_column)
            yield sample, values, raw_table.iat[1, column], _WideImpactMetric(
                table_name, header, physical_column,
            )


_CompactConditions = dict[str, tuple[str, Path, int]]


def _read_impact_canonical_tables(
    source: Path, *, conditions: _CompactConditions,
) -> tuple[ImpactReplicatePayload, dict[str, _WideImpactMetric]]:
    """Read three-label-row impact tables, preserving every workbook sheet."""

    parsed: list[tuple[str, str, list[float], _WideImpactMetric]] = []
    unit_candidates: list[object] = []
    for table_name, raw_table in _read_candidate_tables(source):
        if source.suffix.casefold() == ".csv" and _compact_condition_column(raw_table) is not None:
            # Explicit row metadata takes precedence over interpreting observations
            # as the three header rows of a wide replicate table.
            return _read_impact_compact_table(source, conditions=conditions, raw=raw_table), {}
        sheet_label = table_name.split(":", 1)[-1] if ":" in table_name else ""
        for sample, values, unit, metric in _wide_impact_columns(table_name, raw_table):
            parsed.append((sheet_label, sample, values, metric))
            unit_candidates.append(unit)
    if not parsed:
        raise ValueError("Could not find a three-label-row impact table.")

    sample_counts = {
        sample: sum(1 for _sheet, candidate, _values, _metric in parsed if candidate == sample)
        for _sheet, sample, _values, _metric in parsed
    }
    groups: dict[str, list[float]] = {}
    display_owners: dict[str, tuple[str, str]] = {}
    metrics: dict[str, _WideImpactMetric] = {}
    for sheet_label, sample, values, metric in parsed:
        label = (
            f"{sample} ({sheet_label})"
            if sample_counts[sample] > 1 and sheet_label
            else sample
        )
        identity = sheet_label, sample
        if label in display_owners and display_owners[label] != identity:
            raise _ImpactDataValidationError(
                "Distinct original impact groups have the same sample/sheet display label. "
                "Choose explicit original replicate columns to retain independent source identities; "
                "no groups were merged and no source text was rewritten."
            )
        display_owners[label] = identity
        metrics.setdefault(label, metric)
        groups.setdefault(label, []).extend(values)
    return _impact_payload(groups, unit=_validated_impact_unit(unit_candidates)), metrics


def read_impact_condition_payloads(
    source: Path,
) -> list[tuple[str, ImpactReplicatePayload]]:
    """Return independently controlled workbook sheets as separate figures."""

    if source.suffix.casefold() not in {".xlsx", ".xls", ".xlsm"}:
        return []
    conditions: list[tuple[str, ImpactReplicatePayload]] = []
    for table_name, raw_table in _read_candidate_tables(source):
        groups: dict[str, list[float]] = {}
        unit_candidates: list[object] = []
        for sample, values, unit, _metric in _wide_impact_columns(table_name, raw_table):
            groups.setdefault(sample, []).extend(values)
            unit_candidates.append(unit)
        if not groups:
            continue
        condition = table_name.split(":", 1)[-1] if ":" in table_name else table_name
        conditions.append(
            (
                condition,
                _impact_payload(
                    groups,
                    unit=_validated_impact_unit(unit_candidates),
                ),
            )
        )
    return conditions


def _read_impact_block_table(source: Path) -> ImpactReplicatePayload:
    raw = read_raw_table(source).dropna(axis=1, how="all")
    if raw.shape[0] < 3:
        raise ValueError("Impact block table needs at least three rows.")
    re_columns: list[tuple[str, int]] = []
    unit_candidates: list[object] = []
    for column in range(raw.shape[1]):
        header = _clean_text(raw.iat[1, column] if raw.shape[0] > 1 else "")
        header_token = _token(header)
        if not (
            header_token.startswith("re")
            or "impact" in header_token
            or "冲击" in header_token
        ):
            continue
        sample = ""
        for sample_column in range(column, -1, -1):
            candidate = _clean_text(raw.iat[0, sample_column])
            if candidate:
                sample = candidate
                break
        if not sample:
            sample = f"Sample {len(re_columns) + 1}"
        unit_candidate = _impact_unit_candidate_from_header(header)
        if unit_candidate:
            unit_candidates.append(unit_candidate)
        re_columns.append((sample, column))
    if not re_columns:
        raise ValueError("Could not find grouped impact strength columns.")
    groups: dict[str, list[float]] = {}
    for sample, column in re_columns:
        values = groups.setdefault(sample, [])
        for row_index in range(2, raw.shape[0]):
            value = _float(raw.iat[row_index, column])
            if value is not None:
                values.append(value)
    return _impact_payload(groups, unit=_validated_impact_unit(unit_candidates))


def _compact_condition_column(raw: pd.DataFrame) -> int | None:
    if raw.empty:
        return None
    headers = [_token(value) for value in raw.iloc[0].tolist()]
    if not {"sample", "samplename"}.intersection(headers) or not any(
        "impact" in header or "冲击" in header for header in headers
    ):
        return None
    matches = [column for column, header in enumerate(headers)
               if header in {"condition", "testcondition"}]
    if len(matches) > 1:
        raise ImpactConditionConflict("Select one original compact Impact Condition column; more than one is declared.")
    return matches[0] if matches else None


def _read_impact_compact_table(
    source: Path, *, conditions: _CompactConditions, raw: pd.DataFrame | None = None,
) -> ImpactReplicatePayload:
    if raw is None:
        raw = read_raw_table(source)
    raw = raw.dropna(how="all").dropna(axis=1, how="all")
    if raw.shape[0] < 2:
        raise ValueError(
            "Impact compact table needs a header and at least one data row."
        )
    headers = [_token(value) for value in raw.iloc[0].tolist()]
    sample_col = next(
        (
            index
            for index, token in enumerate(headers)
            if token in {"sample", "samplename"}
        ),
        None,
    )
    metric_col = next(
        (
            index
            for index, token in enumerate(headers)
            if "impact" in token or "冲击" in token
        ),
        None,
    )
    if sample_col is None or metric_col is None:
        raise ValueError("Impact compact table needs sample and impact columns.")
    condition_col = _compact_condition_column(raw)
    header_unit = _impact_unit_candidate_from_header(
        _clean_text(raw.iat[0, metric_col])
    )
    unit_col = (
        metric_col + 1
        if header_unit is None and metric_col + 1 < raw.shape[1]
        else None
    )
    groups: dict[str, list[float]] = {}
    units: list[object] = [header_unit] if header_unit is not None else []
    for row_index in range(1, raw.shape[0]):
        sample = _clean_text(raw.iat[row_index, sample_col])
        value = _float(raw.iat[row_index, metric_col])
        if not sample or value is None:
            continue
        if condition_col is not None:
            condition = _clean_text(raw.iat[row_index, condition_col])
            original_row = int(raw.index[row_index]) + 1
            if not condition:
                raise ImpactConditionConflict(
                    f"{source.name}, sample {sample!r}: original row {original_row} has no declared "
                    "Impact Condition. Select exact condition rows separately; no values were pooled."
                )
            previous, previous_source, previous_row = conditions.setdefault(sample, (condition, source, original_row))
            if previous != condition:
                locations = (
                    f"{source.name}, sample {sample!r}: original rows {previous_row} and {original_row}"
                    if previous_source == source
                    else f"Sample {sample!r}: {previous_source} row {previous_row} and {source} row {original_row}"
                )
                raise ImpactConditionConflict(
                    f"{locations} "
                    f"have different Impact Conditions ({previous!r} and {condition!r}). "
                    "Bind the existing categorical condition_column to compare groups, "
                    "or select one condition's rows; no values were pooled."
                )
        groups.setdefault(sample, []).append(value)
        if unit_col is not None:
            unit = _clean_text(raw.iat[row_index, unit_col])
            if unit:
                units.append(unit)
    return _impact_payload(groups, unit=_validated_impact_unit(units))


def _read_impact_source(source: Path) -> ImpactReplicatePayload:
    actual = resolve_source_path(source)
    if actual.is_dir():
        sources = [
            Path(literal_source_path(path))
            for path in sorted(actual.rglob("*"))
            if path.is_file() and path.suffix.lower() in {".xlsx", ".xls", ".csv"}
        ]
    else:
        sources = [source]
    if not sources:
        raise ValueError(f"No impact-strength tables found under {source}.")
    groups: dict[str, list[float]] = {}
    payload_units: list[object] = []
    errors: list[str] = []
    # Sample labels are pooled across files, so their declared conditions must agree across files too.
    conditions: _CompactConditions = {}
    selected_wide_metrics: dict[str, tuple[Path, _WideImpactMetric]] = {}
    for path in sources:
        wide_metrics: dict[str, _WideImpactMetric] = {}
        try:
            try:
                payload, wide_metrics = _read_impact_canonical_tables(path, conditions=conditions)
            except _ImpactDataValidationError:
                raise
            except ValueError:
                try:
                    payload = _read_impact_block_table(path)
                except _ImpactDataValidationError:
                    raise
                except ValueError:
                    payload = _read_impact_compact_table(path, conditions=conditions)
        except _ImpactDataValidationError:
            raise
        except ValueError as exc:
            errors.append(f"{path.name}: {exc}")
            continue
        for sample, metric in wide_metrics.items():
            previous_path, previous = selected_wide_metrics.setdefault(sample, (path, metric))
            if _impact_metric_identity(previous.header) != _impact_metric_identity(metric.header):
                raise ImpactConditionConflict(
                    f"Sample {sample!r}: {previous_path}, table {previous.table!r}, "
                    f"column {previous.column + 1} ({previous.header!r}) and "
                    f"{path}, table {metric.table!r}, column {metric.column + 1} ({metric.header!r}) "
                    "declare different metrics or conditions. Select compatible original "
                    "replicate columns separately; no values were pooled."
                )
        payload_units.append(payload.unit)
        for sample, values in zip(payload.samples, payload.values, strict=True):
            groups.setdefault(sample, []).extend(values)
    if not groups:
        raise ValueError("Could not parse impact-strength tables: " + "; ".join(errors))
    return _impact_payload(groups, unit=_validated_impact_unit(payload_units))
