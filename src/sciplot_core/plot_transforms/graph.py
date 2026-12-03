"""Per-source and per-transform dependencies, without renderer metadata."""

from typing import Any

from sciplot_core.plot_document.dependency import validate_dependency_graph
from sciplot_core.plot_document.prepared_tts import prepared_tts_reference
from sciplot_core.plot_document.replicates import RULE, VALUES_RULE
from sciplot_core.plot_document.stress_relaxation import RULE as RELAXATION, dataset_id

from .datasets import dataset_hash
from .schema import ordered_nodes


def dependency_graph(document: dict[str, Any], datasets: dict[str, dict[str, Any]]) -> dict[str, Any]:
    sources = document["scientific"]["data_sources"]
    owners = {source["source_id"]: "source:" + source["source_id"] for source in sources}
    prepared = prepared_tts_reference(document["scientific"]["provenance"].get("binding", {}))
    provenance = document["scientific"]["provenance"].get("binding", {})
    from sciplot_core.plot_document.measured_comparison import RULE as COMPARISON

    if COMPARISON in provenance:
        nodes = [{"id": owners[s["source_id"]], "kind": "source", "dependencies": [],
                  "parameters": {"table_selection": s["table_selection"]}, "version": "original-bytes-1",
                  "content_hash": s["sha256"]} for s in sources]
        for name, dataset in datasets.items():
            dependencies = [owners[s["source_id"]] for s in dataset["provenance"]["sources"]]
            owners[name] = "comparison:" + name
            nodes.append({"id": owners[name], "kind": "transform", "dependencies": dependencies,
                          "parameters": {"operation": provenance[COMPARISON]["kind"]},
                          "version": "paired-measurements-1", "content_hash": dataset_hash(dataset)})
    elif RULE in provenance or VALUES_RULE in provenance:
        measured = VALUES_RULE in provenance
        source, = sources
        raw = owners[source["source_id"]]
        nodes = [{"id": raw, "kind": "source", "dependencies": [], "parameters": {"table_selection": source["table_selection"]},
                  "version": "original-bytes-1", "content_hash": source["sha256"]}]
        for name, dataset in datasets.items():
            owners[name] = ("supplied:" if measured else "summary:") + name
            nodes.append({"id": owners[name], "kind": "transform", "dependencies": [raw],
                          "parameters": {"operation": "read_original_categorical_values" if measured else "arithmetic_mean_sample_sd_ddof_1"},
                          "version": "categorical-values-1" if measured else "categorical-replicates-1", "content_hash": dataset_hash(dataset)})
    elif RELAXATION in provenance:
        source, = sources
        raw = owners[source["source_id"]]
        nodes = [{"id": raw, "kind": "source", "dependencies": [], "parameters": {},
                  "version": "original-bytes-1", "content_hash": source["sha256"]}]
        spec = provenance[RELAXATION]
        for item in spec["series"]:
            name = dataset_id(item["index"])
            owners[name] = "relaxation:" + name
            nodes.append({"id": owners[name], "kind": "transform", "dependencies": [raw],
                          "parameters": {"series": item, "normalization": spec.get("normalization"), "display_scale": spec["xscale"]},
                          "version": "stress-relaxation-1", "content_hash": dataset_hash(datasets[name])})
    elif prepared is None:
        nodes = [{"id": owners[source["source_id"]], "kind": "source", "dependencies": [],
                  "parameters": {"source_sha256": source["sha256"], "table_selection": source["table_selection"]},
                  "version": "source-snapshot-1", "content_hash": dataset_hash(datasets[source["source_id"]])}
                 for source in sources]
    else:
        nodes = [{"id": owners[source["source_id"]], "kind": "source", "dependencies": [],
                  "parameters": {"source_sha256": source["sha256"]}, "version": "prepared-source-bytes-1",
                  "content_hash": source["sha256"]} for source in sources]
        for member in prepared["curves"].values():
            name = member["dataset_id"]
            owner = "prepared:" + name
            nodes.append({"id": owner, "kind": "transform",
                          "dependencies": [owners[prepared["plan_source_id"]], owners[member["original_source_id"]]],
                          "parameters": {"figure_id": prepared["figure_id"], "panel_id": member["panel_id"],
                                         "series_id": member["series_id"], "operation": "read_supplied_coordinates"},
                          "version": "prepared-tts-coordinates-1", "content_hash": dataset_hash(datasets[name])})
            owners[name] = owner
    for node in ordered_nodes(document["scientific"]["transforms"], list(owners)):
        identifier = "transform:" + node["id"]
        nodes.append({"id": identifier, "kind": "transform", "dependencies": [owners[name] for name in node["inputs"]],
                      "parameters": node, "version": "typed-transform-1", "content_hash": dataset_hash(datasets[node["output"]])})
        owners[node["output"]] = identifier
    mappings = []
    for identifier, mapping in document["scientific"]["mappings"].items():
        name = "mapping:" + identifier
        nodes.append({"id": name, "kind": "mapping", "dependencies": list(dict.fromkeys(owners[mapping[axis]["source_id"]] for axis in ("x", "y"))),
                      "parameters": mapping, "version": "xy-mapping-1"})
        mappings.append(name)
    compile_parameters = {"presentation_hash": document["presentation_hash"]}
    if "figure_spec" in document["scientific"]["provenance"]:
        compile_parameters["scientific_hash"] = document["scientific_hash"]
    nodes.append({"id": "compile", "kind": "compile", "dependencies": mappings,
                  "parameters": compile_parameters, "version": "semantic-compiler-1"})
    nodes.append({"id": "render", "kind": "render", "dependencies": ["compile"], "parameters": {}, "version": "render-input-1"})
    nodes.append({"id": "export", "kind": "export", "dependencies": ["render"],
                  "parameters": document["presentation"]["export_configuration"], "version": "export-input-1"})
    return validate_dependency_graph({"kind": "sciplot_dependency_graph", "schema_version": 1, "nodes": nodes})
