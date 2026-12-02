"""Exact raw instrument region bindings for a resolved mean FigurePlan."""
from copy import deepcopy
from pathlib import Path
from typing import Any, NoReturn

from sciplot_core.figure_plan.plan import ResolvedFigurePlan
from sciplot_core.foundation.text_values import clean_text
from sciplot_core.semantic_sources.rheology_sweep_domain import FREQUENCY_RULE_ID, ResolvedRheologySweepDomain
from sciplot_core.task_errors import TaskControlError


def resolve_mean_group_blocks(
    domain: ResolvedRheologySweepDomain,
    plan: ResolvedFigurePlan,
    sources: list[dict[str, Any]],
) -> dict[str, tuple[dict[str, Any], ...]]:
    """Bind each replicate by original file, header and row window."""
    if (domain.replicate_mode != "mean" or domain.rule_id != FREQUENCY_RULE_ID or plan.rule_id != FREQUENCY_RULE_ID
            or plan.source_sha256 != domain.source_sha256
            or any(task.replicate_counts != domain.facts.replicate_counts for task in plan.tasks)):
        _unbound("The selected FigurePlan must belong to the exact prepared frequency domain.")
    available: dict[tuple[Path, int, int, int], list[dict[str, Any]]] = {}
    for source in sources:
        path = Path(source["path"]).resolve()
        for candidate in source["candidates"]:
            for block in candidate["blocks"]:
                selection = block["table_selection"]
                headers = selection["header_rows"]
                if len(headers) != 1:
                    continue
                region = (path, headers[0], selection["data_start_row"], selection["data_end_row"])
                available.setdefault(region, []).append({"source_id": source["source_id"],
                    "table_id": candidate["candidate_id"], "block_id": block["block_id"], "path": str(path),
                    "sha256": source["sha256"], "table_selection": deepcopy(selection),
                    "result": block.get("result"), "result_row": block.get("result_row")})
    observed: dict[str, list[dict[str, Any]]] = {}
    used: set[tuple[Path, int, int, int]] = set()
    for sample in domain.raw_samples:
        if sample.original_group_region is None:
            _unbound("Each prepared replicate must bind one physical original instrument interval.")
        region = (sample.source.resolve(), *sample.original_group_region)
        candidates = available.get(region, [])
        if len(candidates) != 1 or region in used:
            _unbound("A selected frequency replicate did not match one distinct original block.")
        group = clean_text(sample.sample) or sample.source.stem
        prepared = next(item for item in domain.prepared_samples if item.sample == group)
        observed.setdefault(group, []).append({**candidates[0], "x_unit": prepared.x_unit,
                                               "metric_units": deepcopy(prepared.metric_units)})
        used.add(region)
    if set(observed) != {sample for sample, _ in domain.facts.replicate_counts}:
        _unbound("The resolved mean groups do not account for every original replicate.")
    result = {}
    for group, count in domain.facts.replicate_counts:
        if len(observed[group]) != count:
            _unbound("A resolved mean group disagrees with its original replicate count.")
        result[group] = tuple(observed[group])
    return result


def _unbound(message: str) -> NoReturn:
    raise TaskControlError("frequency_managed_group_origin_unavailable", message)
