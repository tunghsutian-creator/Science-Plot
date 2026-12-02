"""One CSV row projection for measured categorical groups on either delivery."""

from collections.abc import Iterator
from typing import Any

from sciplot_core.project_lifecycle.project_file_replicate_evidence import read_replicate_evidence

REPLICATE_FIELDS = ("presentation_hash", "source_id", "replicate_group_id")


def _replicate_rows(evidence: dict[str, Any], group: dict[str, Any]) -> Iterator[dict[str, Any]]:
    common = {"source_sha256": evidence["sha256"], "sheet": evidence["sheet"], "sample": group["sample"],
              "condition": group["condition"], "quantity": group["quantity"]}
    for observation in group["observations"]:
        yield {**common, "record": "replicate", "raw_value": observation["value"], "raw_unit": group["unit"],
               "row_0": observation["row_index"], "column_0": observation["column_index"]}
    for omission in group["excluded"]:
        yield {**common, "record": "excluded", "row_0": omission["row_index"],
               "column_0": omission["column_index"], "notes": "Missing source cell; excluded by the selected missing-value policy."}
    for statistic, definition, unit in (("mean", "arithmetic mean", group["unit"]),
                                        ("sample_sd", "sample standard deviation (n - 1)", group["unit"]),
                                        ("n", "number of included observations", "count")):
        yield {**common, "record": statistic, "statistic_value": group[statistic], "statistic_unit": unit,
               "operation": definition}


def figure_replicate_rows(session: Any, owner: Any, document: dict[str, Any], spec: dict[str, Any],
                          layers: list[dict[str, Any]], *, standalone: bool = False) -> Iterator[dict[str, Any]]:
    selected = read_replicate_evidence(session, owner, document, spec, layer_ids=(layer["id"] for layer in layers))
    for witness in selected.groups:
        layer, group = witness.layer, witness.group
        common = {"layer_id": layer["id"], "series_label": layer["label"]}
        if standalone:
            common.update(source_id=selected.source["source_id"], replicate_group_id=group["dataset_id"])
        for row in _replicate_rows(dict(selected.source), group):
            if standalone and row["record"] == "excluded":
                row["raw_unit"] = group["unit"]
            yield {**common, **row}
        for quantity in ("y", "y_low", "y_high"):
            bound = witness.plotted[quantity]
            yield {**common, "sample": group["sample"], "condition": group["condition"],
                   "record": "plotted_summary", "quantity": quantity, "source_label": bound["label"],
                   "plotted_value": bound["value"], "plotted_unit": bound["unit"]}
