"""Journal scientific executor outcomes before native compilation or publication."""

from copy import deepcopy
from pathlib import Path
from typing import Any

from sciplot_core.plot_document import seal_document
from sciplot_core.plot_document.prepared_tts import PREPARED_TTS_RULE
from sciplot_core.plot_document.replicates import CATEGORICAL_OUTPUT_PREFIX, VALUES_RULE
from sciplot_core.plot_transforms import ExternalExecutor, resolve_transforms
from sciplot_core.plot_transforms.graph import dependency_graph

from .content_store import intern_document, resolve_document_content
from sciplot_core.project_lifecycle.errors import EngineError
from .managed_sources import load_sources
from .managed_state import require_inputs, scientific_binding
from .storage import digest, persist, read, write
from sciplot_core.project_lifecycle.context import exists


def resolve_science(root: Path, document: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    document = resolve_document_content(root, document)
    require_inputs(document)
    marker = document["scientific"]["provenance"]["managed"]
    from sciplot_core.plot_document.flexural import EVIDENCE as FLEXURAL_EVIDENCE, RULE as FLEXURAL

    if marker["rule_id"] == FLEXURAL and FLEXURAL in document["scientific"]["provenance"]["binding"]:
        from sciplot_core.workflow.flexural_archive_figures import resolve_flexural_science

        datasets, proof = resolve_flexural_science(document)
        document["scientific"]["provenance"].update(datasets=datasets, transform_execution=[], **{FLEXURAL_EVIDENCE: proof})
        canonical = intern_document(root, seal_document(document))
        return canonical, {"executed": [], "reused": [], "graph": dependency_graph(canonical, datasets)}
    if marker["rule_id"] in CATEGORICAL_OUTPUT_PREFIX:
        from .categorical_replicates import resolve_document_replicates
        from .categorical_values import resolve_document_values

        science = document["scientific"]
        given = marker["rule_id"] == VALUES_RULE
        datasets, evidence, _ = (resolve_document_values if given else resolve_document_replicates)(science)
        science["provenance"].update(datasets=datasets, transform_execution=[],
            **{("categorical_value_evidence" if given else "replicate_evidence"): evidence})
        canonical = intern_document(root, seal_document(document))
        return canonical, {"executed": [], "reused": [], "graph": dependency_graph(canonical, datasets)}
    from sciplot_core.plot_document.stress_relaxation import EVIDENCE, RULE as RELAXATION

    if marker["rule_id"] == RELAXATION:
        from sciplot_core.plot_ir import validate_managed
        from sciplot_core.plot_grammar.current_view import resolve_current_view
        from sciplot_core.plot_ir.figure_document import figure_spec, store_spec

        from .stress_relaxation_sources import resolve_stress_relaxation

        document = validate_managed(document)
        datasets, evidence = resolve_stress_relaxation(document)
        spec = figure_spec(document)
        clocks = {row["display_clock"] for row in evidence["analysis"]["series"]}
        if clocks != {"source_time_s"}:
            raise EngineError("stress_relaxation_clock_unsupported", "This measurement needs one admitted original display clock.")
        document["scientific"]["provenance"].update(datasets=datasets, transform_execution=[], **{EVIDENCE: evidence})
        canonical = intern_document(root, store_spec(document, resolve_current_view(spec, datasets)))
        return canonical, {"executed": [], "reused": [], "graph": dependency_graph(canonical, datasets)}
    if marker["rule_id"] == PREPARED_TTS_RULE:
        from sciplot_core.plot_ir import validate_managed

        from .prepared_tts_sources import resolve_prepared_tts

        document = validate_managed(document)
        datasets, trace = resolve_prepared_tts(document)
        document["scientific"]["provenance"].update(datasets=datasets, prepared_tts_trace=trace, transform_execution=[])
        canonical = intern_document(root, seal_document(document))
        return canonical, {"executed": [], "reused": [], "graph": dependency_graph(canonical, datasets)}
    registry = {name: ExternalExecutor.from_dict(value) for name, value in marker.get("executors", {}).items()}
    cache_root = root / "transform-cache"

    def read_cached_result(key: str) -> dict[str, Any] | None:
        path = cache_root / (key + ".result.json")
        if not exists(path):
            return None
        record = read(path)
        dataset = record.get("dataset")
        if record.get("key") != key or not isinstance(dataset, dict) or record.get("sha256") != digest(dataset):
            raise EngineError("managed_transform_cache_corrupt", "Persisted scientific output no longer matches its content identity.")
        return dataset

    def before_execute(node: dict[str, Any], key: str) -> None:
        # An external process may have finished before its response was durably
        # adopted. No implicit second invocation is safe in that uncertain window.
        path = cache_root / (key + ".started.json")
        if node["kind"] == "external" and exists(path):
            raise EngineError("external_transform_outcome_unknown", "A prior fixed executor invocation has no durable result; inspect it before a new scientific request.",
                              action="inspect_external_executor", evidence=str(path))
        write(path, {"key": key, "node": node, "status": "started"})

    def on_result(key: str, dataset: dict[str, Any]) -> None:
        path = cache_root / (key + ".result.json")
        record = {"key": key, "dataset": dataset, "sha256": digest(dataset), "status": "complete"}
        if exists(path) and read(path) != record:
            raise EngineError("managed_transform_nondeterministic", "A deterministic executor returned different output for the same sealed request.")
        write(path, record)

    from sciplot_core.host_grants import execution_context

    with execution_context(document["scientific"]["data_sources"]):
        result = resolve_transforms(document, load_sources(document, marker["rule_id"]), read_cached_result=read_cached_result,
                                    external_executors=registry, before_execute=before_execute, on_result=on_result)
    from sciplot_core.plot_grammar.current_view import is_current_view, resolve_current_view
    from sciplot_core.plot_ir.figure_document import figure_spec, is_figure, store_spec

    resolved = result["document"]
    if is_figure(resolved) and is_current_view(figure_spec(resolved)):
        resolved = store_spec(resolved, resolve_current_view(figure_spec(resolved), result["datasets"]))
    require_inputs(resolved)
    canonical = intern_document(root, resolved)
    return canonical, {
        "executed": result["executed"], "reused": result["reused"],
        "graph": dependency_graph(canonical, result["datasets"])}


def resolve_transaction(root: Path, tx: dict[str, Any]) -> None:
    resolved, evidence = resolve_science(root, tx["document"])
    tx["document"] = resolved
    tx["binding"] = scientific_binding(tx["binding"], resolved)
    tx["resolution"] = evidence
    tx["phase"] = "planned"
    persist(root, tx)


def resolved_metadata(document: dict[str, Any], *, rule_id: str,
                      executors: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(document)
    marker = result["scientific"]["provenance"]["managed"]
    marker.update({"rule_id": rule_id, "executors": deepcopy(executors)})
    used = {node["executor"]["id"] for node in result["scientific"]["transforms"] if node["kind"] == "external"}
    if set(executors) != used:
        raise EngineError("managed_executor_membership", "Register exactly the fixed executors used by this plot's transform closure.")
    for identifier, value in executors.items():
        executor = ExternalExecutor.from_dict(value)
        if executor.descriptor(identifier) != value["identity"]:
            raise EngineError("managed_executor_identity", "Executor resource keys must match their declared stable identity.")
    return seal_document(result)
