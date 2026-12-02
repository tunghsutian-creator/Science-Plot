"""Read one curve's original observations from sealed project data."""

from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any, NoReturn

from sciplot_core.dma_temperature_contract import DMA_TEMPERATURE_RULE_ID, dma_temperature_curve_targets
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_document.ftir_stack import FTIR_RULE, FTIR_STACK, ftir_stack_layers
from sciplot_core.plot_document.schema import PROJECT_FILE_RULES
from sciplot_core.plot_document.prepared_tts import PREPARED_TTS_RULE
from sciplot_core.plot_document.stress_relaxation import RULE as RELAXATION
from sciplot_core.plot_engine.original_coordinate import coordinate_origins
from sciplot_core.plot_ir.figure_document import figure_spec

from .attached_repository import AttachedProjectRepository
from .context import repository_scope
from .errors import EngineError
from .project_file import ProjectFileSession
from .project_file_frequency_trace import frequency_trace_targets, read_frequency_trace
from .project_file_ftir_stack import checked_ftir_stack_curve, sealed_stack_display
from .project_file_relaxation_evidence import (
    read_stress_relaxation_report as read_stress_relaxation_report, relaxation_curve_trace,
)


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


_PairContent = tuple[dict[str, Any], dict[str, Any]]


def _sealed_pair_content(owner: AttachedProjectRepository, document: dict[str, Any]) -> _PairContent:
    root = owner.attachment.root
    with repository_scope(owner), owner.query_scope(root):
        return (resolve_provenance_value(root, document, "datasets"),
                resolve_provenance_value(root, document, "binding"))


def sealed_pair_coordinates(owner: AttachedProjectRepository, document: dict[str, Any], layer: dict[str, Any],
                            *, _content: _PairContent | None = None) -> dict[
                                str, tuple[dict[str, Any], list[Any], list[Any], int]]:
    """The one ordinary/named physical pair reader for trace and observed peaks."""
    datasets, binding = _content if _content is not None else _sealed_pair_content(owner, document)
    science = document["scientific"]
    mapped = {**document, "scientific": {**science, "provenance": {"binding": binding}}}
    mapping = science["mappings"][layer["id"]]
    axes = {axis: _coordinate(mapped, datasets, mapping, layer, axis) for axis in ("x", "y")}
    if len(axes["x"][2]) != len(axes["y"][2]):
        _unavailable()
    return axes


def sealed_pair_point(axes: dict[str, tuple[dict[str, Any], list[Any], list[Any], int]],
                      index: int) -> dict[str, Any]:
    return {"point_index": index,
            "original": {axis: {"row_index": info["original"]["row_start"] + index,
                                "value": observed[offset + index]}
                         for axis, (info, observed, _, offset) in axes.items()},
            "mapped": {axis: values[index] for axis, (_, _, values, _) in axes.items()}}


