"""The editor’s selection, native view and typed requests for a standalone archive."""

from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal

from sciplot_core.delivery.install import install_new_delivery
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.foundation.json_io import read_json_object
from sciplot_core.foundation.research_destination import require_data_destination
from sciplot_core.plot_backends.managed import compiler_identity
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.paths import is_standalone_project
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from sciplot_core.project_lifecycle.project_file_handoff import project_file_handoff
from sciplot_core.project_lifecycle.project_file_summary import (
    _summarize, figure_choices, prepared_archive_handoff, saved_project_file_entries, saved_project_file_figure,
)
from sciplot_core.project_store.runtime import project_runtime


@dataclass(frozen=True)
class ArchiveNativeView:
    """The exact native artifact from one open editor's private project session."""

    session: ProjectFileSession
    owner: AttachedProjectRepository
    document: dict[str, Any]
    native: Path
    sha256: str
    compiler: dict[str, str] | None

    def _matches(self, path: Path, project_id: str, revision: RevisionToken, *, exact: bool = False) -> bool:
        target = path.expanduser()
        return (self.session.path == target.parent.resolve() / target.name and self.session.project_id == project_id
                and RevisionToken.of(self.document) == revision and self.session.matches_path(target, exact=exact))

    def require_current_observation(self, path: Path, project_id: str, revision: RevisionToken) -> None:
        # This is the current-window identity fence, not a new archive read or an export/CAS witness.
        if not self._matches(path, project_id, revision):
            raise ValueError("当前图或项目已更改；请关闭检查窗口并重新读取。")

    def selected(self, path: Path, project_id: str, revision: RevisionToken) -> tuple[
        ProjectFileSession, AttachedProjectRepository, dict[str, Any],
    ] | None:
        if self.compiler is None or not self._matches(path, project_id, revision, exact=True):
            return None
        if file_sha256(self.native) != self.sha256:
            raise EngineError("managed_external_mutation", "The audited open native artifact changed.")
        if compiler_identity() != self.compiler:
            return None  # A new runtime needs the normal cold handoff.
        return self.session, self.owner, self.document

    def confirm_before_install(self, path: Path) -> None:
        if (not self.session.matches_path(path, exact=True) or compiler_identity() != self.compiler
                or file_sha256(self.native) != self.sha256):
            raise EngineError("figure_handoff_revision_conflict", "The archive or its audited native view changed during export.")


def editor_target_path(path: Path, figure_id: str | None) -> Path:
    expanded = path.expanduser()
    if is_standalone_project(expanded):
        # The archive owner must see and reject aliases rather than resolve them.
        return expanded
    if figure_id is not None:
        raise ValueError("--figure 只用于 .sciplot 项目文件。")
    return expanded.resolve()


def _require_project(expected: str | None, actual: str) -> None:
    if expected is not None and expected != actual:
        raise ValueError("这个路径上的项目已被替换。请关闭窗口，再打开要编辑的项目。")


def _standalone_source_delivery(document: dict[str, Any]) -> bool:
    from sciplot_core.panel_assembly.archive_source_data import supports_figure_source_data

    return supports_figure_source_data(document, standalone=True)


