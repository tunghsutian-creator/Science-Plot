"""Curve controls, confirmations and export actions for the native plot editor."""

from __future__ import annotations

from collections.abc import Callable
from hashlib import sha256
from math import isfinite
from pathlib import Path
from subprocess import SubprocessError
from typing import Any, Literal, NamedTuple

from PyQt6 import QtCore, QtGui, QtWidgets

from sciplot_core.archive_plot_view import export_archive_figure
from sciplot_core.plot_engine.contracts import archive_intent_lookup_request
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_engine.typed_intent import LINE_COLOR
from sciplot_core.plot_grammar.styles import COLOR
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_intent import resume_project_file_intent


class CurveColorEdit(QtWidgets.QGroupBox):
    def __init__(self, submit: Callable[[str, str], None]) -> None:
        super().__init__("曲线颜色")
        self.hide()
        layout = QtWidgets.QHBoxLayout(self)
        self.curves = QtWidgets.QComboBox()
        self.curves.setAccessibleName("曲线")
        self.color = QtWidgets.QLineEdit()
        self.color.setAccessibleName("新曲线颜色（十六进制）")
        self.color.setPlaceholderText("例如 #2878B5")
        self.color.setValidator(QtGui.QRegularExpressionValidator(QtCore.QRegularExpression(COLOR["pattern"]), self.color))
        self.review = QtWidgets.QPushButton("核对曲线颜色…")
        for widget in (self.curves, self.color, self.review):
            layout.addWidget(widget)
        self.curves.currentIndexChanged.connect(self._selected_curve)
        self.color.textChanged.connect(self._update_review)
        self.review.clicked.connect(lambda: submit(self.curves.currentData(), self.color.text()))

    def load_targets(self, targets: dict[str, Any], *, same_figure: bool) -> bool:
        selected = self.curves.currentData() if same_figure else None
        with QtCore.QSignalBlocker(self.curves):
            self.curves.clear()
            self.curves.addItem("选择曲线", None)
            for target, edit in targets.items():
                if LINE_COLOR in edit["properties"]:
                    self.curves.addItem(f"{edit['label']}  ({target})", target)
            self.curves.setCurrentIndex(max(0, self.curves.findData(selected)))
        visible = self.curves.count() > 1
        self.setVisible(visible)
        self._selected_curve()
        return visible

    def _selected_curve(self) -> None:
        self.color.clear()
        self.color.setEnabled(self.curves.currentData() is not None)
        self._update_review()

    def _update_review(self) -> None:
        self.review.setEnabled(self.curves.currentData() is not None and self.color.hasAcceptableInput())


