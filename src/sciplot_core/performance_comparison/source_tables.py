"""Resolve, read, and identify performance-comparison tables."""

from __future__ import annotations

from io import StringIO
from pathlib import Path
from typing import Any
import pandas as pd
from sciplot_core.foundation.text_files import decode_text
from sciplot_core.source_tables.parsing import require_header_width
from sciplot_core.performance_comparison.models import (
    PerformanceComparisonError,
)

from sciplot_core.performance_comparison.source_values import (
    _HEADER_ALIASES,
    _REQUIRED_COLUMNS,
    _numeric_missing_tokens,
    _token,
)


def _resolve_source(source: Path, *, allow_missing_unit: bool = False) -> Path:
    resolved = source.expanduser().resolve()
    if resolved.is_file():
        return resolved
    if not resolved.is_dir():
        raise FileNotFoundError(f"Performance comparison source not found: {resolved}")
    candidates = [
        path
        for path in sorted(resolved.rglob("*"))
        if path.is_file()
        and path.suffix.casefold() in {".csv", ".tsv", ".txt", ".xlsx", ".xls"}
    ]
    matching = [
        path
        for path in candidates
        if _source_has_required_headers(path, allow_missing_unit=allow_missing_unit)
    ]
    if len(matching) != 1:
        raise PerformanceComparisonError(
            "performance_source_ambiguous",
            "Performance comparison directories need exactly one tidy table "
            f"with the required headers; found {len(matching)}.",
        )
    return matching[0]


def _literal_identity_options(columns: list[object]) -> dict[str, Any]:
    # Keep historical Value inference. Only literal scientific identifiers
    # opt out of pandas' coercion and its treatment of named missing tokens.
    protected = {column for column in columns if any(
        _token(column) in _HEADER_ALIASES[field] for field in ("material", "metric", "unit")
    )}
    missing = sorted(_numeric_missing_tokens())
    return {"dtype": dict.fromkeys(protected, str), "keep_default_na": False,
            "na_values": {column: ([""] if column in protected else missing) for column in columns}}


def _text_source(path: Path) -> tuple[str, str | None]:
    text = decode_text(path)
    tab_count = text.count("\t")
    comma_count = text.count(",")
    separator: str | None
    if path.suffix.casefold() == ".tsv" or tab_count > comma_count:
        separator = "\t"
    elif path.suffix.casefold() == ".csv" or comma_count:
        separator = ","
    else:
        separator = None
    return text, separator


def _header_cells(frame: pd.DataFrame) -> list[object]:
    return frame.iloc[0].tolist() if len(frame.index) else []


def _text_header(text: str, separator: str | None, *, skip_blank_lines: bool = True) -> list[object]:
    return _header_cells(pd.read_csv(StringIO(text), sep=separator, engine="python", header=None,
                                    nrows=1, dtype=object, keep_default_na=False, skip_blank_lines=skip_blank_lines))


def _read_text_table(path: Path, *, exact_numeric: bool = False, literal_identity: bool = False) -> pd.DataFrame:
    text, separator = _text_source(path)
    require_header_width(text, separator)
    headers = _text_header(text, separator, skip_blank_lines=not exact_numeric)
    # pandas mangles a second exact same-column header before analysis sees it.
    _canonical_header_map(headers)
    if exact_numeric:
        return pd.read_csv(
            StringIO(text),
            sep=separator,
            engine="python",
            dtype=object,
            skip_blank_lines=False,
            keep_default_na=False,
        )
    options = _literal_identity_options(headers) if literal_identity else {}
    return _single_frame(pd.read_csv(StringIO(text), sep=separator, engine="python", **options))


def _single_frame(result: object) -> pd.DataFrame:
    """These reads select one whole table, without sheet maps, chunks or iterators."""
    if not isinstance(result, pd.DataFrame):
        raise TypeError("The selected performance table did not produce one data frame.")
    return result


