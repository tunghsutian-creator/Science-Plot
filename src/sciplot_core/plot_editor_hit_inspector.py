"""Opt-in pointer inspection over the editor's noninteractive native view."""

from collections.abc import Callable
import json
from pathlib import Path
from typing import Any, Literal

from PyQt6 import QtCore, QtGui, QtWidgets

from sciplot_core.archive_plot_view import ArchiveNativeView
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.plot_editor_grouped_replicates import _group_text

Record = dict[str, Any]
Locate = Callable[[Any, QtCore.QPointF], list[Record]]
Observe = Callable[[Record], Record]
Annotation = Callable[[Record, Record], None]
Eligibility = Callable[[Record, Record], bool]
Policy = Literal["current", "exact"]
_READ_ERRORS = (OSError, ValueError, RuntimeError, KeyError)
_FAMILIES = {"curve": "实测曲线", "replicate": "重复测量", "scalar": "标量网格"}


def _candidate_label(candidate: Record) -> str:
    family = candidate["family"]
    where = (f"格 ({candidate['row']}, {candidate['column']})" if family == "scalar"
             else f"点 {candidate['index']}" if family == "curve" else "整组")
    identity = " / ".join(candidate[key] for key in ("view_id", "layer_id", "mark_id") if key in candidate)
    label = candidate.get("label", "")
    return f"{_FAMILIES[family]} · {label or identity} · {where}" + (f" [{identity}]" if label else "")


def hit_text(receipt: Record) -> str:
    evidence = receipt["evidence"]
    selected = receipt["reference"]
    lines = [f"图 {_candidate_label(selected)} · r{receipt['revision_token']['revision']} · 只读"]
    if selected["family"] == "replicate":
        return "\n".join(lines + [_group_text(evidence)])
    if selected["family"] == "curve":
        point = evidence["point"]
        lines.append(f"样品：{evidence.get('sample') or '未命名'}")
        for axis, descriptor in evidence["coordinates"].items():
            original = descriptor.get("original", {})
            measured = point.get("original", {}).get(axis)
            if measured is not None:
                sheet = original.get("table_selection", {}).get("sheet") or "原始文本表"
                lines.extend((
                    f"{axis.upper()} 原值 {measured['value']} {original.get('unit') or ''}，"
                    f"行 {measured['row_index']} / 列 {original['column_index']}（从 0 开始）",
                    f"{original['file_name']} · {sheet} · SHA-256 {original['sha256']}",
                ))
            if axis in point.get("mapped", {}):
                units = descriptor.get("mapped", {}).get("unit") or ""
                lines.append(f"{axis.upper()} 映射坐标 {point['mapped'][axis]} {units}")
            shown = point.get("displayed") or {}
            if axis in shown:
                units = evidence.get("display_stack", {}).get("units", {}).get(axis, "")
                lines.append(f"{axis.upper()} 图上坐标 {shown[axis]} {units}")
        for item in point.get("contributors", ()):
            lines.append(f"贡献记录：{item}")
        return "\n".join(lines)
    cell, source = evidence["cell"], evidence["source"]
    status = {"measured": "实测", "blank_z": "原行有坐标，Z 缺测", "unobserved": "坐标组合未观测，无原始行"}
    lines.extend((status[cell["status"]], f"网格中心 ({cell['x']}, {cell['y']})",
                  f"{source['file_name']} · {source['sheet'] or '原始文本表'} · SHA-256 {source['sha256']}"))
    if cell.get("source_row_index") is not None:
        lines.append(f"原始物理行 {cell['source_row_index']}（从 0 开始）")
        for axis, column in evidence["columns"].items():
            value = cell["raw"][axis]
            lines.append(f"{axis.upper()} · 列 {column['column_index']} {column['label']}："
                         + ("缺测" if value is None else f"{value} {column['unit']}"))
    if cell["display"].get("z") is not None:
        lines.append(f"着色 Z={cell['display']['z']}（不替代原值）")
    if edges := evidence.get("edges"):
        lines.append(f"单元格范围 X={edges['x']}；Y={edges['y']}")
    return "\n".join(lines)


