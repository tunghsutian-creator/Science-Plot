"""Stage and review presentation edits against one selected saved figure."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from math import isfinite
from pathlib import Path
from typing import Any
from uuid import uuid4

from PyQt6 import QtCore, QtWidgets

from sciplot_core.plot_editor_categorical import PROPERTY as CATEGORICAL_DISPLAY, CategoricalControls, display_changes
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_editor_legibility import LEGIBILITY_LABELS, LegibilityControls, legibility_value_text
from sciplot_core.plot_engine.scalar_color import SCALAR_COLOR_RANGE
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_engine.typed_intent import (
    DISPLAY_LABEL, LINE_COLOR, LINE_STYLE_PROPERTIES, LINE_WIDTH, POINT_COLOR, POINT_MARKER,
    POINT_MARKER_OPACITY, POINT_MARKER_THIN_FACTOR, POINT_STYLE_PROPERTIES, SCALE_DOMAIN,
)
from sciplot_core.plot_grammar.styles import COLOR, style_schema
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from sciplot_core.project_lifecycle.project_file_intent import project_file_intent


EDIT_LABELS = {
    **LEGIBILITY_LABELS, CATEGORICAL_DISPLAY: "分类、系列和图例",
    "axis.label": "坐标轴标题", "axis.ticks": "主刻度", SCALE_DOMAIN: "显示范围", "annotation.text": "图上文字",
    DISPLAY_LABEL: "曲线显示名", LINE_COLOR: "曲线颜色", LINE_WIDTH: "线宽（pt）",
    POINT_COLOR: "数据点颜色", POINT_MARKER: "数据点形状", POINT_MARKER_THIN_FACTOR: "数据点间隔",
    POINT_MARKER_OPACITY: "数据点不透明度", SCALAR_COLOR_RANGE: "标量颜色范围",
}


def has_presentation_styles(targets: dict[str, Any]) -> bool:
    return any(prop in (CATEGORICAL_DISPLAY, SCALE_DOMAIN, SCALAR_COLOR_RANGE, *LEGIBILITY_LABELS, *LINE_STYLE_PROPERTIES, *POINT_STYLE_PROPERTIES)
               for edit in targets.values() for prop in edit["properties"])


def edit_value_text(value: Any, prop: str | None = None) -> str:
    if prop == CATEGORICAL_DISPLAY:
        return display_changes(value)
    if prop in LEGIBILITY_LABELS:
        return legibility_value_text(prop, value)
    if isinstance(value, dict):
        return _viewport_value(value) if "minimum" in value else "自动刻度"
    if isinstance(value, list):
        return ", ".join(map(str, value)) if value else "隐藏主刻度"
    return str(value)


def _viewport_value(rule: dict[str, Any]) -> str:
    return ", ".join(str(end["value"]) if end["mode"] == "fixed" else
                     "zero" if end["mode"] == "auto_zero_if_nonnegative" else "auto"
                     for end in (rule["minimum"], rule["maximum"]))


def _parse_viewport(text: str) -> dict[str, Any]:
    values = text.lower().replace("，", ",").split(",")
    if len(values) != 2:
        raise ValueError("Supply both endpoints")
    result = {}
    for name, part in zip(("minimum", "maximum"), values, strict=True):
        token = part.strip()
        if token == "auto":
            result[name] = {"mode": "auto"}
        elif token == "zero" and name == "minimum":
            result[name] = {"mode": "auto_zero_if_nonnegative"}
        else:
            number = float(token)
            if not isfinite(number):
                raise ValueError("Nonfinite endpoint")
            result[name] = {"mode": "fixed", "value": number}
    return result


class ArchivePresentationDraft(QtWidgets.QDialog):
    """An unsaved Qt draft; durable ownership stays in the plot intent service."""

    def __init__(self, parent: QtWidgets.QWidget, summary: dict[str, Any],
                 submit: Callable[[list[dict[str, Any]]], tuple[bool, str]]) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑当前图")
        self.resize(570, 400)
        self.viewport = QtWidgets.QLabel()
        self.viewport.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.viewport.setWordWrap(True)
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
        self.categorical = CategoricalControls()
        self._value_editor.addWidget(self.categorical)
        self.legibility = LegibilityControls()
        self._value_editor.addWidget(self.legibility)
        form.addRow(self.viewport)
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
        if prop == CATEGORICAL_DISPLAY:
            self._value_editor.setCurrentWidget(self.categorical)
            staged = next((edit["value"] for i in range(self.pending.count())
                           if (edit := self.pending.item(i).data(QtCore.Qt.ItemDataRole.UserRole))["target_id"] == target
                           and edit["property"] == prop), None)
            self.categorical.configure(self._targets[target]["categorical_display"], staged)
            self.viewport.hide()
            return
        if prop in LEGIBILITY_LABELS:
            self._value_editor.setCurrentWidget(self.legibility)
            self.viewport.setVisible(True)
            self.viewport.setText(self.legibility.configure(prop, self._targets[target]))
            return
        self._value_editor.setCurrentWidget(self.markers if prop == POINT_MARKER else self.value)
        self.value.clear()
        self.viewport.setVisible(prop in (SCALE_DOMAIN, SCALAR_COLOR_RANGE))
        self.value.setPlaceholderText({
            SCALE_DOMAIN: "最小值, 最大值；auto 为自动，zero 为非负时从 0 起",
            SCALAR_COLOR_RANGE: "最小值, 最大值；保持原 Z 单位",
            "axis.ticks": "例如 0, 5, 10；留空恢复自动刻度" if self._summary.get("domain_semantics")
                          else "例如 0, 5, 10；留空隐藏主刻度",
            LINE_COLOR: "例如 #2878B5", POINT_COLOR: "例如 #2878B5", LINE_WIDTH: "例如 0.8",
            POINT_MARKER_THIN_FACTOR: "例如 5（每 5 个点标记一次）", POINT_MARKER_OPACITY: "0 至 1",
        }.get(prop, "输入替换文字"))
        if prop == SCALE_DOMAIN:
            viewport = self._targets[target]["viewport"]
            low, high = viewport["domain"]
            self.viewport.setText(f"当前实际范围：{low:g} 至 {high:g} {viewport['unit']}。只改变视窗，不删原始数据。")
            self.value.setText(_viewport_value(viewport["domain_rule"]))
        elif prop == SCALAR_COLOR_RANGE:
            color = self._targets[target]["scalar_color"]
            low, high = color["range"]
            self.viewport.setText(f"当前色标：{low:g} 至 {high:g} {color['unit']}。只改变颜色映射，不改原值或缺测点。")
            self.value.setText(edit_value_text(color["range"]))
        elif prop == POINT_MARKER and prop in self._targets[target].get("style_values", {}):
            self.markers.setCurrentText(self._targets[target]["style_values"][prop])
        elif prop in self._targets[target].get("style_values", {}):
            self.value.setText(edit_value_text(self._targets[target]["style_values"][prop]))
        elif prop == "axis.label":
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
            if prop == CATEGORICAL_DISPLAY:
                value = self.categorical.value()
            elif prop in LEGIBILITY_LABELS:
                value = self.legibility.value(prop)
            elif prop == "axis.ticks":
                value = parse_major_ticks(raw, automatic=bool(self._summary.get("domain_semantics")))
            elif prop == SCALE_DOMAIN:
                value = _parse_viewport(raw)
            elif prop == SCALAR_COLOR_RANGE:
                value = parse_major_ticks(raw, automatic=False)
                if len(value) != 2 or value[0] >= value[1]:
                    raise ValueError("Color limits must be finite and increasing")
            elif prop in (LINE_WIDTH, POINT_MARKER_OPACITY):
                value = float(raw)
                if not isfinite(value):
                    raise ValueError
            elif prop == POINT_MARKER_THIN_FACTOR:
                value = int(raw)
            elif prop == POINT_MARKER:
                value = self.markers.currentText()
            elif prop in (LINE_COLOR, POINT_COLOR) and not QtCore.QRegularExpression(COLOR["pattern"]).match(raw).hasMatch():
                raise ValueError
        except ValueError:
            self.message.setText(f"「{EDIT_LABELS[prop]}」格式不正确。")
            return

        item = next((row for index in range(self.pending.count())
                     if (row := self.pending.item(index)).data(QtCore.Qt.ItemDataRole.UserRole)["target_id"] == target
                     and row.data(QtCore.Qt.ItemDataRole.UserRole)["property"] == prop), None)
        if item is None:
            if self.pending.count() and (prop == SCALAR_COLOR_RANGE or any(
                    self.pending.item(index).data(QtCore.Qt.ItemDataRole.UserRole)["property"] == SCALAR_COLOR_RANGE
                    for index in range(self.pending.count()))):
                self.message.setText("请单独核对并保存标量颜色范围；先移除其他草稿修改。")
                return
            item = QtWidgets.QListWidgetItem(self.pending)
        item.setData(QtCore.Qt.ItemDataRole.UserRole, {"property": prop, "target_id": target, "value": value})
        item.setText(f"{self._targets[target]['label']} ({target}) · {EDIT_LABELS[prop]} → {edit_value_text(value, prop)}")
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


def draft_recovery_notes(recovery: dict[str, Any]) -> list[str]:
    old, current = recovery["baseline_revision"], recovery["current_revision"]
    notes = ([f"草稿基于修订 {old['revision']}；磁盘已保存修订 {current['revision']}。"]
             if current is not None else [f"草稿基于修订 {old['revision']}。"])
    reason = recovery.get("reason")
    if reason:
        notes.append({
            "project_identity_changed": "这个路径上的项目不是草稿所属的项目。",
            "current_session_stale": "核对期间磁盘版本又变了。",
            "baseline_not_exact": "无法确认草稿所依据的版本。",
            "scientific_state_changed": "原始数据或科学设置已经变化；请在新版里重新核对。",
            "overlapping_or_changed_target": "磁盘和草稿对同一属性的更改不一致。",
        }.get(reason, f"无法核对这个新版（{reason}）。"))
    for item in recovery["comparisons"]:
        prop = item["property"]
        prefix = {"conflict": "冲突：", "already_present": "磁盘已包含："}.get(item["status"], "")
        notes.append(f"{prefix}{item['label']} ({item['target_id']}) · {EDIT_LABELS[prop]}\n"
                     f"草稿起点：{edit_value_text(item['before'], prop)}\n"
                     f"磁盘版本：{edit_value_text(item['current'], prop)}\n"
                     f"草稿要求：{edit_value_text(item['proposed'], prop)}")
    return notes


def presentation_review_notes(plan: dict[str, Any]) -> list[str]:
    summaries = draft_recovery_notes(plan["draft_recovery"]) if "draft_recovery" in plan else []
    for edit in plan.get("edits", [plan]):
        target, prop = edit["target"], edit["property"]
        unit = edit["target_context"].get("unit")
        summaries.append(f"{target['label']} ({target['id']}) · {EDIT_LABELS[prop]}\n"
                         f"{edit_value_text(edit['before'], prop)} → {edit_value_text(edit['after'], prop)}"
                         + (f" · 单位不变：{unit}" if unit else "")
                         + ("（未改变）" if edit["status"] == "no_change" else ""))
    for change in plan.get("changes", ()):
        if change.get("derived"):
            summaries.append(f"{change['target']} 实际范围：{edit_value_text(change['before'])} → {edit_value_text(change['after'])}")
    if appearance := plan.get("appearance"):
        before, after = appearance["before"], appearance["after"]
        for axis, new in after["axes"].items():
            old = before["axes"][axis]
            for field, label in (("domain", "范围"), ("ticks", "刻度")):
                if new[field] != old[field]:
                    summaries.append(f"{axis.upper()} 轴{label}：{old[field]} → {new[field]}")
        hidden = [item["label"] for item in after["layers"] if not item["visible"]]
        if hidden:
            summaries.append("当前图隐藏（保留原始观测）：" + "、".join(hidden))
    if plan.get("clipped_geometry"):
        summaries.append("视窗之外的图形元素不会显示；原始观测仍保留。")
    return summaries


def parse_major_ticks(text: str, *, automatic: bool) -> list[float] | dict[str, str]:
    literal = text.strip()
    if not literal:
        return {"mode": "automatic"} if automatic else []
    value = [float(part) for part in literal.replace("，", ",").split(",")]
    if not all(isfinite(number) for number in value):
        raise ValueError("Nonfinite axis ticks")
    return value


def editor_intent_address(summary: dict[str, Any]) -> dict[str, Any]:
    return {"plot_id": summary["plot_id"], "base_revision": summary["revision"],
            "idempotency_key": uuid4().hex}


def create_presentation_editor(parent: QtWidgets.QWidget, summary: dict[str, Any], status: QtWidgets.QLabel,
                               edit: Callable[[dict[str, Any]], bool]) -> ArchivePresentationDraft:
    def submit(edits: list[dict[str, Any]]) -> tuple[bool, str]:
        request = {**editor_intent_address(summary), **(edits[0] if len(edits) == 1 else {"edits": edits})}
        before = status.text()
        submitted = edit(request)
        detail = status.text()
        return submitted, detail if before != detail or submitted else "未保存。可继续修改或取消草稿。"

    return ArchivePresentationDraft(parent, summary, submit)



def native_review_problem(error: BaseException) -> str | None:
    if isinstance(error, EngineError) and error.repair.get("action") == "review_again":
        return "未保存：原生预览已失效或不可用。请重新核对生成新预览，再确认保存。"
    return None


def show_archive_apply_error(status: QtWidgets.QLabel, error: EngineError, disable_editing: Callable[[], None]) -> None:
    if message := native_review_problem(error):
        status.setText(message)
    else:
        disable_editing()
        status.setText(f"未保存：{error} 请读取最新版本，再核对后保存。")


def release_native_approval(approval: dict[str, Any]) -> None:
    review_id = approval.get("review", {}).get("review_id")
    if review_id is not None:
        from sciplot_core.project_lifecycle.archive_native_review import discard_native_review

        # Private custody has a bounded lifetime even if it is leased at dismissal.
        with suppress(EngineError, OSError):
            discard_native_review(review_id)


def review_archive_edit(
    parent: QtWidgets.QWidget, status: QtWidgets.QLabel, request: dict[str, Any], *,
    service: PlotService, plot: Path, summary: dict[str, Any], preview_session: ProjectFileSession | None,
    approve: Callable[[QtWidgets.QWidget, QtWidgets.QLabel, dict[str, Any]], bool],
    save: Callable[[dict[str, Any]], bool], disable_editing: Callable[[], None],
    draft_recovery: dict[str, Any] | None = None,
) -> bool:
    approval: dict[str, Any] = {}
    accepted = False
    try:
        plan = project_file_intent(service, plot, {
            **request, "mode": "plan", "expected_project_id": summary["project_id"],
            "expected_revision": summary["revision_token"].to_payload(),
        }, preview_session=preview_session)
        approval = plan.get("apply_request", {})
        if draft_recovery is not None:
            plan = {**plan, "draft_recovery": draft_recovery}
        accepted = approve(parent, status, plan)
        if not accepted:
            return False
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        can_fix = (isinstance(parent, ArchivePresentationDraft) and isinstance(exc, (DocumentError, EngineError))
                   and exc.reason_code in {"plot_intent_invalid", "plot_intent_invalid_value",
                       "figure_current_view_domain", "figure_fixed_ticks_domain_conflict", "figure_empty_visible_layer"})
        if not can_fix:
            disable_editing()
        status.setText(f"未保存：{exc}" + ("" if can_fix else " 请读取最新版本。"))
        return False
    finally:
        if not accepted:
            release_native_approval(approval)
    return save(approval)