def _read_source_frame(
    path: Path, *, exact_numeric: bool = False, allow_missing_unit: bool = False,
    literal_identity: bool = False,
) -> pd.DataFrame:
    if path.suffix.casefold() not in {".xlsx", ".xls"}:
        return _read_text_table(path, exact_numeric=exact_numeric, literal_identity=literal_identity)
    with pd.ExcelFile(path) as workbook:
        headers = {
            name: _header_cells(frame) for name, frame in pd.read_excel(
                workbook, sheet_name=None, header=None, nrows=1, dtype=object, keep_default_na=False,
            ).items()
        }
        matching = [name for name, columns in headers.items()
                    if _has_required_header_roles(columns, allow_missing_unit=allow_missing_unit)]
        if len(matching) != 1:
            raise PerformanceComparisonError(
                "performance_workbook_sheet_ambiguous",
                "Performance comparison workbooks need exactly one sheet with "
                f"the required headers; found {len(matching)}.",
            )
        sheet = matching[0]
        _canonical_header_map(headers[sheet])
        options: dict[str, Any] = {"dtype": object, "keep_default_na": False} if exact_numeric else (
            _literal_identity_options(headers[sheet]) if literal_identity else {}
        )
        return _single_frame(pd.read_excel(workbook, sheet_name=sheet, **options))


def _canonical_header_map(columns: Any) -> dict[str, object]:
    resolved: dict[str, object] = {}
    for column in columns:
        token = _token(column)
        matches = [
            field for field, aliases in _HEADER_ALIASES.items() if token in aliases
        ]
        if len(matches) > 1:
            raise PerformanceComparisonError(
                "performance_header_ambiguous",
                f"Column {column!r} matches multiple performance fields: {matches}.",
            )
        if not matches:
            continue
        field = matches[0]
        if field in resolved:
            raise PerformanceComparisonError(
                "performance_header_duplicate",
                f"Multiple columns map to the performance field {field!r}.",
            )
        resolved[field] = column
    return resolved


def has_performance_headers(
    columns: Any, *, allow_missing_unit: bool = False
) -> bool:
    try:
        required = (
            _REQUIRED_COLUMNS - {"unit"} if allow_missing_unit else _REQUIRED_COLUMNS
        )
        return required <= set(_canonical_header_map(columns))
    except PerformanceComparisonError:
        return False


def _has_required_header_roles(columns: Any, *, allow_missing_unit: bool) -> bool:
    tokens = {_token(column) for column in columns}
    required = _REQUIRED_COLUMNS - {"unit"} if allow_missing_unit else _REQUIRED_COLUMNS
    return all(not tokens.isdisjoint(_HEADER_ALIASES[field]) for field in required)


def has_performance_table_shape(columns: Any) -> bool:
    """Identify long-table input without claiming its headers or units are valid."""
    return _has_required_header_roles(columns, allow_missing_unit=True)


def _source_has_required_headers(
    path: Path, *, allow_missing_unit: bool = False
) -> bool:
    try:
        if path.suffix.casefold() in {".xlsx", ".xls"}:
            sheets = pd.read_excel(path, sheet_name=None, header=None, nrows=1, dtype=object, keep_default_na=False)
            return sum(_has_required_header_roles(_header_cells(frame), allow_missing_unit=allow_missing_unit)
                       for frame in sheets.values()) == 1
        text, separator = _text_source(path)
        return _has_required_header_roles(_text_header(text, separator), allow_missing_unit=allow_missing_unit)
    except Exception:
        return False


def is_performance_comparison_source(source: str | Path) -> bool:
    """Return whether a path has the explicit tidy comparison header contract."""

    path = Path(source).expanduser()
    if path.is_file():
        return _source_has_required_headers(path)
    if not path.is_dir():
        return False
    matches = [
        item
        for item in sorted(path.rglob("*"))
        if item.is_file()
        and item.suffix.casefold() in {".csv", ".tsv", ".txt", ".xlsx", ".xls"}
        and _source_has_required_headers(item)
    ]
    return len(matches) == 1
