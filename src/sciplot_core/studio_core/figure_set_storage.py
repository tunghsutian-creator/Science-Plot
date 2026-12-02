"""Commit complete native figure sets through the immutable project repository."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sciplot_core.figure_plan.plan import resolved_figure_plan_from_payload
from sciplot_core.figure_plan.artifact_locations import artifact_path_key
from sciplot_core.foundation.source_locations import resolve_source_path
from sciplot_core.studio_figure_set_contract import (
    STUDIO_FIGURE_SET_KIND, STUDIO_FIGURE_SET_LEGACY_VERSION, STUDIO_FIGURE_SET_TASK_VERSION,
)
from sciplot_core.studio_core.json_files import _read_json
from sciplot_core.studio_core.figure_task_evidence import (
    figure_task_from_registry_entry, validate_figure_registry_against_plan, validate_veusz_spec_figure_task,
)
from sciplot_core.studio_core.registry_state import _veusz_spec_path


def _validate_staged_figure_set_task_evidence(
    *,
    project_dir: Path,
    replacements: list[dict[str, Any]],
    registry: dict[str, Any],
) -> None:
    """Reject task/plan/path/spec splits before the first replacement."""

    version = registry.get("version")
    if version == STUDIO_FIGURE_SET_LEGACY_VERSION:
        if registry.get("resolved_figure_plan") is not None or any(
            isinstance(entry, dict) and "resolved_figure_task" in entry
            for entry in registry.get("figures", [])
        ):
            raise RuntimeError(
                "studio_figure_task_mismatch: legacy v1 registry cannot carry "
                "task-aware evidence."
            )
        return
    if version != STUDIO_FIGURE_SET_TASK_VERSION:
        raise RuntimeError(
            "studio_figure_task_mismatch: figure-set registry version is unsupported."
        )
    try:
        plan = resolved_figure_plan_from_payload(registry.get("resolved_figure_plan"))
        if plan is None:
            raise ValueError("missing resolved FigurePlan")
        validate_figure_registry_against_plan(registry, plan)
    except (TypeError, ValueError) as exc:
        raise RuntimeError(
            "studio_figure_task_mismatch: task-aware registry does not contain "
            "one exact selected FigurePlan."
        ) from exc

    staged_by_target = {
        artifact_path_key(str(item["target"])): Path(str(item["staged"]))
        for item in replacements
    }
    entries = registry.get("figures")
    assert isinstance(entries, list)
    outcomes = {outcome.figure_id: outcome for outcome in plan.outcomes}
    for entry in entries:
        assert isinstance(entry, dict)
        try:
            task = figure_task_from_registry_entry(entry, required=True)
        except (TypeError, ValueError) as exc:
            raise RuntimeError(str(exc)) from exc
        assert task is not None
        document = Path(str(entry.get("document") or "")).expanduser().resolve()
        expected_document = (
            project_dir / "studio" / "document.vsz"
            if task.figure_id == plan.primary_figure_id
            else project_dir / "studio" / "figures" / f"{task.document_stem}.vsz"
        ).resolve()
        expected_spec = _veusz_spec_path(expected_document).resolve()
        spec = Path(str(entry.get("spec") or "")).expanduser().resolve()
        document_key = artifact_path_key(document)
        spec_key = artifact_path_key(spec)
        if (document_key != artifact_path_key(expected_document)
                or spec_key != artifact_path_key(expected_spec)):
            raise RuntimeError(
                "studio_figure_task_mismatch: figure registry paths do not "
                f"match task `{task.figure_id}`."
            )
        outcome = outcomes[task.figure_id]
        if entry.get("status") == "ready":
            outcome_artifacts = tuple(
                artifact_path_key(value) for value in outcome.artifacts
            )
            if outcome.status != "editable" or outcome_artifacts != (
                document_key,
                spec_key,
            ):
                raise RuntimeError(
                    "studio_figure_task_mismatch: editable outcome paths do not "
                    f"match task `{task.figure_id}`."
                )
            spec_source = staged_by_target.get(spec_key)
            if spec_source is None:
                spec_source = resolve_source_path(spec)
            if not spec_source.is_file():
                raise RuntimeError(
                    "studio_figure_task_mismatch: ready figure spec is missing "
                    f"for task `{task.figure_id}`."
                )
            validate_veusz_spec_figure_task(
                _read_json(spec_source),
                expected=task,
                source=f"staged Studio figure `{task.figure_id}` Veusz spec",
            )
        elif entry.get("status") == "unavailable":
            if outcome.status != "unavailable":
                raise RuntimeError(
                    "studio_figure_task_mismatch: unavailable registry entry "
                    f"does not match task `{task.figure_id}` outcome."
                )
        else:
            raise RuntimeError(
                "studio_figure_task_mismatch: figure registry status is unsupported."
            )
