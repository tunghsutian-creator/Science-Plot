"""Load explicit managed table bindings through the existing original-table owner."""

from pathlib import Path
from typing import Any
import math

from sciplot_core.data_mapping.contracts import _MISSING_STRINGS
from sciplot_core.data_mapping.original_tables import read_original_table, source_table_snapshot
from sciplot_core.data_mapping.table_choice import select_table
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.source_locations import resolve_source_path
from sciplot_core.semantic_sources.numeric_separators import (
    column_decimal_comma, numeric_cell_syntax, parse_numeric_cell,
)
from sciplot_core.plot_document.bound_heatmap import BOUND_HEATMAP_RULE
from sciplot_core.source_tables.read_session import with_table_reads
from sciplot_core.plot_transforms import ordered_nodes

from sciplot_core.project_lifecycle.errors import EngineError


def _selected_original_columns(document: dict[str, Any], source_id: str) -> tuple[set[str] | None, bool]:
    """Only an exclusively selecting source boundary may omit unrelated columns."""
    if any(mapping[axis]["source_id"] == source_id for mapping in document["scientific"]["mappings"].values() for axis in ("x", "y")):
        return None, False
    consumers = [node for node in document["scientific"]["transforms"] if source_id in node["inputs"]]
    if not consumers or any(node["kind"] != "select" or node["inputs"] != [source_id] for node in consumers):
        return None, False
    # Validate the original typed nodes, including executor descriptors, before
    # treating their declared columns as a source loading restriction.
    from sciplot_core.plot_transforms import require_builtin, validate_node

    for node in consumers:
        validate_node(node)
        require_builtin(node)
        if node["determinism"] != "deterministic":
            raise EngineError("managed_source_select_invalid", "Original column selection requires its saved registered deterministic builtin version.")
    groups = {frozenset(node["parameters"]["columns"]) for node in consumers}
    # Pair evidence belongs to one literal selected group, never a union of
    # independently selected curves that happen to consume the same table.
    return set().union(*groups), len(groups) == 1


@with_table_reads
def _selected_source(source: dict[str, Any], rule_id: str, *, read_path: Path | None = None) -> tuple[dict[str, Any], Path]:
    path = read_path if read_path is not None else resolve_source_path(
        source["path"], expected_sha256=source["sha256"], source_id=source["source_id"])
    if not path.is_absolute() or not path.is_file() or file_sha256(path) != source["sha256"]:
        raise EngineError("managed_source_changed", "Use the exact original source bytes or explicitly refresh their scientific binding.")
    if "table_selection" not in source:
        raise EngineError("managed_table_selection_required", "Managed data requires explicit original worksheet and row bounds.")
    snapshot = source_table_snapshot(Path(source["path"]), rule_id=rule_id,
                                     sheets=[source["table_selection"]["sheet"]], expected_sha256=source["sha256"],
                                     read_path=path)
    if snapshot is None:
        raise EngineError("managed_source_unsupported", "This source format does not support explicit original-table binding.")
    selected = select_table(snapshot, source["table_selection"], source.get("metadata_confirmations"), read_path=path)
    selected["table_id"] = next(table["table_id"] for table in snapshot["tables"] if table["sheet"] == source["table_selection"]["sheet"])
    return selected, path


def _column_facts(selected: dict[str, Any]) -> dict[str, Any]:
    return {f"column:{column['index']}": {"raw_metadata": dict(column["raw_metadata"]),
            "header": column["header"], "unit": column["unit"], "sample": column["sample"]}
            for column in selected["columns"]}


@with_table_reads
def load_source_facts(document: dict[str, Any], rule_id: str) -> dict[str, dict[str, Any]]:
    """Project scoped source metadata without decoding persisted dataset arrays.

    The original-table reader parses the selected worksheet, including numeric
    cells; this port only returns its column metadata.
    """
    return {source["source_id"]: _column_facts(_selected_source(source, rule_id)[0])
            for source in document["scientific"]["data_sources"]}


