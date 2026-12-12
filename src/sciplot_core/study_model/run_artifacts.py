"""Attach verified run artifacts to a study model."""

from __future__ import annotations

import json
import stat
from collections import Counter
from pathlib import Path
from typing import Any

from sciplot_core.figure_plan.metric_binding import CartesianMetricBinding
from sciplot_core.figure_plan.artifact_locations import (
    artifact_path_key,
    literal_artifact_path,
    literal_figure_plan_artifacts,
)
from sciplot_core.figure_plan.plan import resolved_figure_plan_from_payload
from sciplot_core.figure_plan.task import FigureTask
from sciplot_core.foundation.artifact_names import canonical_figure_stem
from sciplot_core.foundation.source_locations import resolve_source_path

from sciplot_core.study_model.normalization import (
    normalize_study_model,
)


def _figure_artifact_key(path: str) -> str:
    return canonical_figure_stem(path)


def _json_contract_matches(path: Path, expected_kind: str) -> bool:
    try:
        source = resolve_source_path(path)
        if not stat.S_ISREG(source.stat().st_mode):
            return False
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (FileNotFoundError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    return isinstance(payload, dict) and payload.get("kind") == expected_kind


def attach_run_artifacts_to_study_model(
    study_model: dict[str, Any],
    *,
    output_dir: Path,
    figures: list[str],
    analysis_metrics: list[dict[str, Any]] | None = None,
    qa: dict[str, Any] | None = None,
    resolved_figure_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    updated = normalize_study_model(study_model)
    artifact_groups: dict[str, list[dict[str, Any]]] = {}
    for figure_path in figures:
        stem = _figure_artifact_key(figure_path)
        if not stem.strip():
            continue
        artifact_groups.setdefault(stem, []).append(
            {
                "path": literal_artifact_path(figure_path),
                "name": Path(figure_path).name,
                "format": Path(figure_path).suffix.lower().lstrip("."),
            }
        )
    grouped_artifacts = list(artifact_groups.values())
    queue = list(updated.get("figure_queue", []))
    figure_plan = resolved_figure_plan_from_payload(resolved_figure_plan)
    if figure_plan is not None:
        figure_plan = literal_figure_plan_artifacts(figure_plan)
        if figure_plan.selection_policy == "registered_single_curve":
            queue = [_queue_item_from_task(task) for task in figure_plan.tasks]
        outcome_by_id = {outcome.figure_id: outcome for outcome in figure_plan.outcomes}
        plan_task_ids = set(figure_plan.selected_figure_ids)
        impact_expansion = figure_plan.rule_id == "impact_metric" and not any(
            isinstance(figure, dict) and str(figure.get("id") or "") in plan_task_ids
            for figure in queue
        )
        if figure_plan.rule_id == "rheology_frequency_sweep":
            queued_ids = {
                str(figure.get("id") or "")
                for figure in queue
                if isinstance(figure, dict)
            }
            queue.extend(
                {
                    "id": task.figure_id,
                    "order": task.order,
                    "status": "planned",
                    "title": task.title,
                    "metric": task.y_metric,
                    "x_metric": task.x_metric,
                    "y_metric": task.y_metric,
                    "default_template": task.template,
                    "resolved_from_figure_plan": True,
                }
                for task in figure_plan.tasks
                if task.figure_id not in queued_ids
            )
        ready_ids = set(figure_plan.ready_figure_ids)
        for figure in queue:
            if not isinstance(figure, dict):
                continue
            figure_id = str(figure.get("id") or "")
            outcome = outcome_by_id.get(figure_id)
            if outcome is not None:
                figure["status"] = (
                    "rendered" if figure_id in ready_ids else "planned"
                )
                figure["artifacts"] = _artifact_records(outcome.artifacts)
            elif impact_expansion and figure_id == "impact_strength_by_sample":
                figure["status"] = "rendered" if figure_plan.complete else "planned"
                figure["resolved_figure_ids"] = list(figure_plan.selected_figure_ids)
                figure["artifacts"] = [
                    artifact
                    for outcome in figure_plan.outcomes
                    for artifact in _artifact_records(outcome.artifacts)
                ]
            else:
                figure["status"] = "planned"
                figure["artifacts"] = []
                figure.pop("resolved_figure_ids", None)
        updated["figure_queue"] = queue
        bound_paths = {
            artifact_path_key(path)
            for outcome in figure_plan.outcomes
            for path in outcome.artifacts
        }
        updated["run"] = {
            "output": literal_artifact_path(output_dir),
            "figure_artifacts": [
                artifact for group in grouped_artifacts for artifact in group
            ],
            "unbound_figure_artifacts": [
                artifact
                for group in grouped_artifacts
                for artifact in group
                if artifact_path_key(str(artifact["path"]))
                not in bound_paths
            ],
            "artifact_binding_policy": "resolved_figure_plan",
            "resolved_figure_plan": figure_plan.to_payload(),
            "analysis_metrics": analysis_metrics or [],
            "qa": qa or {},
        }
        return updated
    bindable_figures = [figure for figure in queue if isinstance(figure, dict)]
    normalized_ids = [
        _figure_artifact_key(str(figure["id"])) if figure.get("id") else ""
        for figure in bindable_figures
    ]
    # A known exact figure identity takes priority over legacy metric/stem
    # similarities. Never let one artifact satisfy competing scientific tasks.
    exact_keys = set(normalized_ids) & artifact_groups.keys()
    candidates: list[list[str]] = []
    for figure, normalized_id in zip(bindable_figures, normalized_ids, strict=True):
        if normalized_id in exact_keys:
            candidates.append([normalized_id])
            continue
        semantic_tokens = {
            token.casefold()
            for field in ("id", "metric", "y_metric")
            if (token := str(figure.get(field) or "").strip())
        }
        candidates.append([
            key for key in artifact_groups
            if key not in exact_keys and (
                (normalized_id and (key.endswith(normalized_id) or normalized_id.endswith(key)))
                or any(token in key for token in semantic_tokens)
            )
        ])
    if len(bindable_figures) == len(artifact_groups) == 1 and not candidates[0]:
        candidates[0] = list(artifact_groups)
    claims = Counter(key for keys in candidates for key in keys)
    bound_keys: set[str] = set()
    for figure, keys in zip(bindable_figures, candidates, strict=True):
        matched_key = keys[0] if len(keys) == 1 and claims[keys[0]] == 1 else None
        artifacts = artifact_groups[matched_key] if matched_key is not None else []
        if matched_key is not None:
            bound_keys.add(matched_key)
        figure["status"] = "rendered" if artifacts else "planned"
        figure["artifacts"] = artifacts
    updated["figure_queue"] = queue
    unbound_artifacts = [
        artifact
        for key, group in artifact_groups.items()
        if key not in bound_keys
        for artifact in group
    ]
    updated["run"] = {
        "output": literal_artifact_path(output_dir),
        "figure_artifacts": [
            artifact for group in grouped_artifacts for artifact in group
        ],
        "unbound_figure_artifacts": unbound_artifacts,
        "artifact_binding_policy": "stable_figure_id_or_unbound",
        "analysis_metrics": analysis_metrics or [],
        "qa": qa or {},
    }
    return updated


def _queue_item_from_task(task: FigureTask) -> dict[str, Any]:
    binding = task.metric_binding
    x_metric: str | None
    y_metric: str | None
    if isinstance(binding, CartesianMetricBinding):
        x_metric = binding.x_metric
        y_metric = binding.y_metric
    else:
        x_metric = task.x_metric
        y_metric = task.y_metric
    if not isinstance(x_metric, str) or not isinstance(y_metric, str):
        raise ValueError(
            "Registered single-curve FigurePlan tasks require Cartesian metrics."
        )
    return {
        "id": task.figure_id,
        "order": task.order,
        "status": "planned",
        "title": task.title,
        "metric": y_metric,
        "x_metric": x_metric,
        "y_metric": y_metric,
        "default_template": task.template,
        "resolved_from_figure_plan": True,
    }


def _artifact_records(paths: tuple[str, ...]) -> list[dict[str, Any]]:
    return [
        {
            "path": literal_artifact_path(path),
            "name": Path(path).name,
            "format": Path(path).suffix.lower().lstrip("."),
        }
        for path in paths
    ]
