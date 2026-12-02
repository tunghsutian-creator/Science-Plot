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
from sciplot_core.plot_engine.contracts import archive_intent_lookup_request
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_editor_presentation import EDIT_LABELS, edit_value_text, editor_intent_address, parse_major_ticks
from sciplot_core.plot_engine.typed_intent import LINE_COLOR, SCALE_DOMAIN
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_intent import resume_project_file_intent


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


def confirm_archive_save(plot: Path, request: dict[str, Any], status: QtWidgets.QLabel) -> dict[str, Any] | Literal[False] | None:
    """Return a receipt, proved absence (False), or an unresolved result (None); never submit."""
    key = request["idempotency_key"]
    try:
        if "recipe_sha256" not in request:
            return resume_project_file_intent(plot, archive_intent_lookup_request(request))
        from sciplot_core.project_lifecycle.project_file_style_cohort import project_file_style_cohort

        receipt = project_file_style_cohort(plot, {"mode": "lookup", "approval": request})
        if receipt["status"] == "already_saved":
            return receipt
        if receipt["status"] == "not_saved":
            status.setText("此文件现在没有记录这组样式的保存，未重新提交。可再次确认，或读取最新版本。"
                           f"操作编号：{key}")
            return False
    except EngineError as exc:
        if (exc.reason_code == "project_file_intent_unconfirmed"
                and exc.repair.get("action") == "retry_same_request" and exc.repair.get("automatic_retry") is False
                and request.get("expected_project_id") == exc.repair.get("project_id") is not None):
            status.setText("此文件现在没有记录这笔保存，未重新提交。可再次确认，或退出等待并读取最新版本。"
                           f"操作编号：{key}")
            return False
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

    def add_action(export_format: Literal["pdf", "tiff_300", "pdf_and_tiff"], label: str, suffixes: tuple[str, ...],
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
    both = add_action("pdf_and_tiff", "PDF + 300 dpi TIFF 到新文件夹", (), "")

    def enable_pair() -> None:
        both.setEnabled(all(action.isEnabled() for action in actions[:2]))

    for action in actions[:2]:
        action.changed.connect(enable_pair)
    return actions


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


def archive_history_action(window: QtWidgets.QMainWindow, plot: Path, status: QtWidgets.QLabel,
                           current: Callable[[], dict[str, Any]], *, service: PlotService,
                           save: Callable[[dict[str, Any]], bool]) -> None:
    """Review one old presentation of the current data; use the same save controls."""
    def open_history() -> None:
        selected = current()
        if "revision_token" not in selected:
            status.setText("请选择当前可编辑的图，并先处理未确认的保存。")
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
                    "科研内容不同，不可恢复样式" if not row["same_science"] else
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
            if not row["restorable"]:
                status.setText("所选版本不能恢复样式。" if not row["same_science"] else "该版本的样式已是当前样式。")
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
            status.setText(f"未恢复样式：{exc}")

    action = window.menuBar().addMenu("历史").addAction("查看历史 / 恢复样式…")
    action.triggered.connect(open_history)
