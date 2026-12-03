"""Issue a selected editable copy only after reviewing its explicit return scope."""

from pathlib import Path
from typing import Any

from PyQt6 import QtCore, QtWidgets

from sciplot_core.plot_editor_dialogs import confirm
from sciplot_core.plot_editor_fork import _copy_disclosure, _destination, _selected_options
from sciplot_core.plot_editor_presentation import EDIT_LABELS
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_handoff_scope import handoff_scope
from sciplot_core.project_lifecycle.project_file_summary import project_file_summary

_RETURNABLE = {"axis.label", "axis.ticks", "annotation.text", "series.display_label", "series.visible",
               "line.color", "line.width", "point.color", "point.marker", "point.marker_opacity",
               "point.marker_thin_factor", "legend.columns", "legend.location", "legend.order",
               "categorical.display"}


class HandoffScopeDialog(QtWidgets.QDialog):
    """Only a checked editable field, measured curve, or panel may be proposed later."""

    def __init__(self, parent, choices: list[tuple[str, dict[str, Any]]]) -> None:
        super().__init__(parent)
        self.setWindowTitle("只授权可明确返还的内容")
        self.resize(680, 510)
        self.scope = QtWidgets.QListWidget()
        self.scope.setAccessibleName("可获授权的精确操作")
        for label, edit in choices:
            item = QtWidgets.QListWidgetItem(label, self.scope)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, edit)
            item.setCheckState(QtCore.Qt.CheckState.Unchecked)
        layout = QtWidgets.QVBoxLayout(self)
        heading = QtWidgets.QLabel("副本可独立编辑。只有在这里明确勾选的更改，才可提交原项目审阅。")
        heading.setWordWrap(True)
        layout.addWidget(heading)
        layout.addWidget(self.scope)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.plan = buttons.addButton("核对完整原件和授权范围…", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.plan.clicked.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.scope.itemChanged.connect(lambda: self.plan.setEnabled(bool(self.selected())))
        self.plan.setEnabled(False)

    def selected(self) -> list[dict[str, Any]]:
        return [item.data(QtCore.Qt.ItemDataRole.UserRole) for i in range(self.scope.count())
                if (item := self.scope.item(i)).checkState() == QtCore.Qt.CheckState.Checked]


def _scope_choices(source: Path, options: dict[str, Any], plot_ids: list[str], page: dict[str, Any] | None):
    choices = []
    for plot in plot_ids:
        summary = project_file_summary(source, plot)
        if (summary["project_id"], summary["generation"]) != (options["expected_project_id"], options["expected_generation"]):
            raise ValueError("原项目已更新。请重新读取后再检查授权范围。")
        for target, info in summary["edit_targets"].items():
            for prop in info["properties"]:
                if prop in _RETURNABLE:
                    choices.append((f"{plot} · {info['label']} · {EDIT_LABELS.get(prop, prop)}",
                                    {"kind": "appearance", "plot_id": plot, "target_id": target, "property": prop}))
        for target, info in summary.get("curve_trace_targets", {}).items():
            choices.append((f"{plot} · {info.get('label') or target} · 原始测量值",
                            {"kind": "science", "plot_id": plot, "target_id": target}))
    if page is not None:
        for panel in page["panels"]:
            if panel["source"]["kind"] == "archive_figure":
                choices.append((f"稿件 {page['name']} / {panel['id']} · 精确更新来源绑定",
                                {"kind": "layout", "page_id": page["page_id"], "panel_id": panel["id"]}))
    return choices


def issue_editable_handoff(parent: QtWidgets.QWidget, source: Path, *, project_id: str, generation: str,
                           plot_ids: list[str] | None = None, page: dict[str, Any] | None = None) -> str | None:
    target = _destination(parent, source, "交付可向原项目提案的副本")
    if target is None:
        return None
    if page is None:
        if not plot_ids:
            return None
        options = _selected_options(source, project_id, generation, plot_ids)
    else:
        options = {"expected_project_id": project_id, "expected_generation": generation,
                   "selection": {"page": {"page_id": page["page_id"], "expected_revision": page["revision"]}}}
        plot_ids = list(dict.fromkeys(panel["source"]["binding"]["plot_id"] for panel in page["panels"]
                                     if panel["source"]["kind"] == "archive_figure"))
    choices = _scope_choices(source, options, plot_ids, page)
    if not choices:
        raise ValueError("所选内容没有可以授权返还的实测图或版面。")
    dialog = HandoffScopeDialog(parent, choices)
    try:
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted or not (edits := dialog.selected()):
            return None
    finally:
        dialog.deleteLater()
    plan = handoff_scope(source, {**options, "mode": "plan", "output_file": str(target), "allowed_edits": edits})
    shown = {tuple(sorted(edit.items())): label for label, edit in choices}
    allowed = "\n".join(f"• {shown[tuple(sorted(edit.items()))]}" for edit in plan["allowed_edits"])
    disclosure = _copy_disclosure(plan, target, returning=True)
    if not confirm(parent, "确认授权此副本并记录到原项目", disclosure + f"\n\n准确授权范围：\n{allowed}", scroll=True):
        return None
    try:
        result = handoff_scope(source, plan["apply_request"])
    except EngineError as error:
        if error.reason_code != "editable_handoff_save_unconfirmed":
            raise
        request = {"mode": "lookup", "expected_project_id": project_id, "handoff_id": plan["handoff_id"]}
        try:
            result = handoff_scope(source, request)
        except (ValueError, OSError, RuntimeError) as lookup_error:
            raise ValueError(f"请核对同一授权编号 {plan['handoff_id']}，不要重新签发：{lookup_error}") from error
    if result["status"] != "saved":
        raise ValueError("未确认授权回执。请核对同一授权编号，不要重新签发。")
    return f"已签发并在原项目记载授权 {result['handoff_id']}：\n{target}"
