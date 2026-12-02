"""Choose the existing extended evidence row projection for one saved figure."""

from collections.abc import Iterator
from typing import Any

from .archive_flexural_rows import FLEXURAL_FIELDS, figure_flexural_rows, flexural_source_role as flexural_source_role
from .archive_frequency_rows import FREQUENCY_FIELDS, figure_frequency_rows, frequency_source_metric as frequency_source_metric


def selected_figure_evidence(session: Any, owner: Any, document: dict[str, Any], spec: dict[str, Any],
                             layers: list[dict[str, Any]]) -> tuple[tuple[str, ...], Iterator[dict[str, Any]]] | None:
    """One row format for each proven exact selected figure family."""
    if flexural_source_role(document, spec, layers) is not None:
        return FLEXURAL_FIELDS, figure_flexural_rows(session, owner, document, layers)
    if (metric := frequency_source_metric(document, spec, layers)) is not None:
        return FREQUENCY_FIELDS, figure_frequency_rows(session, owner, document, layers, metric)
    return None
