"""Dispatch by the actual saved analysis, not by a user-invented rule name."""
from pathlib import Path
from typing import Any
from .errors import EngineError
from .project_file_summary import project_file_figure


def run_batch_data(path: Path, request: dict[str, Any]) -> dict[str, Any]:
    if not request.get("plot_id"):
        raise EngineError("batch_plot_required","Choose the exact original analysis by plot_id.")
    with project_file_figure(path,request["plot_id"],exact_plot_id=True) as (_, _, doc):
        rule=doc["scientific"]["provenance"]["managed"]["rule_id"]
    if rule=="categorical_replicates":
        from .mechanical_batch import run_mechanical_batch
        return run_mechanical_batch(path,request)
    if rule=="rheology_frequency_sweep":
        from .frequency_batch import run_frequency_batch
        return run_frequency_batch(path,request)
    raise EngineError("batch_analysis_unsupported","Choose an archived repeated-measurement or frequency-sweep figure.")


def prepare_batch_data(path: Path, request: dict[str, Any], *, session: Any, owner: Any,
                       document: dict[str, Any]):
    """Return scientific data for an in-project review without saving any member."""
    from .batch_publish import PreparedBatch
    from sciplot_core.source_tables.read_session import table_read_session

    if (request.get("mode") != "plan" or "out" in request
            or request.get("plot_id") != document.get("plot_id")):
        raise EngineError("invalid_batch_request", "Review the exact saved recipe without an output path.")
    rule = document["scientific"]["provenance"]["managed"]["rule_id"]
    with table_read_session():
        if rule == "categorical_replicates":
            from .mechanical_batch import run_mechanical_batch
            prepared = run_mechanical_batch(path, request, attached=(session, owner, document))
        elif rule == "rheology_frequency_sweep":
            from .frequency_batch import run_frequency_batch
            prepared = run_frequency_batch(path, request, attached=(session, owner, document))
        else:
            raise EngineError("batch_analysis_unsupported", "Choose a saved replicate or measured-frequency recipe.")
    assert isinstance(prepared, PreparedBatch)
    return prepared
