"""Save the standard measured frequency FigurePlan as one editable project."""

from pathlib import Path
from typing import Any

from sciplot_core.task_errors import TaskControlError

RULE = "rheology_frequency_sweep"


def save_frequency_campaign(root: Path, state: dict[str, Any], target: Path) -> None:
    from sciplot_core.plot_backends.figure_plan import capability_profile
    from sciplot_core.project_commands import SourceTreeRead
    from sciplot_core.project_lifecycle.project_file_managed_group import project_file_create_managed_group
    from sciplot_core.semantic import classify_source
    from sciplot_core.semantic_sources.rheology_sweep_domain import ResolvedRheologySweepDomain
    from sciplot_core.semantic_sources.scientific_source import resolve_scientific_source
    from sciplot_core.study_model import experiment_recommendation_payload, study_model_from_request
    from sciplot_core.task_planning import assert_source_current
    from sciplot_core.task_storage import save_task
    from sciplot_core.workflow.frequency_managed_requests import prepare_frequency_requests

    source = Path(state["request"]["source"])
    expected = state["source_sha256"]
    if target.is_relative_to(source):
        raise TaskControlError("invalid_project_file_target", "Choose a project file outside its original input folder.")
    figures = {item["id"]: item["title"] for item in experiment_recommendation_payload(rule_id=RULE)["figure_queue"]}
    ids = tuple(figures)
    original = SourceTreeRead(str(source), expected)

    def prepare() -> dict[str, dict[str, Any]]:
        assert_source_current(state)
        standard = {"rule_id": RULE}
        study = study_model_from_request(request=standard, semantic=classify_source(source, requested_rule_id=RULE),
                                         input_path=source)
        observation = resolve_scientific_source(source, rule_id=RULE, request=standard, template="point_line",
                                                study_model=study)
        plan = observation.figure_plan if observation is not None else None
        if (observation is None or observation.source_sha256 != expected or plan is None
                or plan.selected_figure_ids != ids or plan.primary_figure_id != ids[0]):
            raise TaskControlError("frequency_managed_candidates_unavailable",
                                   "Select a supported complete standard measured mean frequency sweep with four verified metrics.")
        domain = observation.require_domain(ResolvedRheologySweepDomain)
        prepared = prepare_frequency_requests(domain, plan, task_root=root, project_file=target)
        return dict(zip(ids, prepared.requests, strict=True))

    result = project_file_create_managed_group(target, idempotency_key=str(root),
        request_identity={"kind": "standard_frequency_mean_v1", "original": original.to_payload()},
        figure_ids=ids, prepare=prepare, capabilities=capability_profile(), source_tree=original, catalog_names=figures)
    first = result["figures"][0]
    result.update(primary_figure_id=ids[0], export_performed=False, ready_to_use=False,
                  next_step={"action": "project.open", "arguments": first["open_arguments"]})
    state.pop("blocker", None)
    state.update(status="complete", phase="finished", result=result)
    save_task(root, state)
