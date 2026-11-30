"""Read raw tables and normalize missing, decimal, numeric, and condition values."""

from __future__ import annotations

from dataclasses import dataclass
from io import StringIO
import csv
import hashlib
from pathlib import Path

from sciplot_core.foundation.source_locations import resolve_source_path
from typing import Any, Literal, cast
import pandas as pd
from sciplot_core.foundation.text_decoding import smart_decode
from sciplot_core.source_tables.read_session import read_table_once
from sciplot_core.source_tables.parsing import (
    DECIMAL_ROUND_TRIP_ENCODING_V1, DECIMAL_ROUND_TRIP_ENCODING_V2,
    coerce_legacy_numeric_series, coerce_numeric_series,
)
from sciplot_core.mapping_contract import (
    DataColumnMapping,
    DataMappingProposal,
    DataSourceReference,
)

from sciplot_core.data_mapping.contracts import (
    _MISSING_STRINGS,
    _NUMERIC_COLUMN_ROLES,
    _DECIMAL_COMMA_NUMBER,
)

MappingNumericContract = Literal["v3", "legacy_fused", "legacy_round_trip"]
MAPPING_NUMERIC_V3: MappingNumericContract = "v3"
LEGACY_MAPPING_NUMERIC_CONTRACTS: tuple[MappingNumericContract, ...] = (
    "legacy_fused", "legacy_round_trip",
)


class MappingNumericRejected(ValueError):
    """One reconstruction rejects numeric cells or a declared numeric domain."""


def _coerce_mapping_numeric(values: pd.Series, *, numeric_contract: MappingNumericContract = MAPPING_NUMERIC_V3,
                            legacy_pandas: bool = False) -> pd.Series:
    """Keep one coherent historical pipeline, including its old sort distinction."""
    if numeric_contract == "v3":
        return coerce_numeric_series(values, encoding=DECIMAL_ROUND_TRIP_ENCODING_V2)
    if numeric_contract == "legacy_round_trip":
        return coerce_numeric_series(values, encoding=DECIMAL_ROUND_TRIP_ENCODING_V1, compatibility_fused_digits=None)
    if numeric_contract == "legacy_fused":
        if legacy_pandas:
            return coerce_legacy_numeric_series(values, fused_digits=True)
        return coerce_numeric_series(values, encoding=DECIMAL_ROUND_TRIP_ENCODING_V1, compatibility_fused_digits=True)
    raise ValueError(f"Unsupported mapping numeric contract: {numeric_contract!r}")


@dataclass
class _RawTable:
    source: DataSourceReference
    path: Path
    headers: tuple[str, ...]
    frame: pd.DataFrame


def _detect_delimiter(text: str, reference: DataSourceReference) -> str:
    if reference.delimiter != "auto":
        return reference.delimiter
    if Path(reference.relative_path).suffix.casefold() == ".tsv":
        return "\t"
    counts = dict.fromkeys(("\t", ";", ",", "|"), 0)
    # Count potential delimiters only outside CSV fields that start with a
    # quote. Doubled quotes and line breaks within those fields are content.
    chars = iter("".join(text.splitlines(keepends=True)[:40]))
    field_start, quoted = True, False
    for token in chars:
        char = token
        if quoted:
            if char != '"':
                continue
            char = next(chars, "")
            if char == '"':
                continue
            quoted = False
        elif field_start and char == '"':
            quoted, field_start = True, False
            continue
        if char in counts:
            counts[char] += 1
        field_start = char in counts or char in ("\r", "\n")
    delimiter, count = max(counts.items(), key=lambda item: (item[1], item[0]))
    if count <= 0:
        raise ValueError(
            f"Could not determine a delimiter for {reference.relative_path}."
        )
    if reference.decimal == "," and counts[";"] > 0:
        return ";"
    return delimiter


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(cast(Any, value)):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _original_text(value: object) -> str:
    return "" if value is None or pd.isna(cast(Any, value)) else str(value)


def _normalize_missing(value: object) -> object:
    text = _cell_text(value)
    if text.casefold() in _MISSING_STRINGS:
        return pd.NA
    return value


