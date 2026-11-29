"""Read one curve's original observations from sealed project data."""

from pathlib import Path
from typing import Any, NoReturn

from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_engine.contracts import PROJECT_FILE_RULES
from sciplot_core.plot_engine.original_coordinate import coordinate_origins
from sciplot_core.plot_ir.figure_document import figure_spec

from .attached_repository import AttachedProjectRepository
from .context import repository_scope
from .errors import EngineError
from .project_file import ProjectFileSession


def _unavailable() -> NoReturn:
    raise EngineError("project_file_curve_trace_unsupported",
                      "This curve does not have an exact stored original-column trace for both X and Y.")


def _coordinate(document: dict[str, Any], datasets: dict[str, Any], mapping: dict[str, Any],
                layer: dict[str, Any], axis: str) -> tuple[dict[str, Any], list[Any], list[Any], int]:
    ref = mapping[axis]
    dataset = ref["source_id"]
    column = f"column:{ref['column_index']}" if "column_index" in ref else ref["column"]
    try:
        origins = coordinate_origins(document, dataset, column, mapping[axis + "_unit"],
                                     quantity=layer["mapping_semantics"][axis], datasets=datasets)
        if len(origins) != 1:
            _unavailable()
        source, index, start, end, _, steps = origins[0]
        raw = datasets[source["source_id"]]["columns"][f"column:{index}"]
        mapped = datasets[dataset]["columns"][column]
        selection = source["table_selection"]
        base = selection["data_start_row"]
        observed, values = raw["values"], mapped["values"]
        if not (base <= start < end <= selection["data_end_row"]
                and len(observed) == selection["data_end_row"] - base
                and len(values) == end - start and mapped["unit"] == mapping[axis + "_unit"]):
            _unavailable()
        # The raw dataset is the bound, parsed observations; only the
        # already-saved mapped dataset may contain transformed values.
        info = {"original": {"source_id": source["source_id"], "file_name": Path(source["path"]).name,
                             "sha256": source["sha256"], "table_selection": selection,
                             "column_index": index, "column_label": raw["label"], "unit": raw["unit"],
                             "row_start": start, "row_end": end},
                "mapped": {"column_id": column, "column_label": mapped["label"], "unit": mapped["unit"],
                           "transforms": steps}}
        return info, observed, values, start - base
    except EngineError as exc:
        if exc.reason_code != "managed_unit_lineage_unsupported":
            raise
        _unavailable()
    except (KeyError, TypeError, ValueError):
        _unavailable()


def read_curve_trace(session: ProjectFileSession, owner: AttachedProjectRepository,
                     document: dict[str, Any], selector: dict[str, Any]) -> dict[str, Any]:
    if document["scientific"]["provenance"]["managed"].get("rule_id") not in PROJECT_FILE_RULES:
        _unavailable()
    layer_id = selector["target"]
    layers = {layer["id"]: layer for view in figure_spec(document)["views"] for layer in view["layers"]}
    if layer_id not in layers:
        raise EngineError("project_file_curve_trace_target_not_found",
                          "Use an exact curve ID from the project-open summary.",
                          layer_ids=list(layers))
    layer = layers[layer_id]
    if not {"x", "y"} <= layer["mappings"].keys():
        _unavailable()
    root = owner.attachment.root
    with repository_scope(owner), owner.query_scope(root):
        datasets = resolve_provenance_value(root, document, "datasets")
        binding = resolve_provenance_value(root, document, "binding")
    science = document["scientific"]
    coordinates_document = {**document, "scientific": {**science, "provenance": {"binding": binding}}}
    mapping = science["mappings"][layer_id]
    axes = {axis: _coordinate(coordinates_document, datasets, mapping, layer, axis) for axis in ("x", "y")}
    count = len(axes["x"][2])
    if len(axes["y"][2]) != count:
        _unavailable()

    def point(index: int) -> dict[str, Any]:
        return {"point_index": index,
                "original": {axis: {"row_index": info["original"]["row_start"] + index,
                                    "value": observed[offset + index]}
                             for axis, (info, observed, _, offset) in axes.items()},
                "mapped": {axis: values[index] for axis, (_, _, values, _) in axes.items()}}

    result = {"kind": "sciplot_project_file_curve_trace", "version": 1, "read_only": True,
              "project_id": session.project_id, "generation": session.opened_generation,
              "plot_id": document["plot_id"], "revision": document["revision"], "layer_id": layer_id,
              "sample": mapping["sample"], "point_count": count,
              "coordinates": {axis: record[0] for axis, record in axes.items()},
              "first": point(0), "last": point(count - 1)}
    if "point_start" in selector:
        start, end = selector["point_start"], selector["point_end"]
        if end > count:
            raise EngineError("project_file_curve_trace_range_invalid",
                              "Choose a half-open point range inside the bound curve.", point_count=count)
        result["points"] = [point(index) for index in range(start, end)]
    return result
