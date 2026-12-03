"""Lower one explicitly selected independent curve to the existing source revision."""
from pathlib import Path
from typing import Any
from collections.abc import Callable

from sciplot_core.data_mapping.original_tables import read_original_table
from sciplot_core.data_mapping.table_choice import select_table
from sciplot_core.foundation.source_locations import resolve_source_path
from sciplot_core.plot_engine.append_target_lineage import coordinate_origin
from sciplot_core.plot_engine.content_store import resolve_document_content
from sciplot_core.plot_engine.managed_source_groups import source_groups
from sciplot_core.plot_engine.managed_source_revision import source_value
from sciplot_core.plot_engine.managed_sources import load_source_facts
from sciplot_core.plot_engine.observed_peak_bindings import require_current_peak_sources
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.plot_transforms import ordered_nodes
from sciplot_core.source_inspection.physical_selection import PhysicalSelectionError, selection_witness
from sciplot_core.semantic_sources.instrument_regions import InstrumentLayoutError, rheology_instrument_regions

from .errors import EngineError


def _original_pair(document: dict[str, Any], layer: dict[str, Any], mapping: dict[str, Any],
                   facts: dict[str, Any]) -> tuple[dict[str, Any], dict[str, int]]:
    origins = {}
    for axis in ("x", "y"):
        ref = mapping[axis]
        column = f"column:{ref['column_index']}" if "column_index" in ref else ref["column"]
        origins[axis] = coordinate_origin(document, ref["source_id"], column, mapping[axis + "_unit"],
            quantity=layer["mapping_semantics"][axis], column_facts=facts, explicit_quantity_binding=True)
    source = origins["x"][0]
    if origins["y"][0]["source_id"] != source["source_id"]:
        raise EngineError("project_file_series_source_shared", "The selected X and Y must share one independent original source.")
    return source, {axis: value[1] for axis, value in origins.items()}


def _require_exclusive(document: dict[str, Any], layer_id: str, source_id: str) -> None:
    science = document["scientific"]
    ancestors = {source["source_id"]: {source["source_id"]} for source in science["data_sources"]}
    for node in ordered_nodes(science["transforms"], list(ancestors)):
        ancestors[node["output"]] = set().union(*(ancestors[name] for name in node["inputs"]))
    users = [identifier for identifier, mapping in science["mappings"].items()
             if any(source_id in ancestors[mapping[axis]["source_id"]] for axis in ("x", "y"))]
    if users != [layer_id] or any(node["kind"] == "external" and source_id in ancestors[node["output"]]
                                    for node in science["transforms"]):
        raise EngineError("project_file_series_source_shared",
                          "This original source is not exclusive to the selected curve. No other curve was changed.",
                          series_ids=users)


def _current_instrument_interval(document: dict[str, Any], source: dict[str, Any]) -> dict[str, Any] | None:
    selection = source["table_selection"]
    for append in document["scientific"]["provenance"].get("source_appends", []):
        if append["source_id"] != source["source_id"] or append["sha256"] != source["sha256"]:
            continue
        region = append.get("physical_region", {})
        if region.get("source_sha256") == source["sha256"] and region.get("table_selection") == selection:
            interval: dict[str, Any] | None = region.get("source_interval")
            if interval is not None:
                return interval

    # A second replacement has a new seal. Never use the original append's
    # historical identity as evidence for the current revision.
    literal = Path(source["path"])
    sealed = resolve_source_path(literal, expected_sha256=source["sha256"], source_id=source["source_id"])
    frame = read_original_table(literal, selection["sheet"], source["sha256"], read_path=sealed)
    try:
        regions = rheology_instrument_regions(frame)
    except InstrumentLayoutError as exc:
        raise EngineError("managed_source_reconfirmation_required",
                          "The sealed source's physical instrument interval cannot be confirmed.") from exc
    if regions is None:
        return None
    matches = [region for region in regions if [region["header_row"]] == selection["header_rows"]
               and region.get("unit_row") == selection.get("unit_row")
               and region["data_start_row"] == selection["data_start_row"]
               and region["data_end_row"] == selection["data_end_row"]]
    if len(matches) == 1:
        return matches[0]
    raise EngineError("managed_source_reconfirmation_required",
                      "The sealed source does not identify one exact physical instrument interval.")


