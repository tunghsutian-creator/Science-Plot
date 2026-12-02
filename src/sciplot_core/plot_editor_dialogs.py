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
from sciplot_core.plot_editor_presentation import EDIT_LABELS, edit_value_text, editor_intent_address, parse_major_ticks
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
    if "edits" in plan or plan.get("property") == SCALE_DOMAIN:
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

    update_analysis = archive_relaxation_action(window, plot, current, service=service)

    def update_current(summary: dict[str, Any]) -> None:
        update_analysis(summary)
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
        facts = QtWidgets.QLabel(f"正在核对历史 r{self._token['revision']}；当前图为 r{current}。此处只读。")
        layout.addWidget(facts)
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
        self.rows.setAccessibleName("历史图原值、物理行列、单位与原件 SHA")
        self.rows.setReadOnly(True)
        self.rows.setMaximumHeight(220)
        layout.addWidget(self.rows)
        self.native = QtWidgets.QLabel()
        self.native.setAccessibleName("已保存历史图的实际原生 PDF")
        self.native.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.native, 1)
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
        from tempfile import TemporaryDirectory

        from sciplot_core.plot_editor_page_review import _pdf_picture
        from sciplot_core.project_lifecycle.project_file_handoff import project_file_handoff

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
            lines.extend(" · ".join(f"{axis.upper()} 行 {value['row_index']}："
                                   + ("缺测" if value["value"] is None else str(value["value"]))
                                   for axis, value in p["original"].items()) for p in trace["points"])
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
            preview = archive_review_image(plan["preview"])
            differences = plan["changes"]
            changes = [f"{item['target']} · {item['property']}：{str(item['before'])[:80]} → {str(item['after'])[:80]}"
                       for item in differences[:8]]
            if len(differences) > 8:
                changes.append(f"共 {len(differences)} 项样式差异，请核对完整预览。")
            detail = "\n".join([f"恢复 r{target['revision']} 的样式，并保存为新修订。当前科研内容不变。", *changes])
            if confirm(window, "核对恢复样式", detail, preview=preview):
                save(plan["apply_request"])
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            status.setText(f"未完成历史操作：{exc}")

    action = window.menuBar().addMenu("历史").addAction("查看历史 / 恢复样式…")
    action.triggered.connect(open_history)