def archive_plot_view(service: PlotService, session: ProjectFileSession, figure_id: str | None, *,
                      expected_project_id: str | None,
                      include_choices: bool = True) -> tuple[dict[str, Any], Path | None, str | None]:
    """Return choices or one private native view owned by the caller's session."""
    _require_project(expected_project_id, session.project_id)
    entries = saved_project_file_entries(session)
    if not entries and figure_id is None:
        prepared = prepared_archive_handoff(session)
        if prepared is not None:
            return prepared, None, None
        from sciplot_core.panel_assembly.service import compose

        if compose({"action": "archive-list", "project_file": str(session.path)})["pages"]:
            return {"project_id": session.project_id, "figures": []}, None, None
    try:
        owner, document = saved_project_file_figure(session, figure_id, entries=entries)
    except EngineError as exc:
        if figure_id is not None or exc.reason_code != "project_file_figure_ambiguous":
            raise
        return {"project_id": session.project_id, "figures": exc.repair["figures"]}, None, None

    root = owner.attachment.root
    with project_runtime(session.store):
        native, ir_hash, missing = service.native_view_state(root)
        if not native.is_relative_to(session.store.root):
            raise EngineError("project_file_view_unavailable", "The figure has no private native artifact.")
        if missing:
            # The attached renderer can reproduce the committed native artifact
            # in this disposable workspace without exporting or updating the archive.
            service.materialize_native_view(root)
        build = read_json_object(native.with_name("build.json"))
        if (build is None or build.get("ir_hash") != ir_hash
                or not isinstance(build.get("document_sha256"), str)):
            raise EngineError("project_file_view_unavailable", "The native view does not match the saved figure.")
    spec = figure_spec(document)
    compiler = build.get("compiler_identity")
    view = ArchiveNativeView(session, owner, document, native, build["document_sha256"],
                             compiler if isinstance(compiler, dict) else None)
    ticks = {axis["id"]: {"mode": "automatic"} if axis.get("ticks_mode") == "automatic" else axis["ticks"]
             for view in spec["views"] for axis in view["axes"]}
    choices = figure_choices(session, entries, selected=document) if include_choices else []
    exact_scalar_grid = any(mark["type"] == "scalar_grid" for view in spec["views"] for layer in view["layers"]
                            for mark in layer["marks"])
    summary = _summarize(session, document)
    from sciplot_core.panel_assembly.archive_flexural_rows import flexural_source_role

    flexural = flexural_source_role(document, spec, [layer for view in spec["views"] for layer in view["layers"]
                                                     if layer.get("visible", True)])
    return ({"project_id": session.project_id, "project_file": str(session.path), "figures": choices,
            "figure_count": len(entries),
            **{key: document[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash")},
            "revision_token": RevisionToken.of(document), "edit_targets": summary["edit_targets"],
            **{key: summary[key] for key in ("stress_relaxation_report", "curve_trace_targets", "frequency_terminal_report", "grouped_replicate_report")
               if key in summary},
            "axis_ticks": ticks, "domain_semantics": spec.get("domain_semantics"), "native_export_view": view,
            "supports_figure_source_data": _standalone_source_delivery(document),
            **({"flexural_source_role": flexural} if flexural else {}),
            **({"exact_scalar_grid": True} if exact_scalar_grid else {})}, native, build["document_sha256"])


def export_archive_figure(
    service: PlotService, path: Path, output: Path, *, export_format: Literal["pdf", "tiff_300", "pdf_and_tiff", "pdf_and_source_data"],
    project_id: str, revision: RevisionToken, saved_revision: bool = False,
    view: ArchiveNativeView | None = None,
) -> None:
    """Publish one exact export or a physical-format pair, without overwriting."""
    output = require_data_destination(output.parent) / output.name
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    formats = (["pdf", "tiff_300"] if export_format == "pdf_and_tiff" else
               ["pdf", "source_data"] if export_format == "pdf_and_source_data" else [export_format])
    selected = view.selected(path, project_id, revision) if view is not None and not saved_revision else None
    with TemporaryDirectory(prefix=".sciplot-export-", dir=output.parent) as temporary:
        staged = Path(temporary) / "handoff"
        result = project_file_handoff(
            service, path, {"plot_id": revision.plot_id, "revision": revision.revision,
                            "formats": formats, "output_dir": str(staged),
                            **({"saved_revision": True} if saved_revision else {})},
            expected_project_id=project_id, expected_revision=revision,
            **({"selection": selected} if selected is not None else {}))
        if selected is not None:
            assert view is not None
            view.confirm_before_install(path)
        if len(formats) > 1:
            install_new_delivery(staged, output)
        else:
            [exported] = result["exports"]
            install_new_delivery(Path(exported["path"]), output)
