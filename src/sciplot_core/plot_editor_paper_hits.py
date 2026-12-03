"""Read the exact native scientific occurrence on one saved paper page."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from PyQt6 import QtWidgets

from sciplot_core.panel_assembly.archive import hold_selected_panel
from sciplot_core.panel_assembly.archive_selection import PageFigureReader, selected_panel_inputs
from sciplot_core.panel_assembly.document import archive_figure_binding
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.panel_assembly.export import _native_mm
from sciplot_core.panel_assembly.native import managed_reflow_ir
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_editor_hit_inspector import install_hit_inspector
from sciplot_core.plot_editor_native_hit import native_hits
from sciplot_core.plot_editor_native_view import open_plot_view
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.project_file_mark_evidence import read_mark_evidence
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
from sciplot_core.project_store.runtime import project_read_window, project_runtime


@contextmanager
def held_paper_view(path: Path, expected_page: dict[str, Any], panel_id: str) -> Iterator[tuple]:
    """Compile exactly one reflowed, source-bound native document in a private directory."""
    with project_file_read_session(path, logical=True) as session, TemporaryDirectory(prefix="sciplot-panel-view-") as scratch:
        with session.store._validation_window():
            occurrence = hold_selected_panel(session, expected_page, panel_id=panel_id, policy="exact",
                                             reader=PageFigureReader(session))
            panel = occurrence.panel
            if panel["source"]["kind"] != "archive_figure":
                raise AssemblyError("assembly_panel_measurement_unavailable",
                                    "嵌入图片（包括裁剪图）没有可反查的实测数据。")
            if panel["crop"] is not None:
                raise AssemblyError("assembly_crop_kind", "不能检查没有原生几何可验证的裁剪图。")
            witness = occurrence.page.selected[panel_id]
            sealed = witness.envelope["document"]
            if archive_figure_binding(session.project_id, sealed) != panel["source"]["binding"]:
                raise AssemblyError("assembly_archive_source_stale", "所选面板已不对应原图修订。")
            owner = witness.owner
            width, height = _native_mm(*occurrence.solved_panel["content_mm"][2:])
            generation = witness.envelope["binding"].get("_semantic_project_generation")
            with project_runtime(session.store, generation), repository_scope(owner, capabilities=COMPATIBILITY_CAPABILITIES), owner.query_scope(owner.attachment.root), project_read_window():
                from sciplot_core.plot_engine.managed_state import require_inputs

                require_inputs(sealed, observe_bound_sources=True)
                _, _, _, ir = managed_reflow_ir(owner.attachment.root, witness.envelope, width, height, frozen_ir=witness.ir)
        compiler = ManagedVeuszCompiler(warm=False)
        try:
            native = compiler.compile_ir(ir, Path(scratch), preview=False)
        finally:
            compiler.close()
        if not session.matches_path(path, exact=True):
            raise AssemblyError("assembly_archive_changed", "归档在加载时已更改；请重新选择稿件面板。")
        yield session, occurrence, witness, ir, native, (width, height)


def inspect_paper_panel(parent: QtWidgets.QWidget, path: Path, expected_page: dict[str, Any], panel_id: str) -> None:
    with held_paper_view(path, expected_page, panel_id) as (session, occurrence, witness, ir, native, size):
        identity = selected_panel_inputs(occurrence)
        box = QtWidgets.QDialog(parent)
        box.resize(800, 660)
        box.setWindowTitle("检查稿件面板的实测证据")
        layout = QtWidgets.QVBoxLayout(box)
        revision = identity["source"]["binding"]["revision"]
        notice = QtWidgets.QLabel(f"{occurrence.page.name} / {identity['label'] or panel_id} · "
                                  f"封存版面 r{expected_page['revision']} / 图 r{revision}\n"
                                  f"按稿件面板尺寸重排 {size[0]:.2f} × {size[1]:.2f} mm；点击实测图形读取证据。")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        viewer = open_plot_view(None, Path(native["document"]), native["document_sha256"],
                                exact_scalar_grid=any(mark["type"] == "scalar_grid" for view in ir["views"]
                                    for layer in view["layers"] for mark in layer["marks"]))
        viewer.viewtoolbar.setParent(box)
        layout.addWidget(viewer, 1)

        def fence() -> None:
            if not session.matches_path(path, exact=True):
                raise AssemblyError("assembly_archive_changed", "归档在检视期间已改变；请重新打开面板。")

        def observe(hit: dict[str, Any]) -> dict[str, Any]:
            fence()
            with session.store._validation_window():
                receipt = read_mark_evidence(session, witness, hit)
            fence()
            return {**receipt, "panel": {"expected_page": identity["page_token"], "panel_id": panel_id}}

        def locate(_viewer, position):
            fence()
            return native_hits(viewer, ir, position)

        inspector = install_hit_inspector(viewer, locate, observe, parent=box, policy="exact")
        controls = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        controls.rejected.connect(box.reject)
        layout.addWidget(controls)
        try:
            box.show()
            page_width, page_height = viewer.document.pageSize(0, dpi=viewer.dpi, integer=False)
            viewport = viewer.maximumViewportSize()
            viewer.setZoomFactor(min(1.0, viewport.width() / page_width, viewport.height() / page_height))
            viewer.actionForceUpdate()
            inspector.set_enabled(True)
            box.exec()
        finally:
            inspector.set_enabled(False)
            viewer.close()
            box.deleteLater()
