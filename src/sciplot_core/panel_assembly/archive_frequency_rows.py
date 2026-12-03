"""Selected frequency Source Data: one published curve, not an original workbook."""

from collections.abc import Iterator
from typing import Any

from sciplot_core.project_lifecycle.errors import EngineError


FREQUENCY_FIELDS = ("presentation_hash", "source_id", "table_id", "block_id", "contributor_index", "contributor_count", "omitted_count")

def frequency_source_metric(document: dict[str, Any], spec: dict[str, Any], layers: list[dict[str, Any]]) -> str | None:
    provenance = document["scientific"]["provenance"]
    if provenance["managed"].get("rule_id") != "rheology_frequency_sweep" or "transform_execution" not in provenance:
        return None
    from sciplot_core.project_lifecycle.project_file_frequency_trace import frequency_trace_targets

    views = spec["views"]
    if (len(views) != 1 or "display_stack" in views[0] or not layers
            or any(layer["role"] != "measurement" or not layer["marks"]
                   or any(mark["type"] not in {"line", "point"} or "interpolation" in mark
                          for mark in layer["marks"]) for layer in layers)):
        return None
    targets = frequency_trace_targets(document, spec)
    if any(layer["id"] not in targets for layer in layers):
        return None
    metrics = {targets[layer["id"]]["metric"] for layer in layers}
    return next(iter(metrics)) if len(metrics) == 1 else None


def frequency_rows(trace: dict[str, Any], metric: str) -> Iterator[dict[str, Any]]:
    """Only B's proven original contributors and selected mapped coordinates."""
    authority = trace.get("frequency_sweep", {})
    coordinates = trace.get("coordinates", {})
    if (authority.get("metric") != metric or set(coordinates) != {"x", "y"}
            or any(coordinates[axis]["mapped"]["quantity"] != quantity
                   for axis, quantity in (("x", "angular_frequency"), ("y", metric)))):
        raise EngineError("figure_handoff_source_data_unready",
                          "The retained contributor evidence does not match the selected frequency response.")
    pooled = authority["mode"] == "pooled"
    method = "arithmetic mean at exactly equal angular frequency" if pooled else "retained single observation"
    for point in trace["points"]:
        members = [item for item in point["contributors"] if item["contributes"]]
        count = point["contributor_count"]
        if len(members) != count:
            raise EngineError("figure_handoff_source_data_unready",
                              "The retained frequency contributor count does not match the selected response.")
        common = {"sample": trace["sample"], "point_index": point["point_index"]}
        for axis, origin in trace["coordinates"].items():
            mapped = origin["mapped"]
            value = point["mapped"][axis]
            summary = {"contributor_count": count, "omitted_count": len(point["contributors"]) - count} if axis == "y" else {}
            yield {**common, **summary, "record": "frequency_plotted", "quantity": mapped["quantity"],
                   "mapped_value": value, "mapped_unit": mapped["unit"], "plotted_value": value,
                   "plotted_unit": mapped["unit"], "operation": "exact observed frequency" if axis == "x" else method,
                   **({"notes": "No selected response to plot at this frequency."} if axis == "y" and value is None else {})}
        for index, member in enumerate(members):
            original = {**common, "contributor_index": index, "source_sha256": member["sha256"],
                        "sheet": member["table_selection"]["sheet"], "row_0": member["row_index"],
                        **{key: member[key] for key in ("source_id", "table_id", "block_id")}}
            yield {**original, "record": "frequency_contribution", "quantity": metric,
                   "mapped_value": member["value"], "mapped_unit": member["unit"], "operation": member["operation"]}
            for quantity, cell in member["inputs"].items():
                yield {**original, "record": "frequency_original_input", "quantity": quantity,
                       "column_0": cell["column_index"], "source_label": cell["column_label"],
                       "raw_value": cell["value"], "raw_unit": cell["unit"], "operation": member["operation"]}


def figure_frequency_rows(session: Any, owner: Any, document: dict[str, Any],
                          layers: list[dict[str, Any]], metric: str) -> Iterator[dict[str, Any]]:
    from sciplot_core.project_lifecycle.project_file_frequency_trace import read_frequency_traces

    traces = read_frequency_traces(session, owner, document, [layer["id"] for layer in layers])
    for layer, trace in zip(layers, traces, strict=True):
        if trace["layer_id"] != layer["id"]:
            raise EngineError("figure_handoff_source_data_unready",
                              "The retained contributor evidence belongs to a different selected curve.")
        for row in frequency_rows(trace, metric):
            yield {"layer_id": layer["id"], "series_label": layer["label"], **row}
