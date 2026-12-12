"""Choose the existing extended evidence row projection for one saved figure."""

from collections.abc import Iterator
from typing import Any, NamedTuple

from sciplot_core.dma_temperature_contract import dma_temperature_curve_targets
from sciplot_core.plot_document.errors import DocumentError
from sciplot_core.plot_document.ftir_stack import ftir_stack_layers
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_curve_trace import read_ftir_stack_traces, read_selected_pair_traces
from sciplot_core.project_lifecycle.project_file_replicate_evidence import replicate_source_targets as replicate_source_targets
from sciplot_core.plot_transforms.unit_relations import resolve_unit_relation

from sciplot_core.plot_document.replicates import RULE as REPLICATES, VALUES_RULE
from sciplot_core.plot_document.stress_relaxation import RULE as RELAXATION
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.project_file_curve_trace import read_curve_trace
from sciplot_core.project_lifecycle.project_file_frequency_trace import frequency_trace_targets

from .archive_comparison_rows import is_measured_comparison, measured_comparison_rows
from .archive_scalar_rows import figure_scalar_rows, scalar_figure
from .archive_curve_rows import _curve_rows, _interpolated_rows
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


# Ordinary authoring aliases a physical block; row_slice may be absent
# when the block already covers the full table. _strict_pair still proves
# the complete original row window, paired source, units and values.
_ORIGINAL_PAIR_PATHS = ((), ("select",), ("select", "rename"), ("select", "row_slice", "rename"))


def _identity_unit(from_unit: str, to_unit: str, quantity: str) -> bool:
    if from_unit == to_unit:
        return True
    try:
        return resolve_unit_relation(from_unit, to_unit, quantity=quantity,
                                     explicit_quantity_binding=True)["kind"] == "identity"
    except DocumentError:
        return False


def _original_pair_path(mapping: dict[str, Any], direct: set[str], nodes: dict[str, Any], quantity: str) -> bool:
    # The authoring owner adds a trailing convert_unit for an explicit unit
    # spelling. Do not treat actual value conversions as raw-value paths.
    output = mapping["source_id"]
    column = f"column:{mapping['column_index']}" if "column_index" in mapping else mapping["column"]
    final = nodes.get(output)
    if final is not None and final["kind"] == "convert_unit":
        params = final["parameters"]
        if len(final["inputs"]) != 1 or (column in params["columns"]
                and not _identity_unit(params["from_unit"], params["to_unit"], quantity)):
            return False
        output, = final["inputs"]
    steps = []
    while output not in direct:
        node = nodes.get(output)
        if node is None or len(node["inputs"]) != 1 or len(steps) == 3:
            return False
        steps.append(node["kind"])
        output = node["inputs"][0]
    return tuple(reversed(steps)) in _ORIGINAL_PAIR_PATHS


def supports_ordinary_xy_source_data(document: dict[str, Any], spec: dict[str, Any], layers: list[dict[str, Any]]) -> bool:
    """Offer only one ordinary measured XY view with original-value source paths."""
    science = document["scientific"]
    if (science["provenance"]["managed"].get("rule_id") != "ordinary_xy" or not layers or len(spec["views"]) != 1
            or "display_stack" in spec["views"][0]):
        return False
    direct = {source["source_id"] for source in science["data_sources"]}
    nodes = {node["output"]: node for node in science["transforms"]}
    for layer in layers:
        if (layer["role"] != "measurement" or set(layer["mappings"]) != {"x", "y"} or not layer["marks"]
                or any(mark["type"] not in {"line", "point"} or "interpolation" in mark for mark in layer["marks"])):
            return False
        mapping = science["mappings"][layer["id"]]
        if not all(_original_pair_path(mapping[axis], direct, nodes, layer["mapping_semantics"][axis])
                   for axis in ("x", "y")):
            return False
    return True


