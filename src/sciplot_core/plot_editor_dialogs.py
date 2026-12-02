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
from sciplot_core.plot_engine.typed_intent import (
    DISPLAY_LABEL, LINE_COLOR, LINE_STYLE_PROPERTIES, LINE_WIDTH, POINT_MARKER,
    POINT_MARKER_OPACITY, POINT_MARKER_THIN_FACTOR, POINT_STYLE_PROPERTIES,
)
from sciplot_core.plot_grammar.styles import COLOR, style_schema
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_intent import resume_project_file_intent


_EDIT_LABELS = {
    "axis.label": "坐标轴标题", "axis.ticks": "主刻度", "annotation.text": "图上文字",
    DISPLAY_LABEL: "曲线显示名", LINE_COLOR: "曲线颜色", LINE_WIDTH: "线宽（pt）",
    POINT_MARKER: "数据点形状", POINT_MARKER_THIN_FACTOR: "数据点间隔",
    POINT_MARKER_OPACITY: "数据点不透明度",
}


def has_presentation_styles(targets: dict[str, Any]) -> bool:
    return any(prop in (*LINE_STYLE_PROPERTIES, *POINT_STYLE_PROPERTIES)
               for edit in targets.values() for prop in edit["properties"])


def _edit_value_text(value: Any) -> str:
    if isinstance(value, dict):
        return "自动刻度"
    if isinstance(value, list):
        return ", ".join(map(str, value)) if value else "隐藏主刻度"
    return str(value)


