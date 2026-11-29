"""Preserve explicit impact metric identity across source and mapping choices."""

from __future__ import annotations

import re

from sciplot_core.foundation.text_values import token as _token
from sciplot_core.semantic_sources.impact_units import _canonical_impact_unit, _impact_unit_candidate_from_header
from sciplot_core.semantic_sources.models import _ImpactDataValidationError


class ImpactConditionConflict(_ImpactDataValidationError):
    """A proposed sample group includes differently declared original metrics."""


def impact_metric_identity(header: str) -> str:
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
    if impact_metric_identity(previous_header) != impact_metric_identity(header):
        raise ImpactConditionConflict(
            f"Impact table {table!r}, sample {sample!r}: original columns "
            f"{previous_column + 1} ({previous_header!r}) and {column + 1} ({header!r}) "
            "declare different metrics or conditions. Select compatible original "
            "replicate columns separately; no values were pooled."
        )
