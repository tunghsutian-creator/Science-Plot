"""Explain reviewed physical selections without re-reading or choosing cells."""

from collections.abc import Mapping
from math import isfinite
from typing import Any


class PhysicalSelectionError(ValueError):
    def __init__(self, reason_code: str, message: str):
        super().__init__(message)
        self.reason_code = reason_code


def _declared(conditions: Mapping | None) -> dict:
    if conditions is None:
        return {}
    if not isinstance(conditions, Mapping) or any(
        not isinstance(key, str) or not key.strip()
        or type(value) not in (str, int, float)
        or isinstance(value, str) and not value.strip()
        or isinstance(value, float) and not isfinite(value)
        for key, value in conditions.items()
    ):
        raise PhysicalSelectionError("invalid_measurement_condition", "Use named, finite or literal non-empty test conditions.")
    return dict(conditions)


def condition_witness(
    observations=(), *, conditions: Mapping | None = None, baseline_conditions: Mapping | None = None,
) -> dict:
    """Never call a user declaration an observation or infer conditions from filenames."""
    declared = _declared(conditions)
    baseline = _declared(baseline_conditions)
    observed: dict[str, Any] = {}
    for observation in observations:
        for key, value in _declared(observation).items():
            if key in observed and observed[key] != value:
                raise PhysicalSelectionError("measurement_condition_conflict", f"Review the incompatible measured values for {key}.")
            observed[key] = value
    for key in observed.keys() & declared.keys():
        if observed[key] != declared[key]:
            raise PhysicalSelectionError("measurement_condition_conflict", f"The supplied condition disagrees with the observed {key}.")
    proposed = observed | declared
    different = sorted(key for key in baseline.keys() & proposed.keys() if baseline[key] != proposed[key])
    if different:
        raise PhysicalSelectionError("measurement_condition_changed",
                                     "Keep measurements with different test conditions separate: " + ", ".join(different))
    status = ("match" if baseline and baseline.keys() <= proposed.keys()
              else "recorded" if proposed and not baseline else "unconfirmed")
    return {"status": status, "observed": observed, "declared": declared, "baseline": baseline,
            "authority": {key: "observed" if key in observed else "declared" for key in proposed}}


def selection_witness(selected_table: dict, *, roles: Mapping[str, int], contexts=(),
                      conditions: Mapping | None = None, baseline_conditions: Mapping | None = None,
                      observed_conditions=(), block_id: str | None = None) -> dict:
    """Use existing select_table evidence: zero-based rows, exact SHA and literal examples.

    Context may include other source blocks; only an exactly matched source SHA,
    selected region, and physical coordinate can certify this column's conversion.
    The preview is explanatory and does not rewrite or recalculate the data.
    """
    if selected_table["kind"] != "sciplot_table_columns":
        raise PhysicalSelectionError("invalid_physical_selection", "Review exact original-table evidence first.")
    region = dict(selected_table["table_selection"])
    sha = selected_table["file_sha256"]
    cols = {column["index"]: column for column in selected_table["columns"]}
    if any(type(index) is not int or index not in cols for index in roles.values()):
        raise PhysicalSelectionError("invalid_physical_selection", "Choose one available original physical column for each role.")
    matched = [context for context in contexts
               if context.get("source_sha256") == sha and context.get("table_selection") == region
               and (block_id is None or context.get("block_id") == block_id)]
    blocks = {(context.get("table_id"), context.get("block_id")) for context in matched}

    def column_witness(index: int) -> dict:
        col = cols[index]
        metadata = col["numeric"]
        first, stop = region["data_start_row"], region["data_end_row"]
        return {"column_index": index, "header": col["header"],
                "observed_unit": col["unit"], "sample": col["sample"],
                "measured_rows": [{"row": row["row_index"], "value": row["cells"][index]}
                                  for row in selected_table["rows"] if first <= row["row_index"] < stop],
                "finite_rows": metadata["point_count"] - metadata["invalid_count"],
                "non_numeric_rows": metadata["invalid_row_indices"],
                "non_numeric_count": metadata["invalid_count"]}

    selected = {}
    alternatives = {}
    for role, index in roles.items():
        witness = column_witness(index)
        matching = [context.get("coordinates", {}).get(role, {}) for context in matched]
        relations = [coord["unit_relation"] for coord in matching
                     if coord.get("column_index") == index and "unit_relation" in coord
                     and coord.get("header") == witness["header"]
                     and coord.get("observed_unit") == witness["observed_unit"]]
        if relations and all(relation == relations[0] for relation in relations):
            witness["unit_relation"] = dict(relations[0])
        selected[role] = witness
        same_label = witness["header"].strip().casefold()
        alternatives[role] = [column_witness(other) for other, col in sorted(cols.items())
                              if other != index and same_label and col["header"].strip().casefold() == same_label]
    result = {"source": {"path": selected_table["source"], "sha256": sha},
              "region": region, "roles": selected, "alternatives": alternatives,
              "condition": condition_witness(observed_conditions, conditions=conditions,
                                             baseline_conditions=baseline_conditions),
              "index_basis": "zero_based_end_exclusive"}
    if block_id is not None:
        result["block_id"] = block_id
    if len(blocks) == 1:
        table_id, authenticated_block = next(iter(blocks))
        result.update(table_id=table_id, block_id=authenticated_block)
    return result


