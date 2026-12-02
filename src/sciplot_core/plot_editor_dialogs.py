"""Curve controls, confirmations and export actions for the native plot editor."""

from __future__ import annotations

from base64 import b64decode
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from subprocess import SubprocessError
from typing import Any, Literal, NamedTuple

from PyQt6 import QtCore, QtGui, QtWidgets

from sciplot_core.archive_plot_view import export_archive_figure
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_editor_flexural import archive_flexural_action
from sciplot_core.plot_editor_frequency import archive_frequency_action
from sciplot_core.plot_editor_grouped_replicates import archive_grouped_replicates_action
from sciplot_core.plot_editor_presentation import EDIT_LABELS, edit_value_text, parse_major_ticks
from sciplot_core.plot_editor_relaxation import archive_relaxation_action
from sciplot_core.plot_engine.typed_intent import LINE_COLOR, SCALE_DOMAIN
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError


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


def archive_review_image(sealed: dict[str, Any]) -> QtGui.QPixmap:
    data = b64decode(sealed["base64"], validate=True)
    image = QtGui.QPixmap()
    if sha256(data).hexdigest() != sealed["sha256"] or not image.loadFromData(data):
        raise ValueError("预览图与校验记录不符。")
    return image


class NativePairReview(QtWidgets.QDialog):
    """Display paired native images and require review of each changed figure before saving."""

    def __init__(self, parent: QtWidgets.QWidget, title: str, rows: list[dict[str, Any]], labels: dict[str, str],
                 previews: dict[str, tuple[QtGui.QPixmap, QtGui.QPixmap]], describe: Callable[[dict[str, Any]], str],
                 *, after_caption: str, detail_name: str, ready: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(980, 640)
        self._previews, self._describe, self._ready = previews, describe, ready
        self._reviewed: set[str] = set()
        layout = QtWidgets.QVBoxLayout(self)
        self.choices = QtWidgets.QComboBox()
        self.choices.setAccessibleName("选择要核对的图")
        layout.addWidget(self.choices)
        self.detail = QtWidgets.QPlainTextEdit()
        self.detail.setAccessibleName(detail_name)
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(170)
        layout.addWidget(self.detail)
        images = QtWidgets.QHBoxLayout()
        self.before = self._image_pane(images, "保存前")
        self.after = self._image_pane(images, after_caption)
        layout.addLayout(images, 1)
        self.feedback = QtWidgets.QLabel()
        self.feedback.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Save |
                                                   QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        save = self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save)
        assert save is not None
        self.save = save
        self.save.setText("一次保存整组")
        self.save.setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        for row in rows:
            self.choices.addItem(labels[row["plot_id"]], row)
        self.choices.currentIndexChanged.connect(self.load_preview)
        self.load_preview()

    @staticmethod
    def _image_pane(layout: QtWidgets.QHBoxLayout, caption: str) -> QtWidgets.QLabel:
        pane = QtWidgets.QVBoxLayout()
        pane.addWidget(QtWidgets.QLabel(caption))
        image = QtWidgets.QLabel()
        image.setAccessibleName(caption)
        image.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        pane.addWidget(image, 1)
        layout.addLayout(pane, 1)
        return image

    def load_preview(self) -> None:
        row = self.choices.currentData()
        plot_id = row["plot_id"]
        self.detail.setPlainText(self._describe(row))
        self.before.clear()
        self.after.clear()
        if plot_id in self._previews:
            for pane, image in zip((self.before, self.after), self._previews[plot_id], strict=True):
                pane.setPixmap(image)
            self._reviewed.add(plot_id)
        remaining = len(self._previews.keys() - self._reviewed)
        self.save.setEnabled(remaining == 0)
        self.feedback.setText(f"还需核对 {remaining} 张变化的图。" if remaining else self._ready)

    def accept(self) -> None:
        if self.save.isEnabled():
            super().accept()


