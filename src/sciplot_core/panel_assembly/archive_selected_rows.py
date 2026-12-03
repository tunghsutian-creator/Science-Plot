"""Choose the existing extended evidence row projection for one saved figure."""

from collections.abc import Iterator
from typing import Any

from sciplot_core.dma_temperature_contract import dma_temperature_curve_targets
from sciplot_core.plot_document.errors import DocumentError
from sciplot_core.plot_document.ftir_stack import ftir_stack_layers
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_curve_trace import read_ftir_stack_traces, read_selected_pair_traces
from sciplot_core.project_lifecycle.project_file_replicate_evidence import replicate_source_targets as replicate_source_targets
from sciplot_core.plot_transforms.unit_relations import resolve_unit_relation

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