@with_table_reads
def load_sources(document: dict[str, Any], rule_id: str, *,
                 column_facts: dict[str, dict[str, Any]] | None = None,
                 source_frames: dict[str, Any] | None = None,
                 read_path: Path | None = None) -> dict[str, dict[str, Any]]:
    if rule_id == BOUND_HEATMAP_RULE:
        from .bound_heatmap_source import load_bound_heatmap

        return load_bound_heatmap(document)
    datasets: dict[str, dict[str, Any]] = {}
    samples: dict[str, dict[str, set[str]]] = {}
    for source in document["scientific"]["data_sources"]:
        selected, path = _selected_source(source, rule_id, read_path=read_path)
        if column_facts is not None:
            column_facts[source["source_id"]] = _column_facts(selected)
        required_columns, one_selection = _selected_original_columns(document, source["source_id"])
        if required_columns is not None:
            available = {f"column:{column['index']}" for column in selected["columns"]}
            if not required_columns <= available:
                raise EngineError("managed_source_select_invalid", "An original column selection references an absent source column.")
            selected["columns"] = [column for column in selected["columns"] if f"column:{column['index']}" in required_columns]
        selection = selected["table_selection"]
        frame = read_original_table(Path(source["path"]), selection["sheet"], source["sha256"], read_path=path)
        if source_frames is not None:
            source_frames[source["source_id"]] = {"frame": frame, "table_id": selected["table_id"]}
        start, end = selection["data_start_row"], selection["data_end_row"]
        columns: dict[str, Any] = {}
        ordinary_delimited = rule_id == "ordinary_xy" and Path(source["path"]).suffix.casefold() in {".csv", ".tsv"}
        separator_columns = tuple(column["index"] for column in selected["columns"]) if one_selection else ()
        for column in selected["columns"]:
            values: list[float | None] = []
            cells = frame.iloc[start:end, column["index"]]
            has_comma = ordinary_delimited and any(isinstance(value, str) and "," in value for value in cells)
            decimal_comma = False
            if has_comma:
                try:
                    decimal_comma, _ = column_decimal_comma(
                        frame, rows=range(start, end), column=column["index"], selected_columns=separator_columns,
                    )
                except ValueError as exc:
                    raise EngineError("managed_source_numeric_separator", f"Original column {column['header']!r}: {exc}") from exc
            for raw in cells:
                text = str(raw).strip()
                if (raw is None or text in {"", "nan"}
                        or (rule_id == "ordinary_xy" and text.casefold() in _MISSING_STRINGS)):
                    values.append(None)
                    continue
                try:
                    if has_comma and "," in text:
                        number = parse_numeric_cell(raw, decimal_comma=decimal_comma) if numeric_cell_syntax(raw) == "numeric_candidate" else None
                        if number is None:
                            raise ValueError("Invalid separated numeric cell.")
                    else:
                        number = float(raw)
                except (TypeError, ValueError) as exc:
                    raise EngineError("managed_source_nonnumeric", "Managed datasets currently require numeric columns in the explicit region.") from exc
                if not math.isfinite(number):
                    raise EngineError("managed_source_nonfinite", "Infinite numeric values cannot be represented as finite managed data.")
                values.append(number)
            columns[f"column:{column['index']}"] = {"label": column["header"], "unit": column["unit"], "values": values}
        issues: list[dict[str, Any]] = []
        for column in selected["columns"]:
            for problem in column["metadata_conflicts"]:
                field = problem["field"]
                original = column["raw_metadata"]["header" if field == "quantity" else field]
                issues.append({"source_id": source["source_id"], "source": source["path"], "sheet": selection["sheet"],
                               "column_index": column["index"], "field": field,
                               "expected": problem.get("original", original),
                               "actual": problem.get("declared", problem.get("values", problem)),
                               "code": problem["code"], "cell_evidence": column["cell_evidence"]})
        for mapping_id, mapping in document["scientific"]["mappings"].items():
            for axis in ("x", "y"):
                coordinate = mapping.get(axis, {})
                if coordinate.get("source_id") != source["source_id"]:
                    continue
                index = coordinate.get("column_index")
                column = next((item for item in selected["columns"] if item["index"] == index), None)
                context = {"source_id": source["source_id"], "source": source["path"], "sheet": selection["sheet"],
                           "mapping_id": mapping_id, "coordinate": axis, "column_index": index}
                if column is None:
                    issues.append({**context, "field": "column_index", "expected": [item["index"] for item in selected["columns"]],
                                   "actual": index})
                    continue
                for field, expected, actual in (("column", column["header"], coordinate["column"]),
                                                ("unit", column["unit"], mapping[axis + "_unit"])):
                    if expected != actual:
                        issues.append({**context, "field": field, "expected": expected, "actual": actual,
                                       "cell_evidence": column["cell_evidence"]})
        if issues:
            error = EngineError(
                "managed_metadata_conflict", "Bindings must preserve exact original column quantities and units.",
                action="plot.describe", description={"scope": "edit", "target": "source:" + source["source_id"], "property": "source.sha256"},
                target="source:" + source["source_id"],
                property="source.sha256", source_id=source["source_id"], source=source["path"], issues=issues,
                allowed_changes=["source.sha256"],
            )
            error.repair["message"] = "Inspect the current source reconfirmation contract. A conversion requires an existing explicit scientific transform; incompatible column remapping requires a new explicit binding, and display labels do not rename raw quantities."
            error.issues = issues
            raise error
        if file_sha256(path) != source["sha256"]:
            raise EngineError("managed_source_changed", "The source changed during original-table reading.")
        identifier = source["source_id"]
        shared_axis = None
        if rule_id == "ordinary_xy" and "sample_row" in selection:
            from sciplot_core.source_inspection.header_matching import verified_shared_response_axis

            shared_axis = verified_shared_response_axis(frame, selection)
        samples[identifier] = {f"column:{column['index']}": {column["sample"]}
                               if column["sample"] and f"column:{column['index']}" != shared_axis else set()
                               for column in selected["columns"]}
        datasets[identifier] = {"id": identifier, "columns": columns, "provenance": {"sources": [{
            "source_id": identifier, "sha256": source["sha256"], "table_selection": selection,
            "column_indices": {f"column:{item['index']}": item["index"] for item in selected["columns"]},
            "rows": list(range(start, end))}], "transforms": []}}
    _require_sample_lineage(document, samples)
    return datasets