class HitInspection(QtWidgets.QDialog):
    """Choose an exact overlapping hit before resolving its sealed evidence."""

    def __init__(self, parent, candidates: list[Record], observe: Observe,
                 annotate: Annotation | None, can_annotate: Eligibility | None, policy: Policy) -> None:
        super().__init__(parent)
        self.setWindowTitle("图中实测证据 · 只读")
        self.resize(660, 430)
        self._observe, self._annotate, self._eligible = observe, annotate, can_annotate
        self._policy = policy
        self._receipt: Record | None = None
        self.choice = QtWidgets.QComboBox()
        self.choice.setAccessibleName("明确选择重叠的观测对象")
        if len(candidates) > 1:
            self.choice.addItem("有多个观测对象，先选择要检查的一项", None)
        for hit in candidates:
            self.choice.addItem(_candidate_label(hit), hit)
        self.details = QtWidgets.QPlainTextEdit(readOnly=True)
        self.details.setAccessibleName("实测值、原始行列、出处与已显示坐标")
        self.copy = QtWidgets.QPushButton("复制证据定位")
        self.copy.clicked.connect(self._copy_locator)
        self.add_peak = QtWidgets.QPushButton("用此实测峰开始标注…")
        self.add_peak.clicked.connect(self._begin_annotation)
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.choice)
        layout.addWidget(self.details, 1)
        layout.addWidget(self.copy)
        layout.addWidget(self.add_peak)
        layout.addWidget(close)
        self.choice.currentIndexChanged.connect(self._read)
        self._read()

    def _read(self) -> None:
        self._receipt = None
        self.copy.setEnabled(False)
        self.add_peak.hide()
        hit = self.choice.currentData()
        if hit is None:
            self.details.setPlainText("没有自动选中任何观测值。")
            return
        try:
            receipt = self._observe(hit)
            self.details.setPlainText(hit_text(receipt))
        except _READ_ERRORS as exc:
            self.details.setPlainText(f"未读取封存证据：{exc}")
            return
        self._receipt = receipt
        self.copy.setEnabled(True)
        if self._annotate is not None and self._eligible is not None and hit["family"] == "curve":
            self.add_peak.setVisible(self._eligible(hit, receipt))

    def _copy_locator(self) -> None:
        if self._receipt is not None:
            locator = {key: self._receipt[key] for key in ("project_id", "revision_token", "reference")}
            locator["policy"] = self._policy
            if occurrence := self._receipt.get("panel_occurrence"):
                locator["panel"] = {"expected_page": occurrence["page_token"], "panel_id": occurrence["panel_id"]}
            QtWidgets.QApplication.clipboard().setText(json.dumps(locator, ensure_ascii=False))

    def _begin_annotation(self) -> None:
        if self._receipt is not None and self.add_peak.isVisible() and self._annotate is not None:
            # Close the read window before the ordinary reviewed draft starts.
            self.done(QtWidgets.QDialog.DialogCode.Accepted)


