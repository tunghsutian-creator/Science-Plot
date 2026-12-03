"""Resolve explicitly addressed return conflicts before the shared native preview."""

import json
from typing import Any

from PyQt6 import QtWidgets

_CHOICES = {
    "keep_parent": "保留原项目当前值",
    "take_return": "采用这份返还提案",
    "set_aside": "本次暂不处理",
}
_STATUS = {"conflict": "冲突", "ready": "可合并", "unchanged": "没有变化",
           "unsupported": "本次不可采用", "already_present": "原项目已有同一结果"}


def return_comparisons_text(rows: list[dict[str, Any]]) -> str:
    lines = []
    for row in rows:
        state = _STATUS.get(row["status"], row["status"])
        choice = row.get("resolution")
        label = f"{state} · {row['donor_project_id']} → {row['recipient_plot_id']} · " \
                f"{row['property']} / {row['target_id']}"
        if choice in _CHOICES:
            label += f" · {_CHOICES[choice]}"
        if row.get("reason"):
            label += f"\n  {row['reason']}"
        for axis, change in row.get("physical_changes", {}).items():
            if first := change["first"]:
                region = row["proposed"][axis]["region"]
                label += (f"\n  {axis.upper()} 原始列 {region['column_index']}：{change['count']} 行改变；"
                          f"首个改动在行 {first['row_index']}（从 0 开始），"
                          f"{first['before']} → {first['after']} {region['unit']}")
        for key, caption in (("before", "原授权值"), ("current", "原项目当前值"), ("proposed", "提案值")):
            if key in row:
                label += f"\n  {caption}：{json.dumps(row[key], ensure_ascii=False)}"
        lines.append(label)
    return "\n".join(lines)


def branch_return_text(report: dict[str, Any]) -> str:
    lines = [return_comparisons_text(report["comparisons"])]
    for item in report.get("impact", ()):
        action = "明确更新" if item["action"] == "rebind" else "保留已存绑定"
        lines.append(f"版面 {item['page_id']} / {item['panel_id']}：{action}。")
    lines.append("只把批准的更改保存到原项目。副本、未选面板和已交付文件保持原样。")
    return "\n".join(lines)


class ReturnConflictChoices(QtWidgets.QDialog):
    """No guessed winner: explicitly choose an outcome for every conflicting operation."""

    def __init__(self, parent, rows: list[dict[str, Any]], initial: list[dict[str, str]]) -> None:
        super().__init__(parent)
        self.setWindowTitle("核对返还提案和冲突")
        self.resize(770, 560)
        layout = QtWidgets.QVBoxLayout(self)
        self.facts = QtWidgets.QPlainTextEdit(return_comparisons_text(rows), readOnly=True)
        self.facts.setAccessibleName("全部可合并及冲突的返还内容")
        layout.addWidget(self.facts, 1)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        controls = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(controls)
        self.choices = {}
        prior = {choice["conflict_id"]: choice["choice"] for choice in initial}
        for row in rows:
            if row["status"] not in {"conflict", "unsupported"}:
                continue
            box = QtWidgets.QComboBox()
            label = f"{row['property']} · {row['target_id']} [{row['donor_project_id']}]"
            box.setAccessibleName(label)
            box.addItem("明确选择处理方式", None)
            options = (tuple(_CHOICES) if row.get("reason") == "overlapping_field"
                       and row["property"] != "source_measurements" else ("keep_parent", "set_aside"))
            for value in options:
                box.addItem(_CHOICES[value], value)
            conflict = row["id"]
            box.setCurrentIndex(max(0, box.findData(prior.get(conflict))))
            form.addRow(label, box)
            self.choices[conflict] = box
        scroll.setWidget(controls)
        layout.addWidget(scroll)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.continue_review = buttons.addButton("查看所选内容的原生预审…", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.continue_review.clicked.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for box in self.choices.values():
            box.currentIndexChanged.connect(self._sync)
        self._sync()

    def _sync(self) -> None:
        self.continue_review.setEnabled(bool(self.choices) and all(box.currentData() for box in self.choices.values()))

    def resolutions(self) -> list[dict[str, str]]:
        return [{"conflict_id": key, "choice": box.currentData()} for key, box in self.choices.items()]


def choose_return_resolutions(parent, rows: list[dict[str, Any]], initial: list[dict[str, str]]) -> list[dict[str, str]] | None:
    dialog = ReturnConflictChoices(parent, rows, initial)
    try:
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted and dialog.continue_review.isEnabled():
            return dialog.resolutions()
        return None
    finally:
        dialog.deleteLater()
