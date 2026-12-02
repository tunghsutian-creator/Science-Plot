"""Inspect the selected saved scalar cell without rendering or editing its measurement."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PyQt6 import QtWidgets

from sciplot_core.archive_plot_view import ArchiveNativeView
from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository

_STATES = {"measured": "实测", "blank_z": "原行已测坐标，Z 缺测", "unobserved": "该坐标组合未观测，没有原始行"}


class ScalarCellInspector(QtWidgets.QDialog):
    def __init__(self, parent: QtWidgets.QWidget, report: dict[str, Any],
                 read: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        super().__init__(parent)
        self._report, self._read = report, read
        revision = report["selector"]["expected_revision"]["revision"]
        self.setWindowTitle(f"标量图封存单元格 · r{revision} · 只读")
        self.resize(650, 375)
        self.mark = QtWidgets.QComboBox()
        for target, info in report["targets"].items():
            self.mark.addItem(info["label"] or target, target)
        self.row, self.column = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        self.row.setAccessibleName("网格行（自零起）")
        self.column.setAccessibleName("网格列（自零起）")
        self.peek = QtWidgets.QPushButton("读取此单元格")
        self.details = QtWidgets.QPlainTextEdit()
        self.details.setAccessibleName("原始单元格、单位和封存出处")
        self.details.setReadOnly(True)
        form = QtWidgets.QFormLayout()
        form.addRow("标量字段", self.mark)
        form.addRow("网格行（自零起）", self.row)
        form.addRow("网格列（自零起）", self.column)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.peek)
        layout.addWidget(self.details, 1)
        controls = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        controls.rejected.connect(self.reject)
        layout.addWidget(controls)
        self.mark.currentIndexChanged.connect(self._set_indices)
        self.row.valueChanged.connect(self.details.clear)
        self.column.valueChanged.connect(self.details.clear)
        self.peek.clicked.connect(self._show_cell)
        self._set_indices()

    def _set_indices(self) -> None:
        rows, columns = self._report["targets"][self.mark.currentData()]["grid_shape"]
        self.row.setRange(0, rows - 1)
        self.column.setRange(0, columns - 1)
        self.details.clear()

    def _show_cell(self) -> None:
        r, c = self.row.value(), self.column.value()
        try:
            report = self._read({**self._report["selector"], "target": self.mark.currentData(),
                "cell_window": {"row_start": r, "row_end": r + 1, "column_start": c, "column_end": c + 1}})
            source = report["source"]
            low, high = report["color_range"]
            cell, = report["cells"]
            lines = [
                _STATES[cell["status"]],
                f"网格中心 X={cell['x']} {report['columns']['x']['unit']}；Y={cell['y']} {report['columns']['y']['unit']}",
                f"颜色范围 {low:g} 到 {high:g} {report['z_unit']}（只改变显示）",
                f"封存原件 {source['file_name']} · {source['sheet'] or '原始文本表'}",
                f"SHA-256 {source['sha256']}",
            ]
            if cell["raw"] is not None:
                lines.append(f"原始物理行 {cell['source_row_index']}（行列自零起）")
                for axis, column in report["columns"].items():
                    value = cell["raw"][axis]
                    lines.append(f"{axis.upper()} · 列 {column['column_index']} {column['label']}："
                                 + ("缺测" if value is None else f"{value} {column['unit']}"))
            if cell["display"]["z"] is not None:
                lines.append(f"图上颜色所用 Z={cell['display']['z']} {report['z_unit']}；不是原值替代。")
            self.details.setPlainText("\n".join(lines))
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            self.details.setPlainText(f"未读取所选封存单元格：{exc}")


def inspect_scalar_cells(parent: QtWidgets.QWidget, summary: dict[str, Any],
                         read: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
    dialog = ScalarCellInspector(parent, summary["scalar_cell_report"], read)
    try:
        dialog.exec()
    finally:
        dialog.deleteLater()


def archive_scalar_action(window: QtWidgets.QMainWindow, path: Path,
                          current: Callable[[], dict[str, Any]]) -> Callable[[dict[str, Any]], None]:
    menu = window.menuBar().addMenu("标量图")
    action = menu.addAction("读取封存单元格…")
    menu.menuAction().setVisible(False)

    def open_inspector() -> None:
        selected = current()
        view = selected.get("native_export_view")
        if not isinstance(view, ArchiveNativeView) or not selected.get("scalar_cell_report", {}).get("targets"):
            return

        def fence() -> None:
            if current().get("native_export_view") is not view:
                raise ValueError("已切换图。请关闭当前窗口并重新读取。")
            view.require_current_observation(path, selected["project_id"], selected["revision_token"])

        def read(selector: dict[str, Any]) -> dict[str, Any]:
            from sciplot_core.project_lifecycle.project_file_scalar_cells import read_scalar_cells

            fence()
            owner = AttachedProjectRepository(view.owner.attachment, logical_members=True)
            result = read_scalar_cells(view.session, owner, view.document, selector)
            fence()
            return result

        inspect_scalar_cells(window, selected, read)

    action.triggered.connect(open_inspector)
    return lambda summary: menu.menuAction().setVisible(bool(summary.get("scalar_cell_report", {}).get("targets")))
