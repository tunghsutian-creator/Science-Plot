"""Model-free creation and publication shared by CLI, tasks and MCP."""

from __future__ import annotations

from pathlib import Path
from collections.abc import Callable
from typing import Any

from sciplot_core.foundation.json_io import atomic_write_json
from sciplot_core.task_semantic_owner import managed_task_call
from sciplot_core.source_tables.read_session import with_table_reads
from sciplot_core.output_contract import (
    REQUEST_DELIVERY_ROOT_KEY,
    UserOutputLayout,
    resolve_user_output_layout,
)
from sciplot_core.foundation.source_tree import source_tree_sha256
from sciplot_core.plan_preview import PlanPreviewResolution, resolve_expected_plan
from sciplot_core.semantic_sources.scientific_source_models import ResolvedScientificSource
from sciplot_core.studio_core.project_export import export_project_document
from sciplot_core.project_lifecycle.figure_observation import resolve_project_path
from sciplot_core.foundation.canonical_paths import canonical_path
from sciplot_core.studio_core.project_receipt import project_receipt
from sciplot_core.studio_core.studio_prepare import prepare_studio_document


def require_new_layout(layout: UserOutputLayout) -> None:
    from sciplot_core.foundation.research_destination import require_data_destination
    for path in (layout.delivery_root, layout.workspace_root):
        canonical_path(path)
        if path.exists():
            raise ValueError(
                f"Project creation requires a new delivery and workspace: {path}. "
                "Inspect an existing project or choose a new output directory."
            )
        require_data_destination(path)


def _publish(payload: dict[str, Any], *,
             _stress_relaxation_source: ResolvedScientificSource | None = None) -> dict[str, Any]:
    published = export_project_document(
        project_dir=Path(payload["project_dir"]),
        request_path=Path(payload["request"]),
        document_path=Path(payload["document"]),
        formats=["pdf", "tiff_300"],
        **({"_stress_relaxation_source": _stress_relaxation_source} if _stress_relaxation_source is not None else {}),
    )
    run = published.run_payload
    payload = {**payload, "studio_run": run}
    if isinstance(run.get("figure_set"), dict):
        payload["figure_set"] = run["figure_set"]
    return project_receipt(payload, 0 if published.ready_to_use else 1)


