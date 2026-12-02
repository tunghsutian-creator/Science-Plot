"""The editor’s selection, native view and typed requests for a standalone archive."""

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal

from sciplot_core.delivery.install import install_new_delivery
from sciplot_core.foundation.json_io import read_json_object
from sciplot_core.foundation.research_destination import require_data_destination
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.paths import is_standalone_project
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from sciplot_core.project_lifecycle.project_file_handoff import project_file_handoff
from sciplot_core.project_lifecycle.project_file_summary import (
    _summarize, figure_choices, prepared_archive_handoff, saved_project_file_entries, saved_project_file_figure,
)
from sciplot_core.project_store.runtime import project_runtime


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
            service.render(root)
        build = read_json_object(native.with_name("build.json"))
        if (build is None or build.get("ir_hash") != ir_hash
                or not isinstance(build.get("document_sha256"), str)):
            raise EngineError("project_file_view_unavailable", "The native view does not match the saved figure.")
    spec = figure_spec(document)
    ticks = {axis["id"]: {"mode": "automatic"} if axis.get("ticks_mode") == "automatic" else axis["ticks"]
             for view in spec["views"] for axis in view["axes"]}
    choices = figure_choices(session, entries, selected=document) if include_choices else []
    exact_scalar_grid = any(mark["type"] == "scalar_grid" for view in spec["views"] for layer in view["layers"]
                            for mark in layer["marks"])
    return ({"project_id": session.project_id, "project_file": str(session.path), "figures": choices,
            "figure_count": len(entries),
            **{key: document[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash")},
            "revision_token": RevisionToken.of(document), "edit_targets": _summarize(session, document)["edit_targets"],
            "axis_ticks": ticks, "domain_semantics": spec.get("domain_semantics"),
            **({"exact_scalar_grid": True} if exact_scalar_grid else {})}, native, build["document_sha256"])


def export_archive_figure(service: PlotService, path: Path, output: Path, *, export_format: Literal["pdf", "tiff_300"],
                          project_id: str, revision: RevisionToken, saved_revision: bool = False) -> None:
    """Publish a typed handoff to one exact filename, without overwriting."""
    output = require_data_destination(output.parent) / output.name
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    with TemporaryDirectory(prefix=".sciplot-export-", dir=output.parent) as temporary:
        result = project_file_handoff(
            service, path, {"plot_id": revision.plot_id, "revision": revision.revision,
                            "formats": [export_format], "output_dir": str(Path(temporary) / "handoff"),
                            **({"saved_revision": True} if saved_revision else {})},
            expected_project_id=project_id, expected_revision=revision)
        [exported] = result["exports"]
        install_new_delivery(Path(exported["path"]), output)
