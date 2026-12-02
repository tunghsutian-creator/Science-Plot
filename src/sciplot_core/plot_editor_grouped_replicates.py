"""Review an exact repeated-measure group in the selected native figure."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PyQt6 import QtCore, QtWidgets

from sciplot_core.archive_plot_view import ArchiveNativeView

_ERRORS = (OSError, ValueError, RuntimeError, KeyError)
_PAGE = 20


class GroupedReplicateInspection(QtWidgets.QDialog):
    """Read held scientific evidence; publishing stays with the existing native window."""

    def __init__(self, parent: QtWidgets.QWidget, summary: dict[str, Any], borrow: Callable[[], ArchiveNativeView],
                 publish: Callable[[], str] | None) -> None:
        super().__init__(parent)
        self._borrow, self._page = borrow, 0
        self.setWindowTitle(f"实测重复与统计 · r{summary['revision']}")
        self.resize(710, 535)
        layout = QtWidgets.QVBoxLayout(self)
        self.group = QtWidgets.QComboBox()
        self.group.setAccessibleName("选择实际样品与条件")
        for layer_id, target in summary["grouped_replicate_report"]["targets"].items():
            self.group.addItem(f"{target['label']} · 实际样品 {target['sample']}", layer_id)
        layout.addWidget(self.group)
        self.details = QtWidgets.QPlainTextEdit()
        self.details.setAccessibleName("所选组原值、有效样本数、缺测数、均值与样本标准差")
        self.details.setReadOnly(True)
        layout.addWidget(self.details, 1)
        paging = QtWidgets.QHBoxLayout()
        self.previous, self.next = QtWidgets.QPushButton("上一页"), QtWidgets.QPushButton("下一页")
        self.page_label = QtWidgets.QLabel()
        self.previous.clicked.connect(lambda: self._read(self._page - _PAGE))
        self.next.clicked.connect(lambda: self._read(self._page + _PAGE))
        paging.addWidget(self.previous)
        paging.addWidget(self.next)
        paging.addWidget(self.page_label, 1)
        layout.addLayout(paging)
        self.notice = QtWidgets.QLabel()
        self.notice.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self.export = QtWidgets.QPushButton("交付本图 PDF 和源数据…")
        if publish is not None:
            buttons.addButton(self.export, QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
            self.export.clicked.connect(lambda: self._publish(publish))
        else:
            self.export.hide()
        layout.addWidget(buttons)
        self.group.currentIndexChanged.connect(lambda: self._read(0))
        self._read(0)

    def _read(self, start: int) -> None:
        self.previous.setEnabled(False)
        self.next.setEnabled(False)
        self.export.setEnabled(False)
        self.page_label.clear()
        self.notice.clear()
        try:
            from sciplot_core.project_lifecycle.project_file_grouped_replicates import read_grouped_replicates

            view = self._borrow()
            selector = {"target": self.group.currentData(), "point_start": start}
            result = read_grouped_replicates(view.session, view.owner, view.document, selector, page_size=_PAGE)
            self._borrow()
            self.details.setPlainText(_group_text(result))
            self._page = start
            stop = start + len(result["points"])
            self.page_label.setText(f"原始物理顺序：{start + 1}–{stop} / {result['point_count']}")
            self.previous.setEnabled(start > 0)
            self.next.setEnabled(stop < result["point_count"])
            self.export.setEnabled(True)
        except _ERRORS as exc:
            self.details.setPlainText(f"未能读取封存分组：{exc}")

    def _publish(self, publish: Callable[[], str]) -> None:
        try:
            self._borrow()
        except _ERRORS as exc:
            self.notice.setText(f"未导出：{exc}")
            self.export.setEnabled(False)
            return
        if message := publish():
            self.notice.setText(message)


def _group_text(result: dict[str, Any]) -> str:
    group, source = result["group"], result["source"]
    bounds, unit = group["plotted"], group["unit"]
    sheet = source["sheet"] or "原始文本表"
    lines = [
        f"实际样品 ID：{group['sample']} · 条件：{group['condition']} · 图例：{group['label']}",
        f"分类轴标签：{group['category_label']}",
        f"{group['quantity']} · 有效 n={group['n']}，排除缺测 {group['missing_n']}",
        f"均值 {group['mean']} {unit} · 样本标准差 {group['sample_sd']} {unit}（ddof={group['ddof']}）",
        f"图中均值与误差线端点：{bounds['mean']}；[{bounds['low']}, {bounds['high']}] {unit}",
        f"{sheet} · 原件 SHA-256：{source['sha256']}",
        "原始物理行与列（从 0 开始）：",
    ]
    for point in result["points"]:
        value = "缺测（未计入）" if point["status"] == "excluded_missing" else f"{point['value']} {unit}"
        lines.append(f"行 {point['row_index']}，列 {point['column_index']}：{value}")
    return "\n".join(lines)


def archive_grouped_replicates_action(window: QtWidgets.QMainWindow, path: Path,
                                      current: Callable[[], dict[str, Any]], *,
                                      publish: Callable[[dict[str, Any]], str]) -> Callable[[dict[str, Any]], None]:
    menu = window.menuBar().addMenu("重复测量")
    action = menu.addAction("核对当前图的分组与实测行…")
    menu.menuAction().setVisible(False)

    def show() -> None:
        selected = current()
        view = selected.get("native_export_view")
        if not isinstance(view, ArchiveNativeView) or not selected.get("grouped_replicate_report"):
            return

        def borrow() -> ArchiveNativeView:
            if current().get("native_export_view") is not view:
                raise ValueError("原选定图已切换；请重新打开实测分组。")
            view.require_current_observation(path, selected["project_id"], selected["revision_token"])
            return view

        dialog = GroupedReplicateInspection(window, selected, borrow,
                                          (lambda: publish(selected)) if selected.get("supports_figure_source_data") else None)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    action.triggered.connect(show)
    return lambda summary: menu.menuAction().setVisible(bool(summary.get("grouped_replicate_report")))