class ArchivePresentationDraft(QtWidgets.QDialog):
    """An unsaved Qt draft; durable ownership stays in the plot intent service."""

    def __init__(self, parent: QtWidgets.QWidget, summary: dict[str, Any],
                 submit: Callable[[list[dict[str, Any]]], tuple[bool, str]]) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑当前图")
        self.resize(570, 400)
        self._summary = summary
        self._submit = submit
        self.target = QtWidgets.QComboBox()
        self.prop = QtWidgets.QComboBox()
        self.value = QtWidgets.QLineEdit()
        self.value.setAccessibleName("替换值")
        self.markers = QtWidgets.QComboBox()
        self.markers.setAccessibleName("数据点形状")
        self.markers.addItems(style_schema("point")["properties"]["marker"]["enum"])
        self.add_edit = QtWidgets.QPushButton("加入修改")
        self.add_edit.setAutoDefault(False)
        self.remove_edit = QtWidgets.QPushButton("移除所选修改")
        self.remove_edit.setAutoDefault(False)
        self.review = QtWidgets.QPushButton("核对并保存…")
        self.review.setAutoDefault(False)
        self.close_draft = QtWidgets.QPushButton("取消草稿")
        self.close_draft.setAutoDefault(False)
        self.pending = QtWidgets.QListWidget()
        self.pending.setAccessibleName("待核对的修改")
        self.message = QtWidgets.QLabel("修改只加入当前草稿，核对后才保存。")
        self.message.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)

        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        form.addRow("图中对象", self.target)
        form.addRow("属性", self.prop)
        self._value_editor = QtWidgets.QStackedWidget()
        self._value_editor.addWidget(self.value)
        self._value_editor.addWidget(self.markers)
        form.addRow("改为", self._value_editor)
        layout.addLayout(form)
        layout.addWidget(self.add_edit)
        layout.addWidget(self.pending)
        layout.addWidget(self.message)
        footer = QtWidgets.QHBoxLayout()
        for button in (self.remove_edit, self.close_draft, self.review):
            footer.addWidget(button)
        layout.addLayout(footer)

        self._targets = {target: edit for target, edit in summary["edit_targets"].items()
                         if any(prop in _EDIT_LABELS for prop in edit["properties"])}
        for target, edit in self._targets.items():
            self.target.addItem(f"{edit['label']}  ({target})", target)
        self.target.currentIndexChanged.connect(self._target_changed)
        self.prop.currentIndexChanged.connect(self._property_changed)
        self.add_edit.clicked.connect(self._stage)
        self.value.returnPressed.connect(self._stage)
        self.remove_edit.clicked.connect(self._remove)
        self.pending.currentRowChanged.connect(self._update_buttons)
        self.close_draft.clicked.connect(self.reject)
        self.review.clicked.connect(self._save)
        self._target_changed()
        self._update_buttons()

    def _target_changed(self) -> None:
        with QtCore.QSignalBlocker(self.prop):
            self.prop.clear()
            for prop in self._targets[self.target.currentData()]["properties"]:
                if prop in _EDIT_LABELS:
                    self.prop.addItem(_EDIT_LABELS[prop], prop)
        self._property_changed()

    def _property_changed(self) -> None:
        target, prop = self.target.currentData(), self.prop.currentData()
        self._value_editor.setCurrentWidget(self.markers if prop == POINT_MARKER else self.value)
        self.value.clear()
        self.value.setPlaceholderText({
            "axis.ticks": "例如 0, 5, 10；留空恢复自动刻度" if self._summary.get("domain_semantics")
                          else "例如 0, 5, 10；留空隐藏主刻度",
            LINE_COLOR: "例如 #2878B5", LINE_WIDTH: "例如 0.8",
            POINT_MARKER_THIN_FACTOR: "例如 5（每 5 个点标记一次）", POINT_MARKER_OPACITY: "0 至 1",
        }.get(prop, "输入替换文字"))
        if prop == "axis.label":
            self.value.setText(self._targets[target]["label"])
        elif prop == "axis.ticks":
            ticks = self._summary["axis_ticks"][target]
            if isinstance(ticks, list):
                self.value.setText(", ".join(map(str, ticks)))

    def _stage(self) -> None:
        prop, target = self.prop.currentData(), self.target.currentData()
        raw = self.value.text()
        try:
            value: Any = raw
            if prop == "axis.ticks":
                value = parse_major_ticks(raw, automatic=bool(self._summary.get("domain_semantics")))
            elif prop in (LINE_WIDTH, POINT_MARKER_OPACITY):
                value = float(raw)
                if not isfinite(value):
                    raise ValueError
            elif prop == POINT_MARKER_THIN_FACTOR:
                value = int(raw)
            elif prop == POINT_MARKER:
                value = self.markers.currentText()
            elif prop == LINE_COLOR and not QtCore.QRegularExpression(COLOR["pattern"]).match(raw).hasMatch():
                raise ValueError
        except ValueError:
            self.message.setText(f"「{_EDIT_LABELS[prop]}」格式不正确。")
            return

        item = next((row for index in range(self.pending.count())
                     if (row := self.pending.item(index)).data(QtCore.Qt.ItemDataRole.UserRole)["target_id"] == target
                     and row.data(QtCore.Qt.ItemDataRole.UserRole)["property"] == prop), None)
        if item is None:
            item = QtWidgets.QListWidgetItem(self.pending)
        item.setData(QtCore.Qt.ItemDataRole.UserRole, {"property": prop, "target_id": target, "value": value})
        item.setText(f"{self._targets[target]['label']} ({target}) · {_EDIT_LABELS[prop]} → {_edit_value_text(value)}")
        self.pending.setCurrentItem(item)
        self.message.setText(f"待核对：{self.pending.count()} 项。")
        self._update_buttons()

    def _remove(self) -> None:
        row = self.pending.currentRow()
        if row >= 0:
            self.pending.takeItem(row)
            self.message.setText(f"待核对：{self.pending.count()} 项。")
            self._update_buttons()

    def _update_buttons(self) -> None:
        self.remove_edit.setEnabled(self.pending.currentRow() >= 0)
        self.review.setEnabled(self.pending.count() > 0)

    def _save(self) -> None:
        edits = [self.pending.item(index).data(QtCore.Qt.ItemDataRole.UserRole)
                 for index in range(self.pending.count())]
        submitted, detail = self._submit(edits)
        if submitted:
            self.accept()
        elif detail:
            self.message.setText(detail)