def approve_edit(parent: QtWidgets.QWidget, status: QtWidgets.QLabel, plan: dict[str, Any]) -> bool:
    if "edits" in plan or "preview" in plan or plan.get("property") == SCALE_DOMAIN:
        if plan["status"] == "no_change":
            status.setText("所有值均未改变。")
            return False
        summaries = []
        for edit in plan.get("edits", [plan]):
            target = edit["target"]
            unit = edit["target_context"].get("unit")
            summaries.append(f"{target['label']} ({target['id']}) · {EDIT_LABELS[edit['property']]}\n"
                             f"{edit_value_text(edit['before'])} → {edit_value_text(edit['after'])}"
                             + (f" · 单位不变：{unit}" if unit else "")
                             + ("（未改变）" if edit["status"] == "no_change" else ""))
        preview = archive_review_image(plan["preview"]) if "preview" in plan else None
        for change in plan.get("changes", ()):
            if change.get("derived"):
                summaries.append(f"{change['target']} 实际范围：{edit_value_text(change['before'])} → {edit_value_text(change['after'])}")
        if plan.get("clipped_geometry"):
            summaries.append("视窗之外的图形元素不会显示；原始观测仍保留。")
        return confirm(parent, "核对当前图的修改", "\n\n".join(summaries), preview=preview, scroll=True)
    prop = plan["property"]
    label = EDIT_LABELS[prop]
    if plan["status"] == "no_change":
        status.setText(f"{label}未改变。")
        return False
    target = plan["target"]
    if prop == LINE_COLOR:
        return _confirm_line_color(parent, label=f"{target['label']} ({target['id']})",
                                   before=plan["before"], after=plan["after"])
    now = edit_value_text(plan["before"])
    after = edit_value_text(plan["after"])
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


