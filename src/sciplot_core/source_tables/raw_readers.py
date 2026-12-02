"""Read supported spreadsheet and delimited files without assigning headers."""

from __future__ import annotations

from contextlib import closing
import csv
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any, cast
from zipfile import BadZipFile

import pandas as pd
from sciplot_core.foundation.text_decoding import decode_text_file
from sciplot_core.foundation.source_locations import resolve_source_path
from sciplot_core.source_tables.read_session import read_table_once


def _read_delimited(path: Path, **kwargs: Any) -> pd.DataFrame:
    kwargs.setdefault("skip_blank_lines", False)
    kwargs.setdefault("engine", "python")
    kwargs.setdefault("dtype", object)
    try:
        return cast(pd.DataFrame, pd.read_csv(StringIO(decode_text_file(path)), **kwargs))
    except (csv.Error, pd.errors.ParserError) as exc:
        raise ValueError(f"Failed to parse {path}") from exc


def _read_ragged_delimited(path: Path, *, delimiter: str) -> pd.DataFrame:
    rows = list(csv.reader(StringIO(decode_text_file(path)), delimiter=delimiter))
    width = max((len(row) for row in rows), default=0)
    padded = [row + [None] * (width - len(row)) for row in rows]
    return pd.DataFrame(padded)


def _read_csv(path: Path, *, preserve_na_tokens: bool) -> pd.DataFrame:
    """Read ordinary or ragged CSV without trusting one misleading prefix row.

    Instrument exports may prepend variable-width metadata before a regular
    comma-delimited measurement table.  ``sep=None`` can then infer a delimiter
    from the metadata and return the entire source as one text column without
    raising. Quote-aware ragged comma and tab parses are deterministic fallbacks
    when that happens; genuinely one-column CSV files remain one column.
    """

    try:
        inferred = _read_delimited(
            path,
            header=None,
            sep=None,
            engine="python",
            keep_default_na=not preserve_na_tokens,
        )
    except (ValueError, csv.Error):
        inferred = None
    if inferred is not None and inferred.shape[1] != 1:
        return inferred
    comma = _read_ragged_delimited(path, delimiter=",")
    tab = _read_ragged_delimited(path, delimiter="\t")
    ragged = max((comma, tab), key=lambda frame: frame.shape[1])
    if ragged.shape[1] > 1:
        return ragged
    return inferred if inferred is not None else ragged


def read_raw_table(
    path: str | Path,
    sheet_name: str | int = 0,
    *,
    preserve_na_tokens: bool = False,
) -> pd.DataFrame:
    """Read CSV/TSV/TXT/XLSX without assigning a header row."""

    table_path = resolve_source_path(path)
    return read_table_once(table_path, ("raw_table", sheet_name, preserve_na_tokens),
                           lambda: _read_table(table_path, sheet_name, preserve_na_tokens=preserve_na_tokens), content_only=True)


def read_sheet_names(path: Path, *, expected_sha256: str | None = None, read_path: Path | None = None) -> list[str]:
    """Reuse only byte-bound workbook structure within the active read session."""
    actual = read_path if read_path is not None else resolve_source_path(path, expected_sha256=expected_sha256)
    def read() -> pd.DataFrame:
        with pd.ExcelFile(actual) as workbook:
            return pd.DataFrame({"name": workbook.sheet_names})

    frame = read_table_once(path, ("workbook_sheet_names",), read, expected_sha256=expected_sha256,
                            content_only=True, read_path=actual)
    return [str(name) for name in frame["name"]]


