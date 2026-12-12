"""Create and execute the public one-step project route."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypedDict
from sciplot_core.foundation.json_values import json_safe
from sciplot_core.output_contract import REQUEST_DELIVERY_ROOT_KEY
from sciplot_core.policy import AUTOPLOT_RENDER_OPTIONS
from sciplot_core.delivery.contracts import DEFAULT_EXPORT_FORMATS_POLICY
from sciplot_core.plan_admission import request_fields_from_verified_plan
from sciplot_core.request_contract import normalize_render_options

from sciplot_core.workflow.project_state import (
    _next_run_dir,
    _one_step_project_dir,
)

from sciplot_core.workflow.request_run import (
    run_request,
)
from sciplot_core.workflow.scientific_source_resolution import previous_workflow_request


if TYPE_CHECKING:
    from sciplot_core.plan_preview import PlanPreviewResolution


class _RequestContext(TypedDict, total=False):
    _incoming_request: dict[str, Any]
    _previous_request: dict[str, Any]
    _observed_plan: PlanPreviewResolution


def run_one_step(
    input_path: Path,
    *,
    output_root: Path,
    project_name: str | None = None,
    delivery_root: Path | None = None,
    rule_id: str | None = None,
    template: str | None = None,
    _observed_plan: PlanPreviewResolution | None = None,
) -> dict[str, Any]:
    input_path = input_path.expanduser().resolve()
    output_root = output_root.expanduser().resolve()
    if rule_id is not None and (
        not isinstance(rule_id, str) or not rule_id or rule_id.strip() != rule_id
    ):
        raise ValueError("Autoplot rule_id must be one non-empty canonical identifier.")
    fields = {}
    if _observed_plan is not None:
        verified = _observed_plan.payload
        options = verified.get("source_options", {})
        if ("categorical_binding" in options or "summary_statistic" in options
                or (verified.get("data_mapping") or {}).get("mapping_shape") == "replicates"):
            raise ValueError(
                "Autoplot cannot execute this approved categorical or replicate selection. "
                "Use the original task route to preserve the selected scientific method."
            )
        fields = request_fields_from_verified_plan(input_path, dict(verified))
        fields.pop(REQUEST_DELIVERY_ROOT_KEY, None)
    project_dir = _one_step_project_dir(input_path, output_root, project_name)
    request_path = project_dir / "plot_request.json"
    from sciplot_core.workflow.project_requests import next_project_run, recognized_project

    registered = project_dir.is_dir() and recognized_project(request_path)
    previous = previous_workflow_request(request_path)
    from sciplot_core.foundation.research_destination import require_data_destination
    if not registered:
        require_data_destination(project_dir)
    if delivery_root is not None and (previous or {}).get("delivery_output") != str(delivery_root.expanduser().resolve()):
        require_data_destination(delivery_root)
    if registered:
        run_dir = next_project_run(project_dir)
    else:
        project_dir.mkdir(parents=True, exist_ok=True)
        run_dir = _next_run_dir(project_dir)
    approved_render_options = fields.pop("render_options", {})
    request: dict[str, Any] = {
        "input": str(input_path),
        **fields,
        "recipe": "auto",
        "output": str(run_dir),
        "exports": list(DEFAULT_EXPORT_FORMATS_POLICY),
        "render_options": normalize_render_options({**AUTOPLOT_RENDER_OPTIONS, **approved_render_options}),
        "explicit_render_option_keys": sorted(approved_render_options),
    }
    if rule_id is not None:
        request["rule_id"] = rule_id
    if template is not None and str(template).strip():
        request["template"] = str(template).strip()
        request["explicit_template_selection"] = True
    if delivery_root is not None:
        request["delivery_output"] = str(delivery_root.expanduser().resolve())
    if not registered:
        request_path.write_text(
            json.dumps(json_safe(request), indent=2, ensure_ascii=False), encoding="utf-8"
        )
    context: _RequestContext = {}
    if registered:
        context["_incoming_request"] = request
    if previous is not None:
        context["_previous_request"] = previous
    if _observed_plan is not None:
        context["_observed_plan"] = _observed_plan
    try:
        manifest = run_request(request_path, _new_creation=True, **context)
    except ValueError as exc:
        status_path = run_dir / "one_step_status.json"
        if not status_path.exists():
            raise
        status = json.loads(status_path.read_text(encoding="utf-8"))
        return {
            "kind": "sciplot_one_step_result",
            "status": status.get("state") or "needs_rule_repair",
            "project_dir": str(project_dir),
            "request_path": str(request_path),
            "run_output": str(run_dir),
            "one_step": status,
            "error": str(exc),
        }
    return {
        "kind": "sciplot_one_step_result",
        "status": manifest.get("state") or "needs_rule_repair",
        "project_dir": str(project_dir),
        "request_path": str(request_path),
        "run_output": str(run_dir),
        "one_step": manifest.get("one_step", {}),
        "manifest": manifest,
    }