def _normalize_decimal_comma(value: object) -> object:
    if not isinstance(value, str):
        return value
    text = value.strip()
    if _DECIMAL_COMMA_NUMBER.fullmatch(text) is None:
        return value
    return text.replace(",", ".")


def _read_original_cells(
    reference: DataSourceReference,
    path: Path,
    *,
    preserve_cells: bool = False,
) -> pd.DataFrame:
    suffix = Path(reference.relative_path).suffix.casefold()
    if suffix in {".xlsx", ".xls", ".xlsm"}:
        sheet = reference.sheet if reference.sheet is not None else 0
        return pd.read_excel(path, sheet_name=sheet, header=None, dtype=object, keep_default_na=False)
    else:
        if reference.sheet is not None:
            raise ValueError(
                f"Text source {reference.relative_path} cannot select an Excel sheet."
            )
        payload = path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != reference.sha256:
            raise ValueError("The text source changed from its exact declared byte version.")
        text, _encoding = smart_decode(payload)
        delimiter = _detect_delimiter(text, reference)
        if preserve_cells or reference.data_start_row is not None:
            rows = list(csv.reader(StringIO(text), delimiter=delimiter))
            width = max(map(len, rows), default=0)
            # Pad only missing trailing cells; keep blank rows and physical columns.
            return pd.DataFrame([
                row if len(row) == width else [*row, *([None] * (width - len(row)))] for row in rows
            ])
        return pd.read_csv(
            StringIO(text),
            sep=delimiter,
            header=None,
            dtype=object,
            keep_default_na=False,
            na_filter=False,
            skip_blank_lines=True,
            engine="python",
        )


def _read_raw_table(
    reference: DataSourceReference, path: Path, *, preserve_cells: bool = False, read_path: Path | None = None,
) -> _RawTable:
    actual = read_path if read_path is not None else resolve_source_path(path, expected_sha256=reference.sha256)
    options: tuple[object, ...] = ("mapping_cells", reference.sheet, reference.delimiter, reference.decimal,
               preserve_cells or reference.data_start_row is not None)
    if path.suffix.casefold() in {".xlsx", ".xls", ".xlsm"}:
        options = ("mapping_excel", reference.sheet if reference.sheet is not None else 0)
    raw = read_table_once(path, options,
        lambda: _read_original_cells(reference, actual, preserve_cells=preserve_cells),
        expected_sha256=reference.sha256, content_only=True, read_path=actual)
    if raw.empty:
        raise pd.errors.EmptyDataError(f"Data mapping source is empty: {reference.relative_path}")
    # Never collapse empty interior columns: selections use original cell indices.
    for coordinate, expected in reference.cell_evidence.items():
        row, column = (int(part) for part in coordinate.split(","))
        if row >= raw.shape[0] or column >= raw.shape[1]:
            raise ValueError(f"Metadata cell {coordinate} is outside the source.")
        value = raw.iat[row, column]
        cell = "" if value is None or pd.isna(value) else str(value)
        if cell != expected:
            raise ValueError(f"Metadata cell {coordinate} changed.")
    header_row = reference.header_row
    if header_row is None:
        headers = tuple(f"column_{index}" for index in range(raw.shape[1]))
        frame = raw.reset_index(drop=True)
    else:
        if header_row >= raw.shape[0]:
            raise ValueError(
                f"header_row is outside {reference.relative_path}: {header_row}"
            )
        headers = tuple(
            _cell_text(value) or f"column_{index}"
            for index, value in enumerate(raw.iloc[header_row].tolist())
        )
        frame = raw.iloc[header_row + 1 :].reset_index(drop=True)
    if reference.data_start_row is not None:
        end = reference.data_end_row if reference.data_end_row is not None else len(raw)
        if end > len(raw) or reference.data_start_row >= end:
            raise ValueError("Selected data rows are outside the source.")
        frame = raw.iloc[reference.data_start_row:end].reset_index(drop=True)
    if not preserve_cells:
        selected = frame
        frame = read_table_once(path,
            ("mapping_missing", *options, header_row, reference.data_start_row, reference.data_end_row),
            lambda: selected.map(_normalize_missing), expected_sha256=reference.sha256, content_only=True, read_path=actual)
    return _RawTable(
        source=reference,
        path=path,
        headers=headers,
        frame=frame,
    )