def _prepared_coordinates(document: dict[str, Any], datasets: dict[str, Any], layer_id: str,
                          evidence: dict[str, Any]) -> tuple[dict[str, Any], Callable[[int], dict[str, Any]], int, dict[str, Any]]:
    rows = evidence["ordered_rows"]
    science = document["scientific"]
    dataset = datasets[science["mappings"][layer_id]["x"]["source_id"]]
    original, = dataset["provenance"]["sources"]
    source = next(source for source in science["data_sources"] if source["source_id"] == original["source_id"])
    cols, selection = dataset["columns"], original["table_selection"]
    coordinates = {}
    for axis, name in (("x", "omega"), ("y", "Gp")):
        raw, mapped = cols[name], cols[axis]
        transforms = ([{"operation": "supplied_tts_shift", "aT": evidence["aT"]}]
                      if axis == "x" and "aT" in evidence else [])
        if axis == "y" and "vertical_correction" in evidence:
            transforms.append({"operation": "tts_temperature_ratio",
                               "reference_temperature_K": evidence["vertical_correction"]["reference_temperature_K"],
                               "temperature_column_index": original["column_indices"]["temperature"]})
        coordinates[axis] = {"original": {"source_id": source["source_id"], "file_name": Path(source["path"]).name,
                            "sha256": source["sha256"], "table_selection": selection,
                            "column_index": original["column_indices"][name], "column_label": raw["label"],
                            "unit": raw["unit"], "row_start": selection["data_start_row"], "row_end": selection["data_end_row"]},
                            "mapped": {"column_id": axis, "column_label": mapped["label"], "unit": mapped["unit"],
                                       "transforms": transforms}}

    def point(index: int) -> dict[str, Any]:
        result = {"point_index": index, "original": {
            axis: {"row_index": rows[index], "value": cols[name]["values"][index]}
            for axis, name in (("x", "omega"), ("y", "Gp"))},
            "mapped": {axis: cols[axis]["values"][index] for axis in ("x", "y")},
            "temperature_C": cols["temperature"]["values"][index] if "temperature" in cols else None}
        if "y_error" in cols:
            result["supplied_y_error"] = cols["y_error"]["values"][index]
        return result

    return coordinates, point, len(rows), {"prepared_tts": {key: value for key, value in evidence.items() if key != "ordered_rows"}}


def curve_trace_targets(document: dict[str, Any]) -> dict[str, Any]:
    rule = document["scientific"]["provenance"]["managed"].get("rule_id")
    if rule == DMA_TEMPERATURE_RULE_ID:
        return dma_temperature_curve_targets(document, figure_spec(document))
    if rule not in (*PROJECT_FILE_RULES, PREPARED_TTS_RULE, RELAXATION):
        return {}
    spec = figure_spec(document)
    if _has_ftir_stack(rule, spec):
        return ftir_stack_trace_targets(document, spec)
    targets = {layer["id"]: {"role": layer["role"], "label": layer["label"]}
               for view in spec["views"] for layer in view["layers"]
               if {"x", "y"} <= layer["mappings"].keys()}
    return {**targets, **frequency_trace_targets(document, spec)}


def _has_ftir_stack(rule: str | None, spec: dict[str, Any]) -> bool:
    return rule == FTIR_RULE and any(view.get("display_stack") == FTIR_STACK for view in spec["views"])