def _strict_pair(trace: dict[str, Any], semantics: dict[str, str]) -> None:
    axes = trace["coordinates"]
    x, y = (axes[axis]["original"] for axis in ("x", "y"))
    shared = ("source_id", "sha256", "table_selection", "row_start", "row_end")

    def unchanged_axis(axis: str) -> bool:
        mapped, original = (axes[axis][key] for key in ("mapped", "original"))
        steps = tuple(mapped["transforms"])
        if steps[-1:] == ("convert_unit",):
            steps = steps[:-1]
        return steps in _ORIGINAL_PAIR_PATHS and _identity_unit(original["unit"], mapped["unit"], semantics[axis])

    if (any(x[key] != y[key] for key in shared) or x["column_index"] == y["column_index"]
            or (x["row_start"], x["row_end"]) != (x["table_selection"]["data_start_row"], x["table_selection"]["data_end_row"])
            or not all(unchanged_axis(axis) for axis in ("x", "y"))
            or any(point["mapped"][axis] != point["original"][axis]["value"]
                   for point in trace["points"] for axis in ("x", "y"))):
        raise EngineError("figure_handoff_source_data_unready",
                          "The ordinary figure needs original same-table X/Y pairs without changed values or units.")


def saved_coordinate_note(owner: Any, document: dict[str, Any]) -> tuple[str, str, str] | None:
    """Name only conversion coordinates witnessed by the attached archive admission."""
    proof = owner.attachment.entry.get("legacy_coordinate_authority")
    if not proof or proof.get("kind")!="embedded_saved_vsz":
        return None
    alias,sha = proof["source_alias"],proof["coordinate_sha256"]
    if not any(row["source_id"]==alias and row["sha256"]==sha for row in document["scientific"]["data_sources"]):
        return None
    return (alias,sha,f"Saved coordinates recovered from native VSZ SHA-256 {proof['original_vsz_sha256']}. "
            "Rows and columns refer to the reconstructed coordinate table, not original instrument data.")


def annotate_saved_coordinate(row: dict[str, Any], trace: dict[str, Any],
                              witness: tuple[str,str,str] | None) -> dict[str, Any]:
    if witness is not None and row["record"]=="coordinate" and row.get("source_sha256")==witness[1]:
        origin = trace["coordinates"][row["quantity"]]["original"]
        if origin["source_id"]==witness[0]:
            return {**row,"notes":(row.get("notes","")+" "+witness[2]).strip()}
    return row


def _physical_pair_rows(session: Any, owner: Any, document: dict[str, Any], layers: list[dict[str, Any]], *,
                        ordinary: bool) -> Iterator[dict[str, Any]]:
    reconstructed = saved_coordinate_note(owner,document) if ordinary else None
    for layer, trace in zip(layers, read_selected_pair_traces(session, owner, document, layers), strict=True):
        if ordinary:
            _strict_pair(trace, layer["mapping_semantics"])
        gaps = {point["point_index"] for point in trace["points"] if None in point["mapped"].values()}
        for row in _curve_rows(trace, None, False):
            if row["point_index"] in gaps:
                row.update(plotted_value=None, notes=(row["notes"] + " No plotted point at this observed gap.").strip())
            yield {"layer_id": layer["id"], "series_label": layer["label"],
                   "source_id": trace["coordinates"][row["quantity"]]["original"]["source_id"],
                   **annotate_saved_coordinate(row,trace,reconstructed)}


def selected_figure_evidence(session: Any, owner: Any, document: dict[str, Any], spec: dict[str, Any],
                             layers: list[dict[str, Any]]) -> tuple[tuple[str, ...], Iterator[dict[str, Any]]] | None:
    """One row format for each proven exact selected figure family."""
    ordinary = supports_ordinary_xy_source_data(document, spec, layers)
    if ordinary or dma_temperature_curve_targets(document, spec):
        return ("presentation_hash", "source_id"), _physical_pair_rows(session, owner, document, layers, ordinary=ordinary)
    if ftir_stack_layers(document, spec):
        return ("presentation_hash", "source_id"), figure_ftir_rows(session, owner, document, layers)
    if replicate_source_targets(document, spec):
        return REPLICATE_FIELDS, figure_replicate_rows(session, owner, document, spec, layers, standalone=True)
    if flexural_source_role(document, spec, layers) is not None:
        return FLEXURAL_FIELDS, figure_flexural_rows(session, owner, document, layers)
    if (metric := frequency_source_metric(document, spec, layers)) is not None:
        return FREQUENCY_FIELDS, figure_frequency_rows(session, owner, document, layers, metric)
    return None


class FigureRowSelection(NamedTuple):
    spec: dict[str, Any]
    layers: list[dict[str, Any]]
    scalar: bool


def visible_layers(spec: dict[str, Any]) -> list[dict[str, Any]]:
    return [layer for view in spec["views"] for layer in view["layers"] if layer.get("visible", True)]