def _require_same_instrument_interval(document: dict[str, Any], source: dict[str, Any],
                                      matches: list[dict[str, Any]]) -> None:
    current = _current_instrument_interval(document, source)
    incoming = [item["source_interval"] for item in matches if item.get("source_interval") is not None]
    if current is None and not incoming:
        return
    keys = ("test_name", "test_row", "result", "result_row", "interval_index",
            "header_row", "unit_row", "data_start_row", "data_end_row")
    before = {key: current.get(key) for key in keys} if current is not None else None
    after = {key: incoming[0].get(key) for key in keys} if len(incoming) == 1 else None
    if before is None or before != after:
        raise EngineError("managed_source_reconfirmation_required",
                          "The original Test, Result or physical instrument interval differs. Explicitly reconfirm the scientific source.",
                          expected_interval=before, observed_interval=after)


def _rebind_literal_test(source: dict[str, Any], matches: list[dict[str, Any]],
                         columns: dict[str, int], sha: str) -> list[dict[str, Any]]:
    confirmations = source.get("metadata_confirmations", [])
    if not confirmations:
        return []
    instruments = [item for item in matches if item.get("test_name") and "test_row" in item]
    allowed_columns = set(columns.values())
    if len(instruments) == 1 and len(confirmations) == len(allowed_columns):
        instrument = instruments[0]
        row, name, sheet = instrument["test_row"], instrument["test_name"], source["table_selection"]["sheet"]
        if {item["column_index"] for item in confirmations} == allowed_columns and all(
            item["field"] == "sample" and item["value"] == name and item["sheet"] == sheet
            and item["evidence"]["kind"] == "source_cell" and item["evidence"]["sheet"] == sheet
            and item["evidence"]["row_index"] == row and item["evidence"]["column_index"] == 1
            for item in confirmations
        ):
            # select_table verifies the exact old Test cell text in the new bytes.
            return [{**item, "source_sha256": sha} for item in confirmations]
    raise EngineError("managed_source_reconfirmation_required",
                      "The original has metadata confirmations not matched by the same literal Test; explicitly reconfirm the scientific source.")


