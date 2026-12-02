"""Original table catalogs, cells and byte-bound observation snapshots.

Catalog membership is physical source fact. A declared observation scope limits
cell reads, without changing original table ordinals or scientific row domains.
"""

from pathlib import Path

from sciplot_core.foundation.source_locations import resolve_source_path
from typing import Any

import pandas as pd

from sciplot_core.data_mapping.raw_tables import _original_text, _read_raw_table
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.source_errors import SourceVersionMismatch
from sciplot_core.mapping_contract import DataSourceReference
from sciplot_core.source_tables.raw_readers import read_sheet_names


def read_original_table(source: Path, sheet: str | None, digest: str, *, read_path: Path | None = None) -> pd.DataFrame:
    """Read original cells; callers retain source-snapshot and digest validation."""
    return _read_raw_table(DataSourceReference(
        "source", source.name, digest, sheet=sheet, header_row=None,
    ), source, preserve_cells=True, read_path=read_path).frame


def original_rows(frame: pd.DataFrame, indices: list[int]) -> list[dict[str, Any]]:
    return [{"row_index": row, "cells": [_original_text(value) for value in frame.iloc[row]]}
            for row in sorted(set(indices)) if 0 <= row < len(frame)]


def source_table_catalog(source: Path, *, expected_sha256: str | None = None,
                         read_path: Path | None = None) -> dict[str, Any] | None:
    """List every physical table without reading its measurement cells."""
    observed = _source_table_catalog(source, expected_sha256, read_path=read_path)
    return observed[0] if observed is not None else None


def _source_table_catalog(source: Path, expected_sha256: str | None, *,
                          read_path: Path | None = None) -> tuple[dict[str, Any], Path] | None:
    if read_path is None:
        source = source.expanduser().resolve()
    suffix = source.suffix.casefold()
    if suffix not in {".csv", ".tsv", ".xlsx", ".xls", ".xlsm"}:
        return None
    actual = read_path if read_path is not None else resolve_source_path(source, expected_sha256=expected_sha256)
    if not actual.is_file():
        return None
    before = file_sha256(actual)
    if expected_sha256 is not None and before != expected_sha256:
        raise SourceVersionMismatch(str(source), expected_sha256, before,
                                    "The original table changed from its exact declared byte version.")
    sheets: list[str | None] = [None]
    if suffix in {".xlsx", ".xls", ".xlsm"}:
        sheets = list(read_sheet_names(source, expected_sha256=before, read_path=actual))
    if file_sha256(actual) != before:
        raise ValueError("Table-choice source changed while reading.")
    return {"source": str(source), "file_sha256": before,
            "tables": [{"table_id": f"table:{index}", "sheet": sheet} for index, sheet in enumerate(sheets)]}, actual


def source_table_snapshot(source: Path, *, rule_id: str | None = None,
                          sheets: list[str | None] | None = None, expected_sha256: str | None = None,
                          read_path: Path | None = None) -> dict[str, Any] | None:
    """Observe declared sheets; keep an explicitly admitted source's literal."""
    observed = _source_table_catalog(source, expected_sha256, read_path=read_path)
    if observed is None:
        return None
    return observed_table_snapshot(observed, rule_id=rule_id, sheets=sheets)


def observed_table_snapshot(observed: tuple[dict[str, Any], Path], *, rule_id: str | None,
                            sheets: list[str | None] | None) -> dict[str, Any]:
    catalog, read_path = observed
    source = Path(catalog["source"])
    before = catalog["file_sha256"]
    if sheets is not None and (not sheets or any(sheet not in [item["sheet"] for item in catalog["tables"]] for sheet in sheets)):
        raise ValueError("Select exact original worksheet names (null for CSV/TSV); observation scope must be nonempty.")
    tables: list[dict[str, Any]] = []
    for item in catalog["tables"]:
        sheet = item["sheet"]
        if sheets is not None and sheet not in sheets:
            continue
        try:
            frame = read_original_table(source, sheet, before, read_path=read_path)
        except pd.errors.EmptyDataError:
            table = {"sheet": sheet, "row_count": 0, "column_count": 0, "rows": []}
        else:
            table = {"sheet": sheet, "row_count": len(frame), "column_count": frame.shape[1],
                     "rows": original_rows(frame.iloc[:, :64], list(range(min(32, len(frame))))),
                     "preview_truncated": len(frame) > 32 or frame.shape[1] > 64}
        if sheets is not None:
            table["table_id"] = item["table_id"]
        tables.append(table)
    if file_sha256(read_path) != before:
        raise ValueError("Table-choice source changed while reading.")
    return {"kind": "sciplot_table_choice", "version": 1, "source": str(source),
            "file_sha256": before, "rule_id": rule_id, "tables": tables,
            **({"catalog": catalog["tables"], "observed_sheets": [table["sheet"] for table in tables]} if sheets is not None else {}),
            "indices": "zero_based; data_end_row is exclusive"}


def table_position(table: dict[str, Any], fallback: int) -> int:
    """Recover an observed table's original ordinal, including scoped views."""
    return int(table["table_id"].removeprefix("table:")) if "table_id" in table else fallback