@with_table_reads
@managed_task_call
def create_project(
    source: Path,
    *,
    expected_plan: dict[str, Any],
    output_dir: Path | None = None,
    on_prepared: Callable[[dict[str, Any]], None] | None = None,
    publish: bool = True,
    _creation_owner: str = "project",
    _observed_plan: PlanPreviewResolution | None = None,
) -> dict[str, Any]:
    source = canonical_path(source)
    if (expected_plan.get("rule_id") is not None
            and not isinstance(expected_plan["rule_id"], str)) or not isinstance(
                expected_plan.get("template"), str):
        raise ValueError("The expected plan has invalid rule/template identities.")
    layout = resolve_user_output_layout(source, requested_delivery_root=output_dir)
    direct = publish and on_prepared is None and _creation_owner == "project"
    if direct:
        from .managed_curve_creation import resume_curve_project

        recovered = resume_curve_project(source, expected_plan, layout)
        if recovered is not None:
            return recovered
    observed = resolve_expected_plan(
        source, expected_plan, rule_id=expected_plan.get("rule_id"),
        template=expected_plan.get("template"), observed=_observed_plan,
    )
    verified = dict(observed.payload)
    if publish and verified["rule_id"] == "rheology_frequency_sweep":
        from .managed_frequency_creation import create_frequency_project

        managed = create_frequency_project(source, verified, layout, require_new=require_new_layout,
                                           owner=_creation_owner, scientific_source=observed.scientific_source)
        if managed is not None:
            return managed
    if direct:
        from .managed_curve_creation import create_curve_project

        managed = create_curve_project(source, verified, layout, scientific_source=observed.scientific_source,
                                       require_new=require_new_layout)
        if managed is not None:
            return managed
    require_new_layout(layout)
    canonical_path(layout.workspace_root.parent)
    layout.workspace_root.parent.mkdir(parents=True, exist_ok=True)
    # Only initial namespace creation needs a separate claim. All recognized
    # project mutations use the short ProjectStore lease and observed baseline.
    layout.workspace_root.mkdir(mode=0o700, exist_ok=False)
    claimed = layout.workspace_root.lstat()
    if layout.delivery_root.exists():
        raise ValueError("The requested new delivery was occupied before project creation.")
    if "data_mapping" in verified or "source_options" in verified:
        payload = _prepare_mapped_project(source, verified=verified, layout=layout,
                                          scientific_source=observed.scientific_source)
    else:
        payload = prepare_studio_document(
            source, output_root=layout.workspace_root / "projects",
            delivery_root=layout.delivery_root, rule_id=observed.payload["rule_id"],
            template=observed.payload["template"], _scientific_source=observed.scientific_source,
        )
    identity = observed.payload["preview_identity"]
    assert identity is not None  # The admission above rejects an unbound preview.
    if source_tree_sha256(source) != identity["source_tree_sha256"]:
        raise ValueError(
            "Source changed during project preparation. The candidate is preserved; "
            "no delivery was published. Start a new source-bound plan."
        )
    if on_prepared is not None:
        on_prepared({key: payload[key] for key in ("project_dir", "document", "request")})
    canonical_path(layout.workspace_root)
    current = layout.workspace_root.lstat()
    if (current.st_dev, current.st_ino) != (claimed.st_dev, claimed.st_ino):
        raise ValueError("The new workspace namespace changed identity during preparation.")
    if not publish:
        return {"kind": "sciplot_project_prepared_result", "version": 1, "status": "prepared",
                **{key: payload[key] for key in ("project_dir", "document", "request")},
                "ready_to_use": False, "export_performed": False}
    if layout.delivery_root.exists():
        raise ValueError("The requested new delivery was occupied during private preparation.")
    if verified["rule_id"] == "rheology_stress_relaxation" and observed.scientific_source is not None:
        return _publish(payload, _stress_relaxation_source=observed.scientific_source)
    return _publish(payload)


def _prepare_mapped_project(
    source: Path, *, verified: dict[str, Any], layout: UserOutputLayout,
    scientific_source: ResolvedScientificSource | None,
) -> dict[str, Any]:
    """Enter the existing canonical-request Studio route with confirmed lineage."""

    project = layout.workspace_root / "projects" / source.stem
    request = request_from_verified_plan(source, verified=verified, project_dir=project, delivery_root=layout.delivery_root)
    project.mkdir(parents=True, exist_ok=False)
    request_path = project / "plot_request.json"
    atomic_write_json(request_path, request)
    if verified["rule_id"] == "rheology_stress_relaxation":
        return prepare_studio_document(request_path, rule_id=verified["rule_id"], template=verified["template"],
                                       _scientific_source=scientific_source)
    return prepare_studio_document(request_path, _new_creation=True, _scientific_source=scientific_source)


def request_from_verified_plan(source: Path, *, verified: dict[str, Any], project_dir: Path,
                               delivery_root: Path) -> dict[str, Any]:
    """Recover confirmed scientific choices without allocating or writing a project."""

    from sciplot_core.plan_admission import request_fields_from_verified_plan

    return {
        **request_fields_from_verified_plan(source, verified),
        "output": str(project_dir / "runs" / "run_001"),
        REQUEST_DELIVERY_ROOT_KEY: str(delivery_root),
    }


@with_table_reads
def export_project(project: Path) -> dict[str, Any]:
    root = resolve_project_path(project)
    # resolve_project_path requires the saved canonical document. Export owns
    # its exact-current audit and native adoption; preparation would clone an
    # older generation or reject a legitimate manual native save beforehand.
    payload = {"project_dir": str(root), "request": str(root / "plot_request.json"),
               "document": str(root / "studio/document.vsz")}
    result = _publish(payload)
    return {
        **result, "kind": "sciplot_project_export_result",
        "status": "exported" if result["studio_run"]["ready_to_use"] else "blocked",
    }