def confirm(parent: QtWidgets.QWidget, title: str, text: str, *, preview: QtGui.QPixmap | None = None) -> bool:
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QtWidgets.QVBoxLayout(dialog)
    label = QtWidgets.QLabel(text)
    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    layout.addWidget(label)
    if preview is not None:
        image = QtWidgets.QLabel()
        image.setPixmap(preview.scaled(600, 500, QtCore.Qt.AspectRatioMode.KeepAspectRatio))
        layout.addWidget(image)
    buttons = QtWidgets.QDialogButtonBox(
        QtWidgets.QDialogButtonBox.StandardButton.Save | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted


def approve_edit(parent: QtWidgets.QWidget, status: QtWidgets.QLabel, plan: dict[str, Any]) -> bool:
    prop = plan["property"]
    label = {"axis.label": "坐标轴标题", "axis.ticks": "主刻度", LINE_COLOR: "曲线颜色"}[prop]
    if plan["status"] == "no_change":
        status.setText(f"{label}未改变。")
        return False
    if prop == LINE_COLOR:
        target = plan["target"]
        return _confirm_line_color(parent, label=f"{target['label']} ({target['id']})",
                                   before=plan["before"], after=plan["after"])

    def display(value: Any) -> str:
        if isinstance(value, dict):
            return "自动刻度"
        if isinstance(value, list):
            return ", ".join(map(str, value)) if value else "隐藏主刻度"
        return str(value)

    return confirm(parent, f"核对{label}", f"现在：{display(plan['before'])}\n改为：{display(plan['after'])}\n"
                   f"坐标轴单位不变：{plan['target_context']['unit']}")


def _confirm_line_color(parent: QtWidgets.QWidget, *, label: str, before: str, after: str) -> bool:
    swatches = QtGui.QPixmap(240, 26)
    swatches.fill(QtCore.Qt.GlobalColor.transparent)
    with QtGui.QPainter(swatches) as painter:
        for x, color in ((0, before), (126, after)):
            painter.setPen(QtGui.QColor("#777777"))
            painter.setBrush(QtGui.QColor(color))
            painter.drawRect(x, 0, 113, 25)
    return confirm(parent, "核对曲线颜色", f"曲线：{label}\n现在：{before}\n改为：{after}", preview=swatches)


def confirm_archive_save(plot: Path, request: dict[str, Any], status: QtWidgets.QLabel) -> dict[str, Any] | None:
    """Show the result of checking a receipt; never submit the edit."""
    key = request["idempotency_key"]
    try:
        return resume_project_file_intent(plot, archive_intent_lookup_request(request))
    except EngineError as exc:
        if exc.repair.get("automatic_retry") is False:
            status.setText("此文件没有记录这笔保存，未重新提交。若要重试，请重开项目并审核保存。"
                           f"操作编号：{key}")
        elif exc.reason_code == "project_file_identity_conflict":
            status.setText(f"文件已被替换，不是原项目，未重新提交。操作编号：{key}")
        else:
            status.setText(f"未能确认这笔保存，未重新提交。{exc} 操作编号：{key}")
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        status.setText(f"未能确认这笔保存，未重新提交。{exc} 操作编号：{key}")
    return None


def archive_export_actions(window: QtWidgets.QMainWindow, plot: Path, status: QtWidgets.QLabel,
                           current: Callable[[], dict[str, Any]],
                           saved: Callable[[], dict[str, Any] | None], *,
                           service: PlotService) -> tuple[QtGui.QAction, QtGui.QAction, QtGui.QAction]:
    menu = window.menuBar().addMenu("文件")

    def add_action(export_format: Literal["pdf", "tiff_300"], label: str, suffixes: tuple[str, ...],
                   file_filter: str, *, saved_revision: bool = False) -> QtGui.QAction:
        title = f"导出已确认修订 {label}" if saved_revision else f"导出当前图 {label}"
        action = QtGui.QAction(f"{title}…", menu)
        action.setEnabled(False)
        if saved_revision:
            def show_when_confirmed() -> None:
                if action.isEnabled() and action not in menu.actions():
                    menu.addAction(action)
            action.changed.connect(show_when_confirmed)
        else:
            menu.addAction(action)

        def export() -> None:
            if not action.isEnabled():
                return
            summary = saved() if saved_revision else current()
            if summary is None:
                return
            revision = (RevisionToken.from_payload(summary["revision_token"]) if saved_revision
                        else summary["revision_token"])
            project_id = summary["project_id"]
            proposed = plot.with_suffix(suffixes[0])
            if saved_revision:
                figure_key = sha256(revision.plot_id.encode()).hexdigest()[:8]
                proposed = plot.with_name(f"{plot.stem} - {figure_key} r{revision.revision}{suffixes[0]}")
            elif summary["figure_count"] > 1:
                figure_key = sha256(revision.plot_id.encode()).hexdigest()[:10]
                proposed = plot.with_name(f"{plot.stem} - {figure_key}{suffixes[0]}")
            filename, _ = QtWidgets.QFileDialog.getSaveFileName(
                window, title, str(proposed), file_filter,
                options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
            if not filename:
                return
            output = Path(filename if filename.lower().endswith(suffixes) else filename + suffixes[0])
            try:
                export_archive_figure(service, plot, output, export_format=export_format,
                                      project_id=project_id, revision=revision,
                                      **({"saved_revision": True} if saved_revision else {}))
            except FileExistsError:
                status.setText("未导出：目标文件已存在，请另选文件名。")
            except EngineError as exc:
                if exc.reason_code in {"figure_handoff_revision_conflict", "project_file_identity_conflict"}:
                    for export_action in (actions[2:] if saved_revision else actions[:2]):
                        export_action.setEnabled(False)
                    status.setText("未导出：项目或图已更新。请读取最新版本。")
                else:
                    status.setText(f"未导出：{exc}")
            except SubprocessError:
                status.setText("未导出：原生绘图未完成。可再次导出，已保存的图不受影响。")
            except (OSError, ValueError, RuntimeError) as exc:
                status.setText(f"未导出：{exc}")
            else:
                status.setText(f"已导出修订 {revision.revision}：{output}")

        action.triggered.connect(export)
        return action

    actions = (add_action("pdf", "PDF", (".pdf",), "PDF (*.pdf)"),
               add_action("tiff_300", "300 dpi TIFF", (".tiff", ".tif"), "TIFF (*.tiff *.tif)"),
               add_action("pdf", "PDF", (".pdf",), "PDF (*.pdf)", saved_revision=True))
    return actions


def add_axis_editor(layout: QtWidgets.QVBoxLayout) -> tuple[QtWidgets.QComboBox, QtWidgets.QComboBox,
        QtWidgets.QLineEdit, QtWidgets.QPushButton, QtWidgets.QPushButton, QtWidgets.QPushButton]:
    """Create the shared label/tick form; the window owns all edit and retry actions."""
    form = QtWidgets.QHBoxLayout()
    axes = QtWidgets.QComboBox()
    axes.setAccessibleName("坐标轴")
    edit_property = QtWidgets.QComboBox()
    edit_property.setAccessibleName("坐标轴属性")
    edit_property.addItem("标题", "axis.label")
    edit_property.addItem("主刻度", "axis.ticks")
    label = QtWidgets.QLineEdit()
    label.setAccessibleName("新坐标轴标题")
    label.setPlaceholderText("新坐标轴标题")
    review = QtWidgets.QPushButton("核对并保存…")
    retry = QtWidgets.QPushButton("确认上一次保存")
    retry.hide()
    refresh = QtWidgets.QPushButton("读取最新版本")
    for widget in (axes, edit_property, label, review, refresh, retry):
        form.addWidget(widget)
    layout.addLayout(form)
    return axes, edit_property, label, review, refresh, retry


def parse_major_ticks(text: str, *, automatic: bool) -> list[float] | dict[str, str]:
    literal = text.strip()
    if not literal:
        return {"mode": "automatic"} if automatic else []
    value = [float(part) for part in literal.replace("，", ",").split(",")]
    if not all(isfinite(number) for number in value):
        raise ValueError("Nonfinite axis ticks")
    return value


def confirm_native_preview(window: QtWidgets.QWidget, preview: dict[str, Any]) -> bool:
    data = Path(preview["path"]).read_bytes()
    image = QtGui.QPixmap()
    if sha256(data).hexdigest() != preview["sha256"] or not image.loadFromData(data):
        raise ValueError("待确认的原生预览已变更。")
    return confirm(window, "审阅原生候选图", "请核对下面的原生预览，再决定是否保存。", preview=image)


def update_archive_figure_choices(widget: QtWidgets.QComboBox, choices: list[dict[str, str]],
                                  selected: str | None, allow_selection: bool) -> None:
    if not allow_selection or len(choices) < 2:
        widget.hide()
        return
    with QtCore.QSignalBlocker(widget):
        widget.clear()
        for saved in choices:
            widget.addItem(saved.get("label") or saved["figure_id"], saved["plot_id"])
        widget.setCurrentIndex(widget.findData(selected))
    widget.show()


class PlotEditorControls(NamedTuple):
    body_layout: QtWidgets.QVBoxLayout
    status: QtWidgets.QLabel
    figures: QtWidgets.QComboBox
    axes: QtWidgets.QComboBox
    edit_property: QtWidgets.QComboBox
    label: QtWidgets.QLineEdit
    review: QtWidgets.QPushButton
    refresh: QtWidgets.QPushButton
    retry: QtWidgets.QPushButton
    curve_colors: CurveColorEdit


def build_plot_editor_controls(window: QtWidgets.QMainWindow, plot: Path, *, archive: bool,
                               submit_color: Callable[[str, str], None]) -> PlotEditorControls:
    window.setWindowTitle(f"{plot.name} · SciPlot" if archive else "SciPlot · 坐标轴")
    window.resize(680, 610)
    body = QtWidgets.QWidget(window)
    body_layout = QtWidgets.QVBoxLayout(body)
    status = QtWidgets.QLabel()
    status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    status.setWordWrap(True)
    status.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
    body_layout.addWidget(status)
    figures = QtWidgets.QComboBox()
    figures.setAccessibleName("项目图")
    figures.setPlaceholderText("选择要打开的图")
    figures.hide()
    body_layout.addWidget(figures)
    (axes, edit_property, label, review, refresh, retry) = add_axis_editor(body_layout)
    curve_colors = CurveColorEdit(submit_color)
    body_layout.addWidget(curve_colors)
    window.setCentralWidget(body)
    return PlotEditorControls(body_layout, status, figures, axes, edit_property, label, review, refresh, retry, curve_colors)


def editor_ticks_value(text: str, status: QtWidgets.QLabel, *,
                       automatic: bool) -> list[float] | dict[str, str] | None:
    try:
        return parse_major_ticks(text, automatic=automatic)
    except ValueError:
        status.setText("主刻度须为逗号分隔的有限数字，例如 0, 5, 10。")
        return None
