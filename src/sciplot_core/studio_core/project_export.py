"""Export and publish one current managed document for CLI, Intake and Qt."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from sciplot_core.foundation.json_values import json_safe
from sciplot_core.studio_core.request_paths import _canonical_publish_paths

if TYPE_CHECKING:
    from sciplot_core.semantic_sources.scientific_source_models import ResolvedScientificSource


@dataclass(frozen=True)
class ProjectExportResult:
    """Immutable boundary snapshot; callers receive independent JSON projections."""

    document_sha256: str
    ready_to_use: bool
    _export_json: str
    _run_json: str

    @property
    def export_payload(self) -> dict[str, Any]:
        return cast(dict[str, Any], json.loads(self._export_json))

    @property
    def run_payload(self) -> dict[str, Any]:
        return cast(dict[str, Any], json.loads(self._run_json))

    @property
    def exports(self) -> list[dict[str, Any]]:
        run = self.run_payload
        exports = run.get("exports")
        return exports if isinstance(exports, list) else self.export_payload["exports"]


def export_project_document(
    *,
    project_dir: Path,
    formats: list[str],
    request_path: Path | None = None,
    document_path: Path | None = None,
    expected_binding: dict[str, Any] | None = None,
    _stress_relaxation_source: ResolvedScientificSource | None = None,
) -> ProjectExportResult:
    """Publish the saved current document once, without regenerating its data."""

    project, request, document = _canonical_publish_paths(
        project_dir=project_dir,
        request_path=request_path or project_dir / "plot_request.json",
        document_path=document_path or project_dir / "studio" / "document.vsz",
    )
    from sciplot_core.studio_core.project_publication_commands import publish_project_exports

    run = publish_project_exports(project_dir=project, request_path=request,
                                  document_path=document, formats=formats, expected_binding=expected_binding,
                                  **({"_stress_relaxation_source": _stress_relaxation_source}
                                     if _stress_relaxation_source is not None else {}))
    exported = {"kind": "sciplot_studio_export", "document": str(document),
                "document_sha256": run["document_sha256"],
                "exports": run["exports"]}
    return ProjectExportResult(
        document_sha256=exported["document_sha256"],
        ready_to_use=run.get("ready_to_use") is True,
        _export_json=json.dumps(json_safe(exported), ensure_ascii=False),
        _run_json=json.dumps(json_safe(run), ensure_ascii=False),
    )


def verify_project_delivery(
    project_dir: Path, delivery: object, *, expected_manifest: dict[str, Any],
) -> dict[str, Any]:
    """Review the Studio publisher's exact host delivery without creating views.

    Studio publishes beside the project, rather than below each run. A managed
    relocation keeps recorded locators and uses only its already-bound host cap.
    """
    from sciplot_core.delivery import verify_delivery_package
    from sciplot_core.foundation.canonical_paths import canonical_path
    from sciplot_core.output_contract import requested_delivery_root
    from sciplot_core.project_host_factory import project_store
    from sciplot_core.project_store.runtime import project_runtime

    project = canonical_path(project_dir)
    if not (project / ".sciplot_store").exists():
        return verify_delivery_package(delivery, expected_manifest=expected_manifest,
            expected_root=requested_delivery_root(expected_manifest, run_output=project))
    store = project_store(project)
    snapshot = store.snapshot()
    with project_runtime(store, generation=snapshot["generation"]):
        return verify_delivery_package(delivery, expected_manifest=expected_manifest,
            expected_root=store.locations.get("delivery", project / "delivery"))


__all__ = ["ProjectExportResult", "export_project_document", "verify_project_delivery"]
