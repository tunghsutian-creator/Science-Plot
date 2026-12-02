"""Match literal frequency-sweep identities and compare measured versus plotted revisions."""

from typing import Any, NamedTuple, NoReturn

from sciplot_core.plot_engine.managed_sources import load_sources
from sciplot_core.plot_transforms import execute_node
from .errors import EngineError

_RULE = "rheology_frequency_sweep"


class FrequencyCurve(NamedTuple):
    source: dict[str, Any]
    nodes: list[dict[str, Any]]
    slot: dict[str, Any]
    stage: dict[str, Any]
    context: dict[str, Any]
    identity: tuple[str, str]


def reject_mapping(message: str, **details: Any) -> NoReturn:
    raise EngineError("frequency_batch_mapping_required", message, action="inspect_frequency_batch", **details)


def frequency_curves(binding: dict[str, Any]) -> dict[str, FrequencyCurve]:
    """Find the single measured interval actually feeding each saved curve, not by curve order."""
    semantic = binding["provenance"]["semantic_task"]
    by_output = {node["output"]: node for node in binding["transforms"]}
    sources = {source["source_id"]: source for source in binding["data_sources"]}
    result = {}
    for key, slot in binding["slots"].items():
        output = slot["x"]["source_id"]
        if output != slot["y"]["source_id"]:
            reject_mapping("Select a single-interval frequency figure with a shared measured X/Y origin.")
        nodes = []
        while output in by_output:
            node = by_output[output]
            if len(node["inputs"]) != 1 or node["kind"] == "external":
                reject_mapping(
                    "Batch rebinding supports independent measured frequency curves, not a multi-source analysis."
                )
            nodes.append(node)
            output = node["inputs"][0]
        source = sources[output]
        stages = semantic["stages"].get(output, [])
        interval = stages[0].get("source_interval", {}) if len(stages) == 1 else {}
        if not interval.get("sample") or not interval.get("result"):
            reject_mapping(
                "The saved selection needs a literal instrument sample and result; a filename is not sample evidence."
            )
        contexts = [
            item
            for item in semantic["resolution"]["bindings"]
            if (item["source_path"], item["source_sha256"], item["table_selection"])
            == (source["path"], source["sha256"], source["table_selection"])
        ]
        if len(contexts) != 1:
            reject_mapping("Each selected interval needs one original table binding.")
        result[key] = FrequencyCurve(
            source, list(reversed(nodes)), slot, stages[0], contexts[0], (interval["sample"], interval["result"])
        )
    return result


def _raw_changes(
    before: FrequencyCurve,
    after: FrequencyCurve,
    axis: str,
    old_values: dict[str, Any],
    new_values: dict[str, Any],
) -> list[dict[str, Any]]:
    """Expose original column/row differences separately from converted plot differences."""

    def measured(curve: FrequencyCurve) -> dict[str, Any]:
        coord = curve.context["coordinates"][axis]
        leaves: dict[str, Any] = (
            coord["derivation"]["inputs"] if "derivation" in coord else {coord["quantity"]: coord}
        )
        return leaves

    def observations(
        curve: FrequencyCurve, coordinate: dict[str, Any], values: dict[str, Any]
    ) -> tuple[list[Any], int]:
        src = curve.source
        return (
            values[src["source_id"]]["columns"][coordinate["column_id"]]["values"],
            src["table_selection"]["data_start_row"],
        )

    result = []
    for role, leaf in measured(after).items():
        prev = measured(before)[role]
        olds, old_start = observations(before, prev, old_values)
        news, new_start = observations(after, leaf, new_values)
        result.append(
            {
                "quantity": role,
                "before_column": prev["column_index"],
                "after_column": leaf["column_index"],
                "before_unit": prev["source_unit"],
                "after_unit": leaf["source_unit"],
                "changed_rows": [
                    {
                        "before": {"row": old_start + i, "value": olds[i]} if i < len(olds) else None,
                        "after": {"row": new_start + i, "value": news[i]} if i < len(news) else None,
                    }
                    for i in range(max(len(olds), len(news)))
                    if i >= min(len(olds), len(news))
                    or olds[i] != news[i]
                    or prev["source_unit"] != leaf["source_unit"]
                ],
            }
        )
    return result


def compare_intervals(
    desired: dict[str, tuple[str, str]],
    old_curves: dict[str, FrequencyCurve],
    new_curves: dict[str, FrequencyCurve],
    incoming_data: dict[str, Any],
    datasets: dict[str, Any],
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    matched = {}
    change = []
    raw = {
        "scientific": {
            "data_sources": incoming_data["data_sources"],
            "transforms": incoming_data["transforms"],
            "mappings": {},
        }
    }
    values = load_sources(raw, _RULE)
    for node in incoming_data["transforms"]:
        values[node["output"]], _ = execute_node(node, values)
    for key, identity in desired.items():
        hits = [k for k, curve in new_curves.items() if curve.identity == identity]
        if len(hits) != 1:
            reject_mapping(
                "No unique literal instrument sample/result matches this curve.",
                layer=key,
                requested=identity,
                available=[{"sample": c.identity[0], "result": c.identity[1]} for c in new_curves.values()],
            )
        (found,) = hits
        matched[key] = found
        a, b = old_curves[key], new_curves[found]
        if any(
            a.context["coordinates"][axis]["quantity"] != b.context["coordinates"][axis]["quantity"]
            or a.context["coordinates"][axis].get("derivation", {}).get("method")
            != b.context["coordinates"][axis].get("derivation", {}).get("method")
            for axis in ("x", "y")
        ):
            reject_mapping(
                "Keep the saved measured or derived coordinate role unchanged; a different analysis requires its own plot."
            )
        coords = {}
        for axis in ("x", "y"):
            old_ref, new_ref = a.slot[axis], b.slot[axis]
            prev = datasets[old_ref["source_id"]]["columns"][old_ref["column"]]["values"]
            next_values = values[new_ref["source_id"]]["columns"][new_ref["column"]]["values"]
            coords[axis] = {
                "quantity": b.context["coordinates"][axis]["quantity"],
                "unit": b.slot[axis + "_unit"],
                "original_binding": b.context["coordinates"][axis],
                "observations": _raw_changes(a, b, axis, datasets, values),
                "old_points": len(prev),
                "new_points": len(next_values),
                "changed_point_indices": [
                    i
                    for i in range(max(len(prev), len(next_values)))
                    if i >= min(len(prev), len(next_values)) or prev[i] != next_values[i]
                ],
            }
        change.append(
            {
                "layer_id": key,
                "sample": identity[0],
                "result": identity[1],
                "old_selection": a.source["table_selection"],
                "new_selection": b.source["table_selection"],
                "coordinates": coords,
            }
        )
    return matched, change