def select_figure_rows(document: dict[str, Any]) -> FigureRowSelection:
    spec = figure_spec(document)
    scalar = scalar_figure(document, spec)
    return FigureRowSelection(spec, visible_layers(spec), scalar)


def _figure_rows(session: Any, owner: Any, document: dict[str, Any], display_curves: dict[str, Any], *,
                 envelope: dict[str, Any] | None = None, selection: FigureRowSelection | None = None) -> Iterator[dict[str, Any]]:
    if is_measured_comparison(document):
        yield from measured_comparison_rows(session, owner, document)
        return
    spec, layers, scalar = selection or select_figure_rows(document)
    if scalar:
        yield from figure_scalar_rows(session, owner, document, envelope=envelope)
        return
    if not layers:
        yield {"record": "no_visible_layers"}
        return
    if ftir_stack_layers(document, spec):
        yield from figure_ftir_rows(session, owner, document, layers, displayed=display_curves)
        return
    if document["scientific"]["provenance"]["managed"].get("rule_id") == RELAXATION:
        from sciplot_core.project_lifecycle.project_file_relaxation_evidence import (
            project_relaxation_curve_trace, read_stress_relaxation_report,
        )

        stored = read_stress_relaxation_report(session, owner, document,
            layers=[layer["id"] for layer in layers], include_observations=True)
        for layer, curve, metric in zip(layers, stored["curves"], stored["series"], strict=True):
            relaxation_trace = project_relaxation_curve_trace(session, document, {"target": layer["id"]}, curve, metric, all_points=True)
            for row in _curve_rows(relaxation_trace, None, False):
                yield {"layer_id": layer["id"], "series_label": layer["label"], **row}
        return
    if document["scientific"]["provenance"]["managed"].get("rule_id") == VALUES_RULE:
        root = owner.attachment.root
        with repository_scope(owner), owner.query_scope(root):
            evidence = resolve_provenance_value(root, document, "categorical_value_evidence")
        by_dataset = {item["dataset_id"]: item for item in evidence["members"]}
        for layer in layers:
            member = by_dataset[layer["dataset_id"]]
            for index, cell in enumerate(member["observations"]):
                value = cell["value"]
                yield {"layer_id": layer["id"], "series_label": layer["label"], "record": "coordinate",
                       "quantity": member["quantity"], "point_index": index, "sample": cell["sample"],
                       "condition": cell["condition"], "source_sha256": evidence["sha256"], "sheet": evidence["sheet"],
                       "row_0": cell["row_index"], "column_0": cell["column_index"], "source_label": member["quantity"],
                       "raw_value": value, "mapped_value": value, "plotted_value": value,
                       "raw_unit": member["unit"], "mapped_unit": member["mapped_unit"], "plotted_unit": member["mapped_unit"],
                       "notes": "Original missing value; line remains broken." if value is None else ""}
        return
    if document["scientific"]["provenance"]["managed"].get("rule_id") == REPLICATES:
        yield from figure_replicate_rows(session, owner, document, spec, layers)
        return
    frequency_targets = frequency_trace_targets(document, spec)
    reconstructed = saved_coordinate_note(owner,document)
    for layer in layers:
        target = layer["id"]
        curves = display_curves.get(target, ())
        stack = next((curve for curve in curves if curve["stack"] is not None), None)
        interpolations = [curve for curve in curves if curve["interpolation"] is not None]
        context = {"layer_id": target, "series_label": layer["label"]}
        try:
            trace = None if target in frequency_targets else read_curve_trace(session, owner, document, {"target": target}, all_points=True)
        except EngineError as exc:
            if exc.reason_code not in {"project_file_curve_trace_unsupported", "project_file_frequency_trace_unavailable"}:
                raise
            trace = None
        if trace is None:
            yield {**context, "record": "missing_source_data",
                   "display_policy": stack["stack"] if stack is not None else "pchip" if interpolations else None,
                   "notes": "No exact stored constituent-observation trace for this layer."}
        else:
            for row in _curve_rows(trace, stack, bool(interpolations)):
                yield {**context, **annotate_saved_coordinate(row,trace,reconstructed)}
        if interpolations:
            sample = document["scientific"]["mappings"][layer["id"]]["sample"]
            for projection in interpolations:
                yield from _interpolated_rows({**context, "sample": sample}, projection)