def read_selected_xlsx_cells(
    path: Path, sheet: str, *, digest: str, read_path: Path,
    metadata_rows: tuple[int, ...], start: int, end: int, columns: tuple[int, ...],
) -> pd.DataFrame:
    """Exact typed cells at selected physical coordinates, not cached formula results.

    Use the toolkit's single worksheet stream with its styles and shared strings.
    The byte-bound table session shares just this small selected projection.
    """
    from openpyxl.reader.excel import ExcelReader  # type: ignore[import-untyped]
    from openpyxl.styles.stylesheet import apply_stylesheet  # type: ignore[import-untyped]
    from openpyxl.utils.exceptions import InvalidFileException  # type: ignore[import-untyped]
    from openpyxl.worksheet._reader import VALUE_TAG, WorkSheetParser  # type: ignore[import-untyped]
    from openpyxl.xml.constants import MAX_COLUMN, MAX_ROW  # type: ignore[import-untyped]

    if end > MAX_ROW or max(columns) >= MAX_COLUMN:
        raise ValueError("Select physical rows and columns within the XLSX worksheet.")

    # Adapt only this untyped third-party stream instance, never its global numeric parser.
    class LiteralObservationParser(WorkSheetParser):  # type: ignore[misc, no-any-unimported]
        def parse_cell(self, element: Any) -> dict[str, Any]:
            cell: dict[str, Any] = super().parse_cell(element)
            # openpyxl casts the common stored <v>-0</v> to int(0).
            # Only the actual negative numeric literal may retain its sign.
            if (cell["data_type"] == "n" and cell["value"] == 0
                    and (element.findtext(VALUE_TAG) or "").lstrip().startswith("-")):
                cell["value"] = -0.0
            return cell

    def load() -> pd.DataFrame:
        payload = read_path.read_bytes()
        if sha256(payload).hexdigest() != digest:
            raise ValueError("Original table changed while reading.")
        try:
            reader = ExcelReader(BytesIO(payload), read_only=True, data_only=False, keep_links=False)
            with closing(reader.archive):
                reader.read_manifest()
                reader.read_workbook()
                matches = [link for item, link in reader.parser.find_sheets() if item.name == sheet]
                if len(matches) != 1:
                    raise ValueError("Select one exact original XLSX worksheet name.")
                (link,) = matches
                if (not link.Type.endswith("/worksheet") or link.TargetMode == "External"
                        or reader.archive.namelist().count(link.target) != 1):
                    raise ValueError("Select one exact original XLSX worksheet, not a chart or external sheet.")
                reader.read_strings()
                apply_stylesheet(reader.archive, reader.wb)
                selected = _project_xlsx_stream(reader, link.target, LiteralObservationParser,
                                                metadata_rows, start, end, columns)
        except (BadZipFile, InvalidFileException, KeyError, SyntaxError, IndexError) as exc:
            raise ValueError("The original XLSX does not contain a readable worksheet.") from exc
        rows = [*metadata_rows, *range(start, end)]
        return pd.DataFrame([[selected.get((row, column)) for column in columns] for row in rows],
                            index=rows, columns=list(columns), dtype=object)

    return read_table_once(path, ("selected_xlsx_cells", sheet, metadata_rows, start, end, columns),
                           load, expected_sha256=digest, content_only=True, read_path=read_path)


def _project_xlsx_stream(reader: Any, target: str, parser_type: type[Any], metadata_rows: tuple[int, ...],
                         start: int, end: int, columns: tuple[int, ...]) -> dict[tuple[int, int], Any]:
    selected = {}
    with reader.archive.open(target) as stream:
        parser = parser_type(stream, reader.shared_strings, data_only=False, epoch=reader.wb.epoch,
                             date_formats=reader.wb._date_formats, timedelta_formats=reader.wb._timedelta_formats)
        for row_number, physical_cells in parser.parse():
            row = row_number - 1
            if row >= end:
                break
            if row not in metadata_rows and row < start:
                continue
            for cell in physical_cells:
                column = cell["column"] - 1
                if column not in columns:
                    continue
                value, kind = cell["value"], cell["data_type"]
                if kind in {"f", "e"}:
                    raise ValueError(f"Use a literal measured cell at original row {row}, column {column}; XLSX formulas and errors are not measured values.")
                if (kind in {"b", "d"} or row >= start and value is not None and type(value) not in {int, float}):
                    raise ValueError(f"Expected a literal numeric or blank XLSX cell at original row {row}, column {column}.")
                if (row, column) in selected or cell["row"] != row_number:
                    raise ValueError(f"Ambiguous XLSX physical cell at original row {row}, column {column}.")
                selected[row, column] = value
    return selected


def _read_table(table_path: Path, sheet_name: str | int, *, preserve_na_tokens: bool) -> pd.DataFrame:
    suffix = table_path.suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        return pd.read_excel(
            table_path,
            header=None,
            dtype=object,
            sheet_name=sheet_name,
            keep_default_na=not preserve_na_tokens,
        )
    if suffix in {".csv", ".txt"}:
        return _read_csv(table_path, preserve_na_tokens=preserve_na_tokens)
    if suffix == ".tsv":
        return _read_delimited(
            table_path,
            header=None,
            sep="\t",
            keep_default_na=not preserve_na_tokens,
        )
    raise ValueError(f"Unsupported file format: {suffix}")


__all__ = ["read_raw_table"]