def ftir_stack_trace_targets(document: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    return {identity: {"role": layer["role"], "label": layer["label"], "display_stack": FTIR_STACK,
                       "sample": document["scientific"]["mappings"][identity]["sample"]}
            for identity, layer in ftir_stack_layers(document, spec).items()}


def read_curve_trace(session: ProjectFileSession, owner: AttachedProjectRepository, document: dict[str, Any],
                     selector: dict[str, Any], *, all_points: bool = False, _paired: _PairContent | None = None,
                     _stack: dict[str, Any] | None = None) -> dict[str, Any]:
    rule = document["scientific"]["provenance"]["managed"].get("rule_id")
    if rule == RELAXATION:
        return relaxation_curve_trace(session, owner, document, selector, all_points=all_points)
    if rule not in (*PROJECT_FILE_RULES, PREPARED_TTS_RULE, DMA_TEMPERATURE_RULE_ID):
        _unavailable()
    layer_id = selector["target"]
    spec = figure_spec(document)
    layers = {layer["id"]: layer for view in spec["views"] for layer in view["layers"]}
    if layer_id not in layers:
        raise EngineError("project_file_curve_trace_target_not_found",
                          "Use an exact curve ID from the project-open summary.",
                          layer_ids=list(layers))
    layer = layers[layer_id]
    measured_dma = rule == DMA_TEMPERATURE_RULE_ID
    measured_ftir_stack = _has_ftir_stack(rule, spec)
    if measured_ftir_stack and layer_id not in ftir_stack_layers(document, spec):
        _unavailable()
    if measured_dma and layer_id not in dma_temperature_curve_targets(document, spec):
        _unavailable()
    if not {"x", "y"} <= layer["mappings"].keys():
        _unavailable()
    if layer_id in frequency_trace_targets(document):
        return read_frequency_trace(session, owner, document, selector, all_points=all_points)
    mapping = document["scientific"]["mappings"][layer_id]
    if rule == PREPARED_TTS_RULE:
        root = owner.attachment.root
        with repository_scope(owner), owner.query_scope(root):
            datasets = resolve_provenance_value(root, document, "datasets")
            prepared = resolve_provenance_value(root, document, "prepared_tts_trace")
            coordinates, point, count, extra = _prepared_coordinates(document, datasets, layer_id, prepared[layer_id])
    else:
        content = _paired
        if measured_ftir_stack and content is None:
            content = _sealed_pair_content(owner, document)
        axes = sealed_pair_coordinates(owner, document, layer, _content=content)
        count = len(axes["x"][2])
        coordinates, extra = {axis: record[0] for axis, record in axes.items()}, {}
        display = None
        if measured_ftir_stack and content is not None:
            retained = _stack if _stack is not None else sealed_stack_display(session, owner, document)
            projection = checked_ftir_stack_curve(content[1], layer, mapping, coordinates,
                                                  {axis: record[2] for axis, record in axes.items()}, retained)
            extra["display_stack"] = {"policy": projection["stack"], "mark_id": projection["mark_id"],
                                      "units": projection["units"]}
            display = projection["curve"]
        if measured_dma:
            x, y = (coordinates[axis]["original"] for axis in ("x", "y"))
            if (any(x[key] != y[key] for key in ("source_id", "sha256", "table_selection", "row_start", "row_end"))
                    or x["column_index"] == y["column_index"]
                    or any((raw[offset + i] is None) != (value is None)
                           for _, raw, mapped, offset in axes.values() for i, value in enumerate(mapped))):
                _unavailable()

        def point(index: int) -> dict[str, Any]:
            result = sealed_pair_point(axes, index)
            if display is not None:
                result["displayed"] = {axis: values[index] for axis, values in display.items()}
            if measured_dma:
                missing = [axis for axis, original in result["original"].items() if original["value"] is None]
                if missing:
                    result["missing_coordinates"] = missing
            return result

    result = {"kind": "sciplot_project_file_curve_trace", "version": 1, "read_only": True,
              "project_id": session.project_id, "generation": session.opened_generation,
              "plot_id": document["plot_id"], "revision": document["revision"], "layer_id": layer_id,
              "sample": mapping["sample"], "point_count": count,
              "coordinates": coordinates, "first": point(0), "last": point(count - 1), **extra}
    if not all_points and "prepared_tts" in result:
        result["prepared_tts"].pop("excluded_points", None)
    if all_points or "point_start" in selector:
        start, end = (0, count) if all_points else (selector["point_start"], selector["point_end"])
        if end > count:
            raise EngineError("project_file_curve_trace_range_invalid",
                              "Choose a half-open point range inside the bound curve.", point_count=count)
        result["points"] = [point(index) for index in range(start, end)]
    return result


def read_selected_pair_traces(session: ProjectFileSession, owner: AttachedProjectRepository, document: dict[str, Any],
                             layers: Sequence[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    """Reuse one selected figure's sealed point data for all requested original pairs."""
    content = _sealed_pair_content(owner, document)
    for layer in layers:
        yield read_curve_trace(session, owner, document, {"target": layer["id"]}, all_points=True, _paired=content)


def read_ftir_stack_traces(session: ProjectFileSession, owner: AttachedProjectRepository, document: dict[str, Any],
                           layers: Sequence[dict[str, Any]], *,
                           displayed: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:
    """One exact measured/display observation per selected line, in figure order."""
    content = _sealed_pair_content(owner, document)
    retained = displayed if displayed is not None else sealed_stack_display(session, owner, document)
    for layer in layers:
        yield read_curve_trace(session, owner, document, {"target": layer["id"]}, all_points=True,
                               _paired=content, _stack=retained)