def confirm(parent: QtWidgets.QWidget, title: str, text: str, *, preview: QtGui.QPixmap | None = None,
            scroll: bool = False) -> bool:
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QtWidgets.QVBoxLayout(dialog)
    label = QtWidgets.QLabel(text)
    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if scroll:
        area = QtWidgets.QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(label)
        area.setMinimumHeight(min(320, max(85, label.fontMetrics().height() * (text.count("\n") + 2))))
        area.setMinimumWidth(400)
        layout.addWidget(area)
    else:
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
    if "edits" in plan:
        if plan["status"] == "no_change":
            status.setText("所有值均未改变。")
            return False
        summaries = []
        for edit in plan["edits"]:
            target = edit["target"]
            unit = edit["target_context"].get("unit")
            summaries.append(f"{target['label']} ({target['id']}) · {_EDIT_LABELS[edit['property']]}\n"
                             f"{_edit_value_text(edit['before'])} → {_edit_value_text(edit['after'])}"
                             + (f" · 单位不变：{unit}" if unit else "")
                             + ("（未改变）" if edit["status"] == "no_change" else ""))
        return confirm(parent, "核对当前图的修改", "\n\n".join(summaries), scroll=True)
    prop = plan["property"]
    label = _EDIT_LABELS[prop]
    if plan["status"] == "no_change":
        status.setText(f"{label}未改变。")
        return False
    target = plan["target"]
    if prop == LINE_COLOR:
        return _confirm_line_color(parent, label=f"{target['label']} ({target['id']})",
                                   before=plan["before"], after=plan["after"])
    now = _edit_value_text(plan["before"])
    after = _edit_value_text(plan["after"])
    if prop in ("axis.label", "axis.ticks"):
        return confirm(parent, f"核对{label}", f"现在：{now}\n改为：{after}\n"
                       f"坐标轴单位不变：{plan['target_context']['unit']}")
    return confirm(parent, f"核对{label}", f"{target['label']} ({target['id']})\n现在：{now}\n改为：{after}")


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
                           current: Callable[[], dict[str, Any]], *,
                           service: PlotService) -> tuple[QtGui.QAction, QtGui.QAction, QtGui.QAction]:
    menu = window.menuBar().addMenu("文件")

    def add_action(export_format: Literal["pdf", "tiff_300"], label: str, suffixes: tuple[str, ...],
                   file_filter: str, *, saved_revision: bool = False) -> QtGui.QAction:
        title = f"导出已确认修订 {label}" if saved_revision else f"导出当前图 {label}"
        action = QtGui.QAction(f"{title}…", menu)
        action.setEnabled(False)
        if saved_revision:
            def show_when_confirmed() -> None:
                if action.data() is not None and action not in menu.actions():
                    menu.addAction(action)
                    action.setEnabled(True)
            action.changed.connect(show_when_confirmed)
        else:
            menu.addAction(action)

        def export() -> None:
            if not action.isEnabled():
                return
            summary = action.data() if saved_revision else current()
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
                    if saved_revision:
                        action.setData(None)
                        action.setEnabled(False)
                        menu.removeAction(action)
                    else:
                        for export_action in actions[:2]:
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
    presentation: QtWidgets.QPushButton


def build_plot_editor_controls(window: QtWidgets.QMainWindow, plot: Path, *, archive: bool) -> PlotEditorControls:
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
    presentation = QtWidgets.QPushButton("编辑当前图…")
    presentation.hide()
    body_layout.addWidget(presentation)
    window.setCentralWidget(body)
    return PlotEditorControls(body_layout, status, figures, axes, edit_property, label, review, refresh, retry, presentation)


def editor_ticks_value(text: str, status: QtWidgets.QLabel, *,
                       automatic: bool) -> list[float] | dict[str, str] | None:
    try:
        return parse_major_ticks(text, automatic=automatic)
    except ValueError:
        status.setText("主刻度须为逗号分隔的有限数字，例如 0, 5, 10。")
        return None
