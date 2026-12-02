"""Row-only paper evidence for the already sealed selected relaxation data."""

from collections.abc import Iterator
import json
from typing import Any


def relaxation_rows(trace: dict[str, Any], evidence: dict[str, Any]) -> Iterator[dict[str, Any]]:
    report = evidence["report"]
    tau = report["tau_1e"]
    yield {"record": "relaxation_1e", "quantity": "tau_1e", "sample": trace["sample"],
           "source_sha256": report["source_sha256"], "statistic_value": tau["elapsed_s"], "statistic_unit": "s",
           "operation": json.dumps({"status": tau["status"], "threshold": tau["threshold"],
               "lower_bound_s": tau["lower_bound_s"], "upper_bound_s": tau["upper_bound_s"],
               "observations": tau["observations"], "origin": report["origin"]}, ensure_ascii=False)}
    strain = evidence["strain_column"]
    for point in trace["points"]:
        common = {"point_index": point["point_index"], "sample": trace["sample"]}
        for axis, coordinate in trace["coordinates"].items():
            original, mapped = coordinate["original"], coordinate["mapped"]
            observed = point["original"][axis]
            value = point["mapped"][axis]
            yield {**common, "record": "coordinate", "quantity": axis, "source_sha256": original["sha256"],
                   "sheet": original["table_selection"]["sheet"], "row_0": observed["row_index"],
                   "column_0": original["column_index"], "source_label": original["column_label"],
                   "raw_value": observed["value"], "raw_unit": original["unit"], "mapped_value": value,
                   "mapped_unit": mapped["unit"], "plotted_value": value if point["displayed"] else None,
                   "plotted_unit": mapped["unit"] if point["displayed"] else None,
                   "operation": json.dumps(mapped["transforms"], ensure_ascii=False) if point["point_index"] == 0 else None,
                   "notes": None if point["displayed"] else "Pre-display observation; not rendered."}
        if strain is not None:
            yield {**common, "record": "relaxation_control", "quantity": "strain", "source_sha256": report["source_sha256"],
                   "row_0": point["original"]["x"]["row_index"], "column_0": strain["column_index"],
                   "source_label": strain["column_label"], "raw_value": point["source_strain"], "raw_unit": strain["unit"]}
