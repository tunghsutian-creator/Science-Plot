"""Stage and review presentation edits against one selected saved figure."""

from __future__ import annotations

from collections.abc import Callable
from math import isfinite
from typing import TYPE_CHECKING, Any

from PyQt6 import QtCore, QtWidgets

from sciplot_core.plot_engine.typed_intent import (
    DISPLAY_LABEL, LINE_COLOR, LINE_STYLE_PROPERTIES, LINE_WIDTH, POINT_MARKER,
    POINT_MARKER_OPACITY, POINT_MARKER_THIN_FACTOR, POINT_STYLE_PROPERTIES,
)
from sciplot_core.plot_grammar.styles import COLOR, style_schema
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_intent import project_file_intent

if TYPE_CHECKING:
    from sciplot_core.plot_editor import PlotEditor


EDIT_LABELS = {
    "axis.label": "坐标轴标题", "axis.ticks": "主刻度", "annotation.text": "图上文字",
    DISPLAY_LABEL: "曲线显示名", LINE_COLOR: "曲线颜色", LINE_WIDTH: "线宽（pt）",
    POINT_MARKER: "数据点形状", POINT_MARKER_THIN_FACTOR: "数据点间隔",
    POINT_MARKER_OPACITY: "数据点不透明度",
}


def has_presentation_styles(targets: dict[str, Any]) -> bool:
    return any(prop in (*LINE_STYLE_PROPERTIES, *POINT_STYLE_PROPERTIES)
               for edit in targets.values() for prop in edit["properties"])


def edit_value_text(value: Any) -> str:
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
                         if any(prop in EDIT_LABELS for prop in edit["properties"])}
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
                if prop in EDIT_LABELS:
                    self.prop.addItem(EDIT_LABELS[prop], prop)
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
            self.message.setText(f"「{EDIT_LABELS[prop]}」格式不正确。")
            return

        item = next((row for index in range(self.pending.count())
                     if (row := self.pending.item(index)).data(QtCore.Qt.ItemDataRole.UserRole)["target_id"] == target
                     and row.data(QtCore.Qt.ItemDataRole.UserRole)["property"] == prop), None)
        if item is None:
            item = QtWidgets.QListWidgetItem(self.pending)
        item.setData(QtCore.Qt.ItemDataRole.UserRole, {"property": prop, "target_id": target, "value": value})
        item.setText(f"{self._targets[target]['label']} ({target}) · {EDIT_LABELS[prop]} → {edit_value_text(value)}")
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


def parse_major_ticks(text: str, *, automatic: bool) -> list[float] | dict[str, str]:
    literal = text.strip()
    if not literal:
        return {"mode": "automatic"} if automatic else []
    value = [float(part) for part in literal.replace("，", ",").split(",")]
    if not all(isfinite(number) for number in value):
        raise ValueError("Nonfinite axis ticks")
    return value


def edit_presentation(window: PlotEditor) -> None:
    def submit(edits: list[dict[str, Any]]) -> tuple[bool, str]:
        request = {**window._intent_header(), **(edits[0] if len(edits) == 1 else {"edits": edits})}
        status = window.status.text()
        submitted = window._edit_archive(request)
        detail = window.status.text()
        return submitted, detail if status != detail or submitted else "未保存。可继续修改或取消草稿。"

    dialog = ArchivePresentationDraft(window, window.summary, submit)
    window._presentation_draft = dialog
    try:
        dialog.exec()
    finally:
        window._presentation_draft = None
        dialog.deleteLater()


def review_archive_edit(
    window: PlotEditor, request: dict[str, Any],
    approve: Callable[[QtWidgets.QWidget, QtWidgets.QLabel, dict[str, Any]], bool],
) -> bool:
    expected = window.summary["revision_token"]
    project_id = window.summary["project_id"]
    assert window._archive_service is not None
    try:
        plan = project_file_intent(window._archive_service, window.plot, {
            **request, "mode": "plan", "expected_project_id": project_id, "expected_revision": expected.to_payload(),
        }, preview_session=window._archive_session)
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        if window._presentation_draft is None or not isinstance(exc, EngineError) or exc.reason_code not in {
            "plot_intent_invalid", "plot_intent_invalid_value",
        }:
            window._disable_editing()
        window.status.setText(f"未保存：{exc}" + (" 请读取最新版本。" if not window.presentation.isEnabled() else ""))
        return False
    if not approve(window._presentation_draft or window, window.status, plan):
        return False
    window._save_archive(plan["apply_request"])
    return True