def archive_export_actions(window: QtWidgets.QMainWindow, plot: Path, status: QtWidgets.QLabel,
                           current: Callable[[], dict[str, Any]], *,
                           service: PlotService) -> tuple[QtGui.QAction, QtGui.QAction, QtGui.QAction,
                                                          Callable[[dict[str, Any]], None]]:
    menu = window.menuBar().addMenu("文件")

    def add_action(export_format: Literal["pdf", "tiff_300", "pdf_and_tiff", "pdf_and_source_data"],
                   label: str, suffixes: tuple[str, ...], file_filter: str, *,
                   saved_revision: bool = False, attaches: bool = True) -> QtGui.QAction:
        title = f"导出已确认修订 {label}" if saved_revision else f"导出当前图 {label}"
        action = QtGui.QAction(f"{title}…", menu)
        action.setEnabled(False)
        if saved_revision:
            def show_when_confirmed() -> None:
                if action.data() is not None and action not in menu.actions():
                    menu.addAction(action)
                    action.setEnabled(True)
            action.changed.connect(show_when_confirmed)
        elif attaches:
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
            proposed = plot.with_suffix(suffixes[0] if suffixes else "")
            if saved_revision:
                figure_key = sha256(revision.plot_id.encode()).hexdigest()[:8]
                proposed = plot.with_name(f"{plot.stem} - {figure_key} r{revision.revision}{suffixes[0]}")
            elif summary["figure_count"] > 1:
                figure_key = sha256(revision.plot_id.encode()).hexdigest()[:10]
                proposed = plot.with_name(f"{plot.stem} - {figure_key}{suffixes[0] if suffixes else ''}")
            filename, _ = QtWidgets.QFileDialog.getSaveFileName(
                window, title, str(proposed), file_filter,
                options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
            if not filename:
                return
            output = Path(filename if not suffixes or filename.lower().endswith(suffixes) else filename + suffixes[0])
            binding: dict[str, Any] = {"saved_revision": True} if saved_revision else {}
            if not saved_revision and "native_export_view" in summary:
                binding["view"] = summary["native_export_view"]
            try:
                export_archive_figure(service, plot, output, export_format=export_format,
                                      project_id=project_id, revision=revision, **binding)
            except FileExistsError:
                status.setText("未导出：目标文件已存在，请另选文件名。")
            except EngineError as exc:
                if exc.reason_code in {"figure_handoff_revision_conflict", "project_file_identity_conflict"}:
                    if saved_revision:
                        action.setData(None)
                        action.setEnabled(False)
                        menu.removeAction(action)
                    else:
                        update_current({})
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
    both = add_action("pdf_and_tiff", "PDF + 300 dpi TIFF 到新文件夹", (), "")

    plot_data = add_action("pdf_and_source_data", "PDF + 本图原始行到新文件夹", (), "", attaches=False)

    def publish_selected(selected: dict[str, Any]) -> str:
        opened = current()
        if not plot_data.isEnabled() or any(opened.get(key) != selected[key] for key in ("project_id", "revision_token")):
            return "未导出：当前图已更改或有待确认保存，请关闭检查窗口并重新读取。"
        previous = status.text()
        plot_data.trigger()
        return status.text() if status.text() != previous else ""

    update_reports = (
        archive_relaxation_action(window, plot, current, service=service),
        archive_frequency_action(window, plot, current, publish=publish_selected),
        archive_flexural_action(window, plot, status, current, publish=publish_selected),
        archive_grouped_replicates_action(window, plot, current, publish=publish_selected),
    )

    def update_current(summary: dict[str, Any]) -> None:
        for update_report in update_reports:
            update_report(summary)
        for action in (*actions[:2], both):
            action.setEnabled(bool(summary))
        available = summary.get("supports_figure_source_data", False)
        if available and plot_data not in menu.actions():
            menu.addAction(plot_data)
        elif not available and plot_data in menu.actions():
            menu.removeAction(plot_data)
        plot_data.setEnabled(available)

    return *actions, update_current


def add_axis_editor(layout: QtWidgets.QVBoxLayout) -> tuple[QtWidgets.QComboBox, QtWidgets.QComboBox,
        QtWidgets.QLineEdit, QtWidgets.QPushButton, QtWidgets.QPushButton, QtWidgets.QPushButton, QtWidgets.QPushButton]:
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
    leave_pending = QtWidgets.QPushButton("退出等待并读取最新版本")
    leave_pending.hide()
    refresh = QtWidgets.QPushButton("读取最新版本")
    for widget in (axes, edit_property, label, review, refresh, retry, leave_pending):
        form.addWidget(widget)
    layout.addLayout(form)
    return axes, edit_property, label, review, refresh, retry, leave_pending


def review_native_decision(window: QtWidgets.QWidget, result: dict[str, Any]) -> dict[str, Any]:
    return {**result["next_step"]["request"], "accept": confirm_native_preview(window, result["preview"])}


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
    leave_pending: QtWidgets.QPushButton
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
    (axes, edit_property, label, review, refresh, retry, leave_pending) = add_axis_editor(body_layout)
    presentation = QtWidgets.QPushButton("编辑当前图…")
    presentation.hide()
    body_layout.addWidget(presentation)
    window.setCentralWidget(body)
    return PlotEditorControls(body_layout, status, figures, axes, edit_property, label, review, refresh, retry, leave_pending, presentation)


def editor_tick_text(summary: dict[str, Any], target: str, *, archive: bool,
                     describe: Callable[[dict[str, str]], dict[str, Any]]) -> str:
    if "axis.ticks" not in summary["edit_targets"][target]["properties"]:
        raise ValueError("此坐标轴不支持设置主刻度。")
    if archive:
        value = summary["axis_ticks"][target]
    else:
        detail = describe({"scope": "edit", "target": target, "property": "axis.ticks"})
        if (detail["plot_id"], detail["revision"]) != (summary["plot_id"], summary["revision"]):
            raise ValueError("图已更新。")
        value = detail["current_value"]
    return ", ".join(map(str, value)) if isinstance(value, list) else ""


def editor_ticks_value(text: str, status: QtWidgets.QLabel, *,
                       automatic: bool) -> list[float] | dict[str, str] | None:
    try:
        return parse_major_ticks(text, automatic=automatic)
    except ValueError:
        status.setText("主刻度须为逗号分隔的有限数字，例如 0, 5, 10。")
        return None
