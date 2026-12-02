"""Project original categorical cell identities into the existing n evidence."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sciplot_core.foundation.source_tree import source_tree_sha256
from sciplot_core.studio_render.categorical_bound_series import BoundCategoricalTable, read_bound_replicates


def categorical_replicate_evidence(source: Path, binding: dict[str, Any], *,
                                   prepared: BoundCategoricalTable | None = None) -> dict[str, Any]:
    frame, _, info = prepared or read_bound_replicates(source, binding, missing_values="exclude")
    if binding["mode"] == "given_values":
        raise ValueError("Given values do not declare replicate statistics or valid-n summaries.")
    selection = binding["table_selection"]
    value = frame.frame.attrs["categorical_value_facts"][0]
    groups = [{
        "sample": sample, "condition": condition,
        "metric": value["header"], "unit": value["unit"],
        "valid_n": len(rows.observations), "missing_count": len(rows.excluded),
        "source_table": selection["sheet"] or source.name,
        "source_columns": [value["index"]],
        "missing_cells": [[row, value["index"]] for row in rows.excluded],
        "data_start_row": selection["data_start_row"], "data_end_row": selection["data_end_row"],
    } for (sample, condition), rows in info["replicate_group_rows"].items()]
    return {"version": 1, "source_sha256": source_tree_sha256(source, expected_file_sha256=binding["source_sha256"]),
            "original_source": str(source.resolve()), "groups": groups}


def categorical_disclosure(source: Path, binding: dict[str, Any], *, policy: str | None,
                           prepared: BoundCategoricalTable | None = None) -> dict[str, Any]:
    evidence = categorical_replicate_evidence(source, binding, prepared=prepared)
    expected = "exclude" if any(group["missing_count"] for group in evidence["groups"]) else "none_present"
    if expected == "exclude" and policy != "exclude":
        raise ValueError("Categorical missing replicates require an explicit exclusion policy.")
    return {**evidence, "missing_values": expected}