def replacement_change(request: dict[str, Any], document: dict[str, Any], root: Path,
                       snapshot: dict[str, Any], candidates: list[dict[str, Any]], *, literal: Path,
                       read_path: Path | None) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Build a complete same-layout source revision; no new scientific selection is inferred."""
    document = resolve_document_content(root, document)
    identifier = request["replace_layer"]
    layers = {layer["id"]: layer for view in figure_spec(document)["views"] for layer in view["layers"]}
    if identifier not in layers:
        raise EngineError("project_file_series_layer_not_found", "Choose one exact current curve ID, not a display title.",
                          action="select_series", series_ids=list(layers))
    facts = load_source_facts(document, "ordinary_xy")
    mapping = document["scientific"]["mappings"][identifier]
    source, columns = _original_pair(document, layers[identifier], mapping, facts)
    source_id = source["source_id"]
    if any(len(group) != 1 for group in source_groups(document).values()
           if any(item["source_id"] == source_id for item in group)):
        raise EngineError("project_file_series_source_shared", "The original file supplies other bound observations in this figure.")
    _require_exclusive(document, identifier, source_id)
    selection = source["table_selection"]
    matches = [candidate for candidate in candidates if candidate["table_selection"] == selection]
    if columns != {axis: request[axis + "_column"] for axis in ("x", "y")} or not matches:
        raise EngineError("project_file_series_relayout_unsupported",
                          "Choose the same exact original worksheet, physical columns and row region. A layout remap is not a source revision.",
                          expected_selection=selection, expected_columns=columns)
    evidence: dict[str, Any] = {}
    baseline = _current_instrument_interval(document, source)

    def observe(table: dict[str, Any]) -> None:
        observed = tuple({"test_name": row["test_name"]} for row in matches if row.get("test_name"))
        try:
            evidence.update(selection_witness(
                table, roles=columns, conditions=request.get("conditions"),
                baseline_conditions={"test_name": baseline["test_name"]} if baseline and baseline.get("test_name") else None,
                observed_conditions=observed, block_id=matches[0].get("block_id") if len(matches) == 1 else None))
        except PhysicalSelectionError as exc:
            raise EngineError(exc.reason_code, str(exc)) from exc
        evidence["before_source"] = {"source_id": source_id, "sha256": source["sha256"], "path": source["path"]}
        evidence["figure_id"] = document["plot_id"]
        evidence["layer_id"] = identifier

    change = same_layout_source_change(document, source, list(columns.values()), facts, snapshot,
                                      matches, literal=literal, read_path=read_path,
                                      keep_locator="archived_source" in request, observe=observe)
    contexts = [item for item in change["value"]["unit_context_bindings"]
                if item["table_selection"] == selection and item["source_sha256"] == evidence["source"]["sha256"]]
    for role, column in evidence["roles"].items():
        coordinates = [item["coordinates"].get(role, {}) for item in contexts]
        relations = [item["unit_relation"] for item in coordinates if item.get("column_index") == column["column_index"]
                     and item.get("header") == column["header"] and item.get("observed_unit") == column["observed_unit"]
                     and "unit_relation" in item]
        if relations and all(relation == relations[0] for relation in relations):
            column["unit_relation"] = relations[0]
    if literal_conditions := [item["condition"] for item in contexts if item.get("condition")]:
        evidence["condition"]["verified_instrument_contexts"] = literal_conditions
    return change, selection, evidence


def same_layout_source_change(document: dict[str, Any], source: dict[str, Any], columns: list[int],
                              facts: dict[str, Any], snapshot: dict[str, Any], matches: list[dict[str, Any]], *,
                              literal: Path, read_path: Path | None, keep_locator: bool,
                              observe: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    """Preserve selected region, physical columns, metadata and source-revision semantics."""
    source_id = source["source_id"]
    selection = source["table_selection"]
    version = snapshot["file_sha256"]
    require_current_peak_sources(document, [source], replacement_sha256=version)
    _require_same_instrument_interval(document, source, matches)
    confirmations = _rebind_literal_test(source, matches, {str(i): i for i in columns}, snapshot["file_sha256"])
    replacement = select_table(snapshot, selection, confirmations, read_path=read_path)
    if observe is not None:
        observe(replacement)
    old_facts = facts[source_id]
    new_facts = {column["index"]: column for column in replacement["columns"]}
    for index in columns:
        observed = new_facts[index]
        if (observed["metadata_conflicts"]
                or observed["raw_metadata"] != old_facts[f"column:{index}"]["raw_metadata"]):
            raise EngineError("managed_source_reconfirmation_required",
                              "The new original column metadata differs. Explicitly reconfirm the scientific source before replacing it.",
                              column_index=index)
    target = "source:" + source_id
    value = source_value(document, target)
    if keep_locator and str(literal) == source["path"]:
        if version == source["sha256"]:
            raise EngineError("project_file_series_source_unchanged", "This is already the selected curve's original version.")
        # Rebind this exact original version; the source locator did not move.
        value["sha256"] = version
    else:
        value.update(replacement_path=str(literal), sha256=version)
    value["bindings"][source_id]["metadata_confirmations"] = confirmations
    for item in value["unit_context_bindings"]:
        item.update(source_path=str(literal), source_sha256=value["sha256"])
    return {"op": "set", "target": [target], "property": "source.sha256", "value": value}
