"""Resolve a heatmap from the exact original rows and physical columns it binds."""

from typing import Any

from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE, XYZ, heatmap_column_ids
from sciplot_core.plot_ir.figure_document import figure_spec, is_figure
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.source_tables.heatmap_tables import load_heatmap_source


def resolve_bound_heatmap_source(source: dict[str, Any], indices: dict[str, int]) -> dict[str, Any]:
    """Present H1's XYZ input as the existing physically-addressed source dataset."""
    dataset = load_heatmap_source(source["path"], source_id=source["source_id"], sha256=source["sha256"],
                                  table_selection=source["table_selection"], column_indices=indices)
    physical = heatmap_column_ids(indices)
    dataset["columns"] = {physical[role]: column for role, column in dataset["columns"].items()}
    dataset["provenance"]["sources"][0]["column_indices"] = {physical[role]: indices[role] for role in XYZ}
    return dataset


def load_bound_heatmap(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    science = document["scientific"]
    sources = science["data_sources"]
    reference = science["provenance"].get("binding", {}).get(BOUND_HEATMAP_RULE)
    if (len(sources) != 1 or science["transforms"] or not is_figure(document)
            or not isinstance(reference, dict) or set(reference) != {"column_indices"}
            or "metadata_confirmations" in sources[0]):
        raise EngineError("bound_heatmap_source_invalid", "Use one original XYZ table with no transforms or unit overrides.")
    source, = sources
    indices = reference["column_indices"]
    try:
        dataset = resolve_bound_heatmap_source(source, indices)
    except (OSError, TypeError, ValueError) as exc:
        raise EngineError("bound_heatmap_source_invalid", str(exc)) from exc
    spec = figure_spec(document)
    layers = [layer for view in spec["views"] for layer in view["layers"]]
    physical = heatmap_column_ids(indices)
    if len(layers) != 1:
        raise EngineError("bound_heatmap_source_invalid", "Bind one heatmap layer to the selected physical columns.")
    layer, = layers
    mapping = science["mappings"][layer["id"]]
    if (layer["dataset_id"] != source["source_id"] or layer["mappings"] != physical
            or [mark["type"] for mark in layer["marks"]] != ["scalar_grid"]
            or any(mapping[axis].get("column") != dataset["columns"][physical[axis]]["label"] for axis in ("x", "y"))):
        raise EngineError("bound_heatmap_source_invalid", "The saved layer does not match the original XYZ column binding.")
    return {dataset["id"]: dataset}