class HitInspector(QtCore.QObject):
    """A sibling overlay; the native graph never receives write-capable input."""

    def __init__(self, viewer, locate: Locate, observe: Observe, *, parent: QtWidgets.QWidget,
                 annotate: Annotation | None = None, can_annotate: Eligibility | None = None,
                 policy: Policy = "current") -> None:
        super().__init__(viewer)
        self.viewer = viewer
        self._parent, self._locate, self._observe = parent, locate, observe
        self._annotate, self._eligible = annotate, can_annotate
        self._policy = policy
        self._enabled = False
        self._press: QtCore.QPointF | None = None
        self.overlay = QtWidgets.QWidget(viewer.parentWidget())
        self.overlay.setAccessibleName("检查实测数据")
        self.overlay.setCursor(QtCore.Qt.CursorShape.CrossCursor)
        self.overlay.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.overlay.hide()
        self.overlay.installEventFilter(self)
        viewer.installEventFilter(self)
        viewer.viewport().installEventFilter(self)
        viewer.destroyed.connect(self.overlay.deleteLater)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        if not enabled:
            self._press = None
        self._align()

    def _align(self) -> None:
        parent = self.overlay.parentWidget()
        if not self._enabled or not self.viewer.isVisible() or parent is None:
            self.overlay.hide()
            return
        viewport = self.viewer.viewport()
        self.overlay.setGeometry(QtCore.QRect(viewport.mapTo(parent, QtCore.QPoint()), viewport.size()))
        self.overlay.show()
        self.overlay.raise_()

    def eventFilter(self, obj: QtCore.QObject, event: QtCore.QEvent) -> bool:
        event_type = event.type()
        if obj is self.overlay:
            if event_type == QtCore.QEvent.Type.MouseButtonPress:
                self._press = event.position() if event.button() == QtCore.Qt.MouseButton.LeftButton else None
                return True
            if event_type == QtCore.QEvent.Type.MouseButtonRelease:
                origin, self._press = self._press, None
                if (self._enabled and origin is not None and event.button() == QtCore.Qt.MouseButton.LeftButton
                        and self.overlay.rect().contains(event.position().toPoint())
                        and (event.position() - origin).manhattanLength() < QtWidgets.QApplication.startDragDistance()):
                    self._inspect(event.position())
                return True
            return event_type in (QtCore.QEvent.Type.MouseButtonDblClick, QtCore.QEvent.Type.Wheel,
                                  QtCore.QEvent.Type.ContextMenu)
        if event_type in (QtCore.QEvent.Type.Resize, QtCore.QEvent.Type.Move, QtCore.QEvent.Type.Show,
                          QtCore.QEvent.Type.Hide):
            self._align()
        return False

    def _inspect(self, position: QtCore.QPointF) -> None:
        try:
            candidates = self._locate(self.viewer, position)
        except _READ_ERRORS as exc:
            QtWidgets.QToolTip.showText(QtGui.QCursor.pos(), f"未读取图中观测：{exc}", self.overlay)
            return
        if not candidates:
            QtWidgets.QToolTip.showText(QtGui.QCursor.pos(), "该位置没有可追溯的观测对象。", self.overlay)
            return
        dialog = HitInspection(self._parent, candidates, self._observe, self._annotate, self._eligible, self._policy)
        try:
            approved = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
            hit = dialog.choice.currentData()
            receipt = dialog._receipt
        finally:
            dialog.deleteLater()
        if approved and hit is not None and receipt is not None and self._annotate is not None:
            self._annotate(hit, receipt)


def install_hit_inspector(viewer, locate: Locate, observe: Observe, *, parent: QtWidgets.QWidget,
                          annotate: Annotation | None = None, can_annotate: Eligibility | None = None,
                          policy: Policy = "current") -> HitInspector:
    return HitInspector(viewer, locate, observe, parent=parent, annotate=annotate,
                        can_annotate=can_annotate, policy=policy)


def install_archive_inspector(viewer: QtWidgets.QGraphicsView, view: ArchiveNativeView, token: RevisionToken, *,
                              plot: Path, parent: QtWidgets.QWidget, has_draft: Callable[[], bool],
                              annotate: Annotation) -> HitInspector:
    from sciplot_core.panel_assembly.archive_selection import PageFigureReader, PanelWitness
    from sciplot_core.plot_editor_native_hit import native_hits
    from sciplot_core.project_lifecycle.project_file_mark_evidence import read_mark_evidence

    session = view.session
    reader = PageFigureReader(session)
    witness: PanelWitness | None = None

    def check() -> None:
        view.require_current_observation(plot, session.project_id, token)

    def locate(viewer: QtWidgets.QGraphicsView, position: QtCore.QPointF) -> list[Record]:
        nonlocal witness
        check()
        if witness is None:
            with session.archive_read_scope():
                head = reader.selected_figure(token, "current")
                witness = reader.retained_witness(head.owner, head.envelope, token)
        assert witness.ir is not None  # This reader authenticates the native input.
        return native_hits(viewer, witness.ir, position)

    def observe(reference: dict[str, Any]) -> dict[str, Any]:
        check()
        assert witness is not None
        with session.archive_read_scope():
            result = read_mark_evidence(session, witness, reference)
        check()
        return result

    def can_annotate(reference: dict[str, Any], receipt: dict[str, Any]) -> bool:
        from sciplot_core.plot_ir.figure_document import figure_spec
        from sciplot_core.project_lifecycle.project_file_observed_peaks import observed_peak_targets

        return (not has_draft() and reference["family"] == "curve"
                and reference["layer_id"] in observed_peak_targets(view.document, figure_spec(view.document)))

    return install_hit_inspector(
        viewer, locate, observe, parent=parent, annotate=annotate,
        can_annotate=can_annotate)
