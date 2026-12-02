"""Resolve original explicit units for rheology interval columns and prepared TTS."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from sciplot_core.foundation.text_values import clean_text as _clean_text
from sciplot_core.materials_rules.unit_formatting import format_unit_label
from sciplot_core.semantic_sources.paired_curve_table_metadata import (
    explicit_header_unit as _explicit_header_unit,
    looks_like_unit as _looks_like_unit,
)
from sciplot_core.semantic_sources.table_scanning import _float


def _explicit_interval_units(
    raw: pd.DataFrame,
    *,
    source: Path,
    header_index: int,
    headers: list[str],
    columns: tuple[int, ...],
    expected_units: dict[int, str],
    stop: int,
    accepted_literals: dict[int, frozenset[str]] | None = None,
) -> dict[int, tuple[str, int]]:
    """Resolve one unambiguous explicit unit per selected interval column."""

    evidence: dict[int, list[tuple[str, int]]] = {column: [] for column in columns}
    for column in columns:
        header = headers[column]
        unit = _explicit_header_unit(header) or _terminal_wrapped_unit(header)
        if unit:
            evidence[column].append((unit, header_index))
    for row_index in range(header_index + 1, stop):
        values = [_clean_text(value) for value in raw.iloc[row_index].tolist()]
        numeric = [_float(raw.iat[row_index, column]) for column in columns]
        if any(value is not None for value in numeric):
            break
        for column in columns:
            literals = (accepted_literals or {}).get(column, frozenset())
            unit = values[column] if values[column] in literals else _whole_unit_cell(
                values[column], expected=expected_units[column]
            )
            if unit:
                evidence[column].append((unit, row_index))

    resolved: dict[int, tuple[str, int]] = {}
    for column in columns:
        declarations = {format_unit_label(unit): row for unit, row in evidence[column]}
        if len(declarations) != 1:
            state = "missing" if not declarations else "ambiguous"
            raise ValueError(
                f"Explicit rheology interval unit is {state} for {headers[column]} "
                f"in {source}."
            )
        unit, row_index = next(iter(declarations.items()))
        resolved[column] = (unit, row_index)
    return resolved


def _terminal_wrapped_unit(value: object) -> str:
    text = _clean_text(value)
    for left, right in (("[", "]"), ("(", ")")):
        if text.endswith(right) and left in text:
            candidate = text.rsplit(left, 1)[1][:-1].strip()
            if candidate and _float(candidate) is None:
                return candidate
    return ""


def _whole_unit_cell(value: object, *, expected: str) -> str:
    text = _clean_text(value)
    wrapped = _terminal_wrapped_unit(text)
    if wrapped and text in {f"[{wrapped}]", f"({wrapped})"}:
        return wrapped
    if _float(text) is None and (
        _looks_like_unit(text) or format_unit_label(text) == format_unit_label(expected)
    ):
        return text
    return ""


def _identity_interval_unit(
    declared: str, expected: str, *, header: str, source: Path
) -> str:
    required = format_unit_label(expected)
    if declared != required:
        raise ValueError(
            f"Unsupported rheology interval unit {declared!r} for {header} in {source}; "
            f"expected identity-equivalent {required!r}."
        )
    return required
