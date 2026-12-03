"""Dispatch by the actual saved analysis, not by a user-invented rule name."""
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from .batch_publish import PreparedBatch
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
                       document: dict[str, Any], sealed_path: Path | None = None,
                       sealed_sha256: str | None = None) -> PreparedBatch:
    """Return scientific data for an in-project review without saving any member."""
    from sciplot_core.source_tables.read_session import table_read_session

    if (request.get("mode") != "plan" or "out" in request
            or request.get("plot_id") != document.get("plot_id")):
        raise EngineError("invalid_batch_request", "Review the exact saved recipe without an output path.")
    rule = document["scientific"]["provenance"]["managed"]["rule_id"]
    if (sealed_path is None) != (sealed_sha256 is None):
        raise ValueError("A sealed prospective original requires both its read path and digest.")
    with table_read_session(), owner.backend_scope(session.opened_generation):
        sealed = (owner._source.get().declaration_scope([{
            "path": request["source"], "actual": str(sealed_path), "sha256": sealed_sha256, "captured": None,
            **({"source_id": "raw:measurements"} if rule == "categorical_replicates" else {}),
        }]) if sealed_path is not None else nullcontext())
        with sealed:
            attached = (session, owner, document)
            if rule == "categorical_replicates":
                from .mechanical_batch import run_mechanical_batch

                prepared = run_mechanical_batch(path, request, attached=attached)
            elif rule == "rheology_frequency_sweep":
                from .frequency_batch import run_frequency_batch

                prepared = run_frequency_batch(path, request, attached=attached, sealed_path=sealed_path)
            else:
                raise EngineError("batch_analysis_unsupported", "Choose a saved replicate or measured-frequency recipe.")
            assert isinstance(prepared, PreparedBatch)
            if sealed_sha256 is not None and prepared.source_sha256 != sealed_sha256:
                raise EngineError("batch_plan_changed", "The staged original differs from the admitted source version.")
            return prepared
