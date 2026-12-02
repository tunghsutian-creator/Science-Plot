"""Choose the existing extended evidence row projection for one saved figure."""

from collections.abc import Iterator
from typing import Any

from sciplot_core.plot_document.ftir_stack import ftir_stack_layers
from sciplot_core.project_lifecycle.project_file_curve_trace import read_ftir_stack_traces
from sciplot_core.project_lifecycle.project_file_replicate_evidence import replicate_source_targets as replicate_source_targets

from .archive_curve_rows import _curve_rows
from .archive_flexural_rows import FLEXURAL_FIELDS, figure_flexural_rows, flexural_source_role as flexural_source_role
from .archive_replicate_rows import REPLICATE_FIELDS, figure_replicate_rows
from .archive_frequency_rows import FREQUENCY_FIELDS, figure_frequency_rows, frequency_source_metric as frequency_source_metric


def figure_ftir_rows(session: Any, owner: Any, document: dict[str, Any], layers: list[dict[str, Any]], *,
                     displayed: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:
    for layer, trace in zip(layers, read_ftir_stack_traces(session, owner, document, layers, displayed=displayed), strict=True):
        stack = {"stack": trace["display_stack"]["policy"]}
        context = {"layer_id": layer["id"], "series_label": layer["label"]}
        for row in _curve_rows(trace, stack, False):
            if displayed is None:
                row["source_id"] = trace["coordinates"][row["quantity"]]["original"]["source_id"]
            yield {**context, **row}


def selected_figure_evidence(session: Any, owner: Any, document: dict[str, Any], spec: dict[str, Any],
                             layers: list[dict[str, Any]]) -> tuple[tuple[str, ...], Iterator[dict[str, Any]]] | None:
    """One row format for each proven exact selected figure family."""
    if ftir_stack_layers(document, spec):
        return ("presentation_hash", "source_id"), figure_ftir_rows(session, owner, document, layers)
    if replicate_source_targets(document, spec):
        return REPLICATE_FIELDS, figure_replicate_rows(session, owner, document, spec, layers, standalone=True)
    if flexural_source_role(document, spec, layers) is not None:
        return FLEXURAL_FIELDS, figure_flexural_rows(session, owner, document, layers)
    if (metric := frequency_source_metric(document, spec, layers)) is not None:
        return FREQUENCY_FIELDS, figure_frequency_rows(session, owner, document, layers, metric)
    return None