def _column_mappings_for_source(
    proposal: DataMappingProposal,
    source_id: str,
) -> tuple[DataColumnMapping, ...]:
    return tuple(
        mapping for mapping in proposal.columns if mapping.source_id == source_id
    )


def _map_columns(
    raw: _RawTable,
    mappings: tuple[DataColumnMapping, ...],
) -> pd.DataFrame:
    selected: dict[str, pd.Series] = {}
    for mapping in mappings:
        if mapping.source_column_index >= raw.frame.shape[1]:
            raise ValueError(
                f"{raw.source.source_id} column index "
                f"{mapping.source_column_index} is outside the source table."
            )
        actual_header = raw.headers[mapping.source_column_index]
        if (
            mapping.expected_header is not None
            and actual_header != mapping.expected_header
        ):
            raise ValueError(
                f"{raw.source.source_id} column {mapping.source_column_index} "
                f"header changed: expected {mapping.expected_header!r}, "
                f"found {actual_header!r}."
            )
        series = raw.frame.iloc[:, mapping.source_column_index].copy()
        if raw.source.decimal == "," and mapping.role in _NUMERIC_COLUMN_ROLES:
            series = series.map(_normalize_decimal_comma)
        if mapping.required and series.notna().sum() == 0:
            raise ValueError(
                f"Required mapped column {mapping.output_column!r} contains no values."
            )
        selected[mapping.output_column] = series
    return pd.DataFrame(selected)


def _require_columns(
    frame: pd.DataFrame,
    columns: list[str] | tuple[str, ...],
    *,
    operation: str,
) -> None:
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise ValueError(
            f"{operation} references unknown columns: {', '.join(missing)}"
        )


def _numeric_series(
    frame: pd.DataFrame,
    column: str,
    *,
    operation: str,
    numeric_contract: MappingNumericContract = MAPPING_NUMERIC_V3,
) -> pd.Series:
    _require_columns(frame, [column], operation=operation)
    source = frame[column]
    numeric = _coerce_mapping_numeric(source, numeric_contract=numeric_contract)
    invalid = source.notna() & numeric.isna()
    if invalid.any():
        rows = [int(index) for index in source.index[invalid].tolist()[:8]]
        raise MappingNumericRejected(
            f"{operation} found non-numeric values in {column!r} at rows {rows}."
        )
    return numeric.astype(float)


def _deterministic_sort_key(series: pd.Series, *, numeric_contract: MappingNumericContract = MAPPING_NUMERIC_V3) -> pd.Series:
    numeric = _coerce_mapping_numeric(series, numeric_contract=numeric_contract, legacy_pandas=True)
    invalid = series.notna() & numeric.isna()
    return series if invalid.any() else numeric


def _condition_mask(frame: pd.DataFrame, condition: dict[str, Any], *,
                    numeric_contract: MappingNumericContract = MAPPING_NUMERIC_V3) -> pd.Series:
    column = str(condition["column"])
    _require_columns(frame, [column], operation="exclude where")
    operator = str(condition["operator"])
    series = frame[column]
    if operator == "is_missing":
        return series.isna()
    if operator == "not_missing":
        return series.notna()
    value = condition["value"]
    if operator == "eq":
        return cast(pd.Series, series == value)
    if operator == "ne":
        return cast(pd.Series, series != value)
    if operator == "in":
        return series.isin(value)
    if operator == "not_in":
        return ~series.isin(value)
    numeric = _numeric_series(frame, column, operation=f"exclude {operator}", numeric_contract=numeric_contract)
    scalar = float(value)
    if operator == "lt":
        return numeric < scalar
    if operator == "lte":
        return numeric <= scalar
    if operator == "gt":
        return numeric > scalar
    if operator == "gte":
        return numeric >= scalar
    raise ValueError(f"Unsupported exclusion operator: {operator}")
