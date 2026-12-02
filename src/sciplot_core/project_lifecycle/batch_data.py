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
