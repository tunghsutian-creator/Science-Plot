"""Infer one numeric separator only from parser-selected scientific columns."""

from __future__ import annotations

import re
import math
import numbers
from collections.abc import Callable
from typing import Literal, cast

import pandas as pd

from sciplot_core.foundation.text_values import clean_text as _clean_text


SeparatorEvidence = Literal["point", "comma", "ambiguous", "malformed"]


class AmbiguousNumericGrouping(ValueError):
    """An otherwise valid grouped token needs selected decimal evidence."""

_NUMBER_TOKEN = re.compile(
    r"^[+-]?(?P<mantissa>(?:\d+(?:[.,]\d+)*|[.,]\d+))"
    r"(?:[Ee][+-]?\d+)?$"
)


def parse_numeric_cell(value: object, *, decimal_comma: bool = False) -> float | None:
    if type(value) is float:
        return None if math.isnan(value) else value
    text = (
        _clean_text(value).replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    )
    if not text:
        return None
    if decimal_comma:
        if "," in text and "." in text:
            text = text.replace(".", "")
        text = text.replace(",", ".")
    else:
        text = text.replace(",", "")
    try:
        return float(text)
    except ValueError:
        return None



def selected_columns_use_decimal_comma(
    raw: pd.DataFrame,
    *,
    start_row: int,
    columns: tuple[int, ...],
) -> bool:
    """Resolve selected numeric lexemes without point-count voting."""

    return selected_rows_use_decimal_comma(
        raw,
        rows=range(start_row, raw.shape[0]),
        columns=columns,
    )


def selected_rows_use_decimal_comma(
    raw: pd.DataFrame,
    *,
    rows: range | list[int] | tuple[int, ...],
    columns: tuple[int, ...],
) -> bool:
    """Resolve numeric lexemes from one parser-selected row scope only."""

    evidence: set[str] = set()
    ambiguous = False
    selected_columns = tuple(dict.fromkeys(columns))
    cells = raw.to_numpy(dtype=object, copy=False)
    for row_index in rows:
        for column in selected_columns:
            kind = _separator_evidence(cells[row_index, column])
            if kind in {"point", "comma"}:
                evidence.add(kind)
            elif kind == "ambiguous":
                ambiguous = True
            elif kind == "malformed":
                raise ValueError(
                    "Selected scientific numeric columns contain malformed "
                    "separator grouping."
                )
    if len(evidence) > 1:
        raise ValueError(
            "Selected scientific numeric columns mix point-decimal and "
            "comma-decimal values."
        )
    if ambiguous and not evidence:
        raise AmbiguousNumericGrouping(
            "Selected scientific numeric columns contain ambiguous "
            "`12,345`-shaped values without decimal-separator evidence."
        )
    return evidence == {"comma"}


def column_decimal_comma(
    raw: pd.DataFrame, *, rows: range, column: int, selected_columns: tuple[int, ...] = (),
) -> tuple[bool, bool]:
    """Return the convention and whether a selected companion supplied evidence.

    Do not change a column that already decides its own convention, and do not
    rescue a selected column with internally mixed or malformed evidence.
    """
    try:
        return selected_rows_use_decimal_comma(raw, rows=rows, columns=(column,)), False
    except AmbiguousNumericGrouping:
        if column not in selected_columns or len(set(selected_columns)) < 2:
            raise
        return selected_rows_use_decimal_comma(raw, rows=rows, columns=selected_columns), True


def numeric_cell_syntax(value: object) -> Literal[
    "empty", "numeric_candidate", "nonfinite", "nonnumeric"
]:
    """Classify numeric syntax without choosing point or comma locale."""

    if not isinstance(value, bool) and isinstance(value, numbers.Real):
        return "numeric_candidate" if math.isfinite(float(value)) else "nonfinite"
    if not isinstance(value, str):
        return "empty" if cast(Callable[[object], object], pd.isna)(value) else "nonnumeric"
    compact = (
        value.strip()
        .replace("\u00a0", "")
        .replace("\u202f", "")
        .replace(" ", "")
    )
    if not compact:
        return "empty"
    if _NUMBER_TOKEN.fullmatch(compact) is not None:
        return "numeric_candidate"
    try:
        parsed = float(compact)
    except ValueError:
        return "nonnumeric"
    return "numeric_candidate" if math.isfinite(parsed) else "nonfinite"


def _separator_evidence(value: object) -> SeparatorEvidence | None:
    if not isinstance(value, str):
        return None
    compact = (
        value.strip()
        .replace("\u00a0", "")
        .replace("\u202f", "")
        .replace(" ", "")
    )
    match = _NUMBER_TOKEN.fullmatch(compact)
    if match is None:
        return None
    mantissa = match.group("mantissa")
    if "," in mantissa and "." in mantissa:
        decimal, group = (",", ".") if mantissa.rfind(",") > mantissa.rfind(".") else (".", ",")
        whole, _fractional = mantissa.rsplit(decimal, 1)
        groups = whole.split(group)
        if decimal in whole or not 1 <= len(groups[0]) <= 3 or any(len(part) != 3 for part in groups[1:]):
            return "malformed"
        return "comma" if decimal == "," else "point"
    if "," not in mantissa:
        return "malformed" if mantissa.count(".") > 1 else (
            "point" if "." in mantissa else None
        )
    groups = mantissa.split(",")
    if len(groups) > 2:
        return "point" if 1 <= len(groups[0]) <= 3 and all(len(group) == 3 for group in groups[1:]) else "malformed"
    integer, fractional = groups
    if len(fractional) == 3 and 1 <= len(integer) <= 3 and integer.lstrip("0"):
        return "ambiguous"
    return "comma"


__all__ = [
    "parse_numeric_cell",
    "numeric_cell_syntax",
    "selected_columns_use_decimal_comma",
    "selected_rows_use_decimal_comma",
]