def _require_sample_lineage(document: dict[str, Any], raw: dict[str, dict[str, set[str]]]) -> None:
    """Carry original sample evidence through declared column-preserving operations."""
    known = {name: dict(columns) for name, columns in raw.items()}
    unknown: dict[str, set[str]] = {}
    for node in ordered_nodes(document["scientific"]["transforms"], list(raw)):
        source, output = node["inputs"][0], node["output"]
        columns = dict(known.get(source, {}))
        unresolved = unknown.get(source)
        if node["kind"] in {"concat_time", "rheology_mean_exact_x"}:
            inputs = node["inputs"]
            if any(name in unknown for name in inputs):
                unknown[output] = set().union(*(unknown[name] if name in unknown else
                                               set().union(*known[name].values()) for name in inputs))
                known[output] = {}
                continue
            if node["kind"] == "concat_time" and any(set(known[name]) != set(columns) for name in inputs):
                raise EngineError("managed_column_lineage_missing", "Every concatenated stage must preserve the same original column identities.")
            members = set().union(*(known[name].keys() for name in inputs))
            known[output] = {column: set().union(*(known[name].get(column, set()) for name in inputs)) for column in members}
            continue
        if node["kind"] == "external":
            # An arbitrary fixed executor has no declared column lineage. A
            # unique original sample remains unambiguous; mixed samples cannot
            # be assigned to its output columns by position or label guessing.
            unknown[output] = (set(unresolved) if unresolved is not None else
                               set().union(*columns.values()))
            known[output] = {}
            continue
        if unresolved is not None:
            unknown[output] = set(unresolved)
            known[output] = {}
            continue
        if node["kind"] == "select":
            if any(name not in columns for name in node["parameters"]["columns"]):
                raise EngineError("managed_column_lineage_missing", "A transform selects an absent original column.")
            columns = {name: columns[name] for name in node["parameters"]["columns"]}
        elif node["kind"] == "rheology_complex_viscosity":
            parameters = node["parameters"]
            inputs = [parameters[role + "_column"] for role in ("frequency", "storage", "loss")]
            if any(name not in columns for name in inputs):
                raise EngineError("managed_column_lineage_missing", "Viscosity derivation requires each original input column.")
            columns[parameters["output_column"]] = set().union(*(columns[name] for name in inputs))
        elif node["kind"] == "rheology_frequency_complete":
            for metric, inputs in (("complex_modulus", ("storage_modulus", "loss_modulus")),
                                   ("complex_viscosity", ("x", "complex_modulus"))):
                if metric not in node["parameters"]["derivations"]:
                    continue
                if metric in columns or any(name not in columns for name in inputs):
                    raise EngineError("managed_column_lineage_missing", "The frequency derivation requires its exact measured inputs and a new response column.")
                columns[metric] = set().union(*(columns[name] for name in inputs))
        elif node["kind"] == "rename":
            renames = node["parameters"]["columns"]
            if any(name not in columns for name in renames):
                raise EngineError("managed_column_lineage_missing", "A transform renames an absent original column.")
            renamed = {renames[name]["id"] if name in renames else name: sample for name, sample in columns.items()}
            if len(renamed) != len(columns):
                raise EngineError("managed_column_lineage_collision", "Renaming cannot overwrite another original column.")
            columns = renamed
        known[output] = columns
    for mapping in document["scientific"]["mappings"].values():
        for axis in ("x", "y"):
            coordinate = mapping[axis]
            source = coordinate["source_id"]
            if source in unknown:
                expected = unknown[source]
                if len(expected) > 1:
                    raise EngineError("managed_sample_lineage_unknown", "An external transform of mixed samples has no explicit column lineage; select one original sample before execution.")
            else:
                column = ("column:" + str(coordinate["column_index"]) if "column_index" in coordinate else coordinate["column"])
                if column not in known.get(source, {}):
                    raise EngineError("managed_column_lineage_missing", "The scientific mapping references an absent original or transformed column.")
                expected = known[source][column]
            if expected and expected != {mapping["sample"]}:
                raise EngineError("managed_sample_conflict", "The bound sample must preserve its original metadata through every scientific transform.")
