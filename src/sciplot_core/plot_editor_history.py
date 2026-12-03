"""Exact archived native figures and original measurements, with separate style restoration."""

from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from subprocess import SubprocessError
from tempfile import TemporaryDirectory
from typing import Any

from PyQt6 import QtCore, QtWidgets

from sciplot_core.plot_editor_dialogs import archive_review_image, confirm
from sciplot_core.plot_editor_page_review import _pdf_picture
from sciplot_core.plot_editor_scalar import inspect_scalar_cells
from sciplot_core.plot_editor_presentation import editor_intent_address, release_native_approval
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.project_file_handoff import project_file_handoff


class ArchiveHistoryObservation(QtWidgets.QDialog):
    """Read the actual old drawing and measured rows without enabling scientific rollback."""

    def __init__(self, parent: QtWidgets.QWidget, path: Path, project_id: str, row: dict[str, Any],
                 service: PlotService) -> None:
        super().__init__(parent)
        self._path, self._service = path, service
        self._token = row["revision_token"]
        self._scope = {"expected_project_id": project_id, "expected_revision": self._token}
        self.setWindowTitle(f"已保存的图形历史 · r{self._token['revision']}")
        self.resize(960, 720)
        layout = QtWidgets.QVBoxLayout(self)
        scope = service.open(path, self._token["plot_id"], description={"scope": "summary", **self._scope})
        current = scope["current_revision"]["revision"]
        facts = QtWidgets.QLabel(f"正在核对历史 r{self._token['revision']}；当前图为 r{current}。此处只读。要恢复科学数据，另用稿件版面的审核清单。")
        layout.addWidget(facts)
        if scope.get("scalar_cell_report", {}).get("targets"):
            self.scalar_cells = QtWidgets.QPushButton("读取此历史标量图的封存单元格…")
            self.scalar_cells.clicked.connect(lambda: inspect_scalar_cells(
                self, scope, lambda selector: service.open(path, self._token["plot_id"], description=selector)))
            layout.addWidget(self.scalar_cells)
        self.curves = QtWidgets.QComboBox()
        self.curves.setAccessibleName("历史图中的原始测量曲线")
        for layer, item in scope.get("curve_trace_targets", {}).items():
            self.curves.addItem(item["label"] or layer, layer)
        layout.addWidget(self.curves)
        reads = QtWidgets.QHBoxLayout()
        self.start = QtWidgets.QSpinBox()
        self.start.setPrefix("起点 ")
        self.start.setMaximum(2_147_483_647)
        self.start.setSingleStep(100)
        self.read = QtWidgets.QPushButton("读原始测量行")
        self.read.clicked.connect(self._read)
        self.read.setEnabled(self.curves.count() > 0)
        reads.addWidget(self.start)
        reads.addWidget(self.read)
        layout.addLayout(reads)
        self.rows = QtWidgets.QPlainTextEdit()
        self.rows.setAccessibleName("历史图原值、图上位置、物理行列、单位与原件 SHA")
        self.rows.setReadOnly(True)
        self.rows.setMaximumHeight(220)
        layout.addWidget(self.rows)
        self.native = QtWidgets.QLabel()
        self.native.setAccessibleName("已保存历史图的实际原生 PDF")
        self.native.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.native, 1)
        inspect = QtWidgets.QPushButton("在历史原生图中点选实测证据…")
        inspect.clicked.connect(self._inspect_native)
        layout.addWidget(inspect)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        self.restore = QtWidgets.QPushButton("只恢复样式…")
        self.restore.setEnabled(row["restorable"])
        buttons.addButton(self.restore, QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.curves.currentIndexChanged.connect(lambda: self.rows.clear())
        self._show_native()

    def _show_native(self) -> None:
        try:
            with TemporaryDirectory(prefix="sciplot-history-preview-") as temporary:
                result = project_file_handoff(self._service, self._path, {
                    **self._scope, "saved_revision": True, "plot_id": self._token["plot_id"],
                    "revision": self._token["revision"], "formats": ["pdf"],
                    "output_dir": str(Path(temporary).resolve() / "figure"),
                })
                [pdf] = result["exports"]
                image = _pdf_picture(pdf["path"], pdf["sha256"])
                self.native.setPixmap(image.scaled(850, 430, QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                                                  QtCore.Qt.TransformationMode.SmoothTransformation))
        except (OSError, ValueError, RuntimeError, KeyError, SubprocessError) as exc:
            self.native.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            self.native.setText(f"未显示该历史原生图：{exc}")

    def _inspect_native(self) -> None:
        from sciplot_core.panel_assembly.archive_selection import PageFigureReader
        from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
        from sciplot_core.plot_editor_hit_inspector import install_hit_inspector
        from sciplot_core.plot_editor_native_hit import native_hits
        from sciplot_core.plot_editor_native_view import open_plot_view
        from sciplot_core.project_lifecycle.contracts import RevisionToken
        from sciplot_core.project_lifecycle.project_file import open_project_file_observation
        from sciplot_core.project_lifecycle.project_file_mark_evidence import mark_evidence

        token = RevisionToken.from_payload(self._token)
        try:
            with open_project_file_observation(self._path) as session, session.archive_read_scope():
                if session.project_id != self._scope["expected_project_id"]:
                    raise ValueError("此路径已不是选定的研究项目。")
                reader = PageFigureReader(session)
                witness = reader.selected_figure(token, "exact")
                if witness.ir is None:
                    witness = reader.retained_witness(witness.owner, witness.envelope, token)
                ir = witness.ir
                with TemporaryDirectory(prefix="sciplot-history-hit-") as scratch:
                    assert ir is not None
                    with closing(ManagedVeuszCompiler(warm=False)) as compiler:
                        compiled = compiler.compile_ir(ir, Path(scratch), preview=False)
                    if not session.matches_path(session.path, exact=True):
                        raise ValueError("准备历史原生图时项目已更新，请重新选择。")
                    viewer_window = QtWidgets.QMainWindow(self, QtCore.Qt.WindowType.Window)
                    try:
                        viewer_window.setWindowTitle(f"历史原生图 · r{token.revision} · 只读")
                        viewer_window.resize(820, 620)
                        viewer = open_plot_view(viewer_window, Path(compiled["document"]), compiled["document_sha256"],
                                                exact_scalar_grid=bool(ir.get("scalar_grids")))
                        viewer_window.setCentralWidget(viewer)
                        inspector = install_hit_inspector(viewer, lambda widget, pos: native_hits(widget, ir, pos),
                            lambda hit: mark_evidence(self._path, **self._scope, policy="exact", reference=hit),
                            parent=viewer_window, policy="exact")
                        # Show the read-only sibling overlay, never the native graph's editing tools.
                        viewer_window.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
                        viewer_window.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
                        viewer_window._history_hit_inspector = inspector
                        viewer_window.show()
                        viewer.actionForceUpdate()
                        inspector.set_enabled(True)
                    except Exception:
                        viewer_window.deleteLater()
                        raise
        except (OSError, ValueError, RuntimeError, KeyError, SubprocessError) as exc:
            self.rows.setPlainText(f"未打开历史原生图的点选检查：{exc}")

    def _read(self) -> None:
        selector = {"scope": "curve_trace", "target": self.curves.currentData(), **self._scope}
        try:
            trace = self._service.open(self._path, self._token["plot_id"], description=selector)
            start, total = self.start.value(), trace["point_count"]
            if start >= total:
                raise ValueError(f"此曲线共 {total} 个观测点。")
            trace = self._service.open(self._path, self._token["plot_id"], description={
                **selector, "point_start": start, "point_end": min(start + 100, total)})
            lines = [f"严格对应历史 r{self._token['revision']} · 原始物理坐标从 0 开始。"]
            for axis, coordinate in trace["coordinates"].items():
                source = coordinate["original"]
                sheet = source["table_selection"]["sheet"] or "原始文本表"
                lines.append(f"{axis.upper()}：{source['file_name']} / {sheet} · 列 {source['column_index']}"
                             f" · {source['unit']} · SHA-256 {source['sha256']}")
            stack = trace.get("display_stack")
            if stack:
                unit = stack["units"]["y"]
                lines.append(f"纵向错位仅用于绘图。图上 Y 位置单位：{unit}。原始实测值仍按上列单位解读。")
                for heading, values in (("原始 Y", [p["original"]["y"]["value"] for p in trace["points"]]),
                                        ("图上 Y", [p["displayed"]["y"] for p in trace["points"]])):
                    finite = [value for value in values if value is not None]
                    if finite:
                        lines.append(f"本段{heading}范围：{min(finite):.8g} 至 {max(finite):.8g}。")
            lines.extend(" · ".join(f"{axis.upper()} 行 {value['row_index']}："
                                   + ("缺测" if value["value"] is None else str(value["value"]))
                                   for axis, value in p["original"].items())
                         + (f" · 图上 Y：{p['displayed']['y']}" if stack and p["displayed"]["y"] is not None
                            else " · 图上断点" if stack else "") for p in trace["points"])
            self.rows.setPlainText("\n".join(lines))
        except (OSError, ValueError, RuntimeError, KeyError, SubprocessError) as exc:
            self.rows.setPlainText(f"未显示原始历史数据：{exc}")


def archive_history_action(window: QtWidgets.QMainWindow, plot: Path, status: QtWidgets.QLabel,
                           current: Callable[[], dict[str, Any]], *, service: PlotService,
                           save: Callable[[dict[str, Any]], bool]) -> None:
    """Read an exact old revision; style restore keeps its existing save controls."""
    def open_history() -> None:
        selected = current()
        if "revision_token" not in selected:
            status.setText("请先处理当前草稿或待确认的保存，再选择当前可编辑的图。")
            return
        base = selected["revision_token"].to_payload()
        query = {"mode": "history", "plot_id": selected["plot_id"], "expected_project_id": selected["project_id"]}
        try:
            while True:
                history = service.rollback(plot, query)
                if history["revision_token"] != base:
                    raise ValueError("图已更新，请读取最新版本后核对历史。")
                rows = history["history"]
                if not rows:
                    status.setText("此图没有更早的已提交版本。")
                    return
                labels = [f"r{row['revision_token']['revision']} · " + (
                    "查看旧原值与图；不恢复样式" if not row["same_science"] else
                    "样式与当前相同" if row["same_presentation"] else "数据相同，可核对旧样式") for row in rows]
                more = history["next_before_revision"]
                if more is not None:
                    labels.append("查看更多历史…")
                chosen, accepted = QtWidgets.QInputDialog.getItem(
                    window, "图形历史", "选择要核对的版本", labels, editable=False)
                if not accepted:
                    return
                idx = labels.index(chosen)
                if idx == len(rows):
                    query["before_revision"] = more
                    continue
                row = rows[idx]
                break
            observation = ArchiveHistoryObservation(window, plot, selected["project_id"], row, service)
            try:
                if observation.exec() != QtWidgets.QDialog.DialogCode.Accepted:
                    return
            finally:
                observation.deleteLater()
            if not row["restorable"]:
                return
            target = row["revision_token"]
            plan = service.rollback(plot, {**editor_intent_address(selected), "mode": "plan",
                "expected_project_id": selected["project_id"], "expected_revision": base,
                "expected_target_revision": target, "target_revision": target["revision"]})
            if plan["status"] == "no_change":
                status.setText("该版本的样式已是当前样式。")
                return
            approval = plan["apply_request"]
            accepted = False
            try:
                preview = archive_review_image(plan["preview"])
                differences = plan["changes"]
                changes = [f"{item['target']} · {item['property']}：{str(item['before'])[:80]} → {str(item['after'])[:80]}"
                           for item in differences[:8]]
                if len(differences) > 8:
                    changes.append(f"共 {len(differences)} 项样式差异，请核对完整预览。")
                detail = "\n".join([f"恢复 r{target['revision']} 的样式，并保存为新修订。当前科研内容不变。", *changes])
                accepted = confirm(window, "核对恢复样式", detail, preview=preview)
            finally:
                if not accepted:
                    release_native_approval(approval)
            if accepted:
                save(approval)
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            status.setText(f"未完成历史操作：{exc}")

    action = window.menuBar().addMenu("历史").addAction("查看历史 / 恢复样式…")
    action.triggered.connect(open_history)