def validate_disjoint_runs(runs) -> None:
    """Independent batches require distinct IDs *and* nonoverlapping measured cells."""
    indexed = {}
    ids = set()
    for batch_id, witness in runs:
        if not isinstance(batch_id, str) or not batch_id.strip() or batch_id in ids:
            raise PhysicalSelectionError("independent_batch_identity_required", "Name each independent measured batch exactly once.")
        ids.add(batch_id)
        region = witness["region"]
        first, end = region["data_start_row"], region["data_end_row"]
        cols = frozenset(role["column_index"] for role in witness["roles"].values())
        key = witness["source"]["sha256"], region["sheet"]
        prior = indexed.setdefault(key, [])
        if any(first < right and left < end and shared & cols for left, right, shared in prior):
            raise PhysicalSelectionError("independent_batch_regions_overlap", "Independent batches cannot share selected original measured cells.")
        prior.append((first, end, cols))


def explain_coordinate_choices(issues, sources, *, read_path=None) -> None:
    """Show only eligible physical choices in the existing ordinary ambiguity question."""
    from pathlib import Path

    from sciplot_core.data_mapping.original_tables import original_rows, read_original_table

    by_id = {source["source_id"]: source for source in sources}
    frames = {}
    for issue in issues:
        for group in issue["source_blocks"]:
            columns = [column for column in group["columns"] if "column_index" in column]
            if len(columns) < 2:
                continue
            source = by_id[group["source_id"]]
            candidate, = [item for item in source["candidates"] if item["candidate_id"] == group["table_id"]]
            block, = [item for item in candidate["blocks"] if item["block_id"] == group["block_id"]]
            region = block["table_selection"]
            key = source["source_id"], region["sheet"]
            if key not in frames:
                frames[key] = read_original_table(Path(source["path"]), region["sheet"], source["sha256"],
                                                  read_path=read_path)
            first, end = region["data_start_row"], region["data_end_row"]
            indices = [column["column_index"] for column in columns]
            examples = original_rows(frames[key].iloc[:, indices], [*range(first, min(first+4, end)), end-1])
            group["physical_choices"] = {
                "source": {"path": source["path"], "sha256": source["sha256"]},
                "region": region, "index_basis": "zero_based_end_exclusive",
                "columns": [{**{key: column[key] for key in ("column_index", "column_id", "header", "unit")},
                             "measured_rows": [{"row": row["row_index"], "value": row["cells"][i]} for row in examples]}
                            for i, column in enumerate(columns)],
            }
