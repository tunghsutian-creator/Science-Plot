"""Read saved paper pages in the native editor; composition owns every write and export."""

from collections.abc import Callable
from pathlib import Path
from subprocess import SubprocessError
from typing import Any

from PyQt6 import QtCore, QtWidgets

from sciplot_core.plot_editor_dialogs import confirm

def paper_pages_button(parent: QtWidgets.QWidget, path: Path, project_id: Callable[[], str | None],
                       refresh_original: Callable[[], None]) -> QtWidgets.QPushButton:
    def open_pages() -> None:
        identity = project_id()
        if identity is not None:
            dialog = PaperPages(parent, path, identity)
            dialog.exec()
            dialog.deleteLater()
            refresh_original()

    button = QtWidgets.QPushButton("查看稿件版面…", parent)
    button.clicked.connect(open_pages)
    return button


class PaperPages(QtWidgets.QDialog):
    def __init__(self, parent: QtWidgets.QWidget, path: Path, project_id: str) -> None:
        super().__init__(parent)
        self.path, self.project_id = path, project_id
        self.setWindowTitle(f"{path.name} · 稿件版面")
        self.resize(680, 420)
        layout = QtWidgets.QVBoxLayout(self)
        self.pages = QtWidgets.QComboBox()
        self.pages.setAccessibleName("选择稿件版面")
        layout.addWidget(self.pages)
        self.grid = QtWidgets.QTableWidget()
        self.grid.setAccessibleName("版面面板位置和来源")
        self.grid.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        for header in (self.grid.horizontalHeader(), self.grid.verticalHeader()):
            header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
            header.hide()
        layout.addWidget(self.grid, 1)
        self.status = QtWidgets.QLabel()
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QtWidgets.QHBoxLayout()
        layout.addLayout(buttons)
        self.update_panel = QtWidgets.QPushButton("核对并更新所选面板…")
        self.export_page = QtWidgets.QPushButton("导出版面 PDF…")
        self.refresh = QtWidgets.QPushButton("读取最新版本")
        self.back = QtWidgets.QPushButton("返回原图")
        for button in (self.update_panel, self.export_page, self.refresh, self.back):
            buttons.addWidget(button)
        self.pages.currentIndexChanged.connect(self.load_page)
        self.grid.itemSelectionChanged.connect(self._selection_changed)
        self.update_panel.clicked.connect(self._rebind)
        self.export_page.clicked.connect(self._export)
        self.refresh.clicked.connect(self.reload)
        self.back.clicked.connect(self.accept)
        self.page: dict[str, Any] | None = None
        self.reload()

    def _request(self, action: str, **fields: Any) -> dict[str, Any] | None:
        from sciplot_core.panel_assembly.service import compose

        try:
            result = compose({"action": action, "project_file": str(self.path), **fields})
            if "project_id" in result and result["project_id"] != self.project_id:
                raise ValueError("同一路径的项目已被替换。请关闭窗口，重新打开项目。")
            return result
        except (OSError, ValueError, RuntimeError, SubprocessError) as exc:
            self._clear_page()
            self.status.setText(f"操作未确认：{exc} 请读取最新版本。")
            return None

    def _clear_page(self) -> None:
        self.page = None
        self.grid.clearSpans()
        self.grid.clearContents()
        self.grid.setRowCount(0)
        self.update_panel.setEnabled(False)
        self.export_page.setEnabled(False)

    def reload(self) -> None:
        selected = self.pages.currentData()
        self._clear_page()
        listing = self._request("archive-list")
        with QtCore.QSignalBlocker(self.pages):
            self.pages.clear()
            if listing is None:
                return
            stale = {issue["page_id"] for issue in listing["source_issues"]}
            for page in listing["pages"]:
                key = page["page_id"]
                name = page["name"] + ("（有待更新面板）" if key in stale else "")
                self.pages.addItem(name, key)
            if self.pages.count():
                self.pages.setCurrentIndex(max(0, self.pages.findData(selected)))
        self.load_page()

    def load_page(self) -> None:
        self._clear_page()
        page_id = self.pages.currentData()
        if page_id is None:
            self.status.setText("项目里还没有保存的版面。原图仍可查看和编辑。")
            return
        page = self._request("archive-inspect", page_id=page_id)
        if page is None:
            return
        self.page = page
        grid = page["layout"]
        self.grid.setRowCount(grid["rows"])
        self.grid.setColumnCount(grid["columns"])
        issues = {issue["panel_id"]: issue for issue in page["source_issues"]}
        labels = {cell["id"]: cell["label"] for cell in page["resolved_layout"]["panels"]}
        for panel in page["panels"]:
            key, binding = panel["id"], panel["source"]["binding"]
            issue = issues.get(key)
            text = f"{labels[key]} · {key}\n"
            if panel["source"]["kind"] == "archive_figure":
                text += f"{binding['plot_id']} · r{binding['revision']}"
            else:
                text += binding["media_type"]
            if issue:
                change = {"missing": "原图缺失", "scientific": "科研数据或定义已变", "presentation": "图形样式已变",
                          "revision": "来源修订已变"}.get(issue.get("change"), "嵌入素材无效")
                revision = (issue.get("current_source") or {}).get("revision")
                text += f"\n{change}" + (f" → r{revision}" if revision is not None else "")
            item = QtWidgets.QTableWidgetItem(text)
            item.setToolTip(text)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, issue)
            row, col = panel["row"], panel["column"]
            if panel["row_span"] > 1 or panel["column_span"] > 1:
                self.grid.setSpan(row, col, panel["row_span"], panel["column_span"])
            self.grid.setItem(row, col, item)
        self.export_page.setEnabled(bool(page["panels"]) and not issues)
        self.status.setText(f"{page['name']} · 修订 {page['revision']} · {grid['width_mm']:g} × "
                            f"{grid['height_mm']:g} mm · {len(page['panels'])} 个面板"
                            + (f"；{len(issues)} 个来源需处理，暂不可导出。" if issues else "。"))

    def _selected_issue(self) -> dict[str, Any] | None:
        items = self.grid.selectedItems()
        return items[0].data(QtCore.Qt.ItemDataRole.UserRole) if items else None

    def _selection_changed(self) -> None:
        issue = self._selected_issue()
        self.update_panel.setEnabled(bool(self.page and issue and issue.get("current_source")))

    def _rebind(self) -> None:
        page, issue = self.page, self._selected_issue()
        if not page or not issue or not issue.get("current_source"):
            return
        revision = issue["current_source"]["revision"]
        if not confirm(self, "核对来源修订", f"{page['name']} · {issue['panel_id']}\n"
                       f"{issue['plot_id']}：由 r{issue['bound_revision']} 更新到 r{revision}。其他面板不变。"):
            return
        if self._request("archive-apply", page_id=page["page_id"], expected_revision=page["revision"],
                         expected_project_id=self.project_id,
                         operations=[{"op": "rebind_figure", "id": issue["panel_id"],
                                      "expected_plot_revision": revision}]) is not None:
            self.reload()

    def _export(self) -> None:
        page = self.page
        if not page or not self.export_page.isEnabled():
            return
        proposed = self.path.with_name(f"{self.path.stem} - {page['page_id']}.pdf")
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(self, "导出版面 PDF", str(proposed), "PDF (*.pdf)",
                             options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
        if not filename:
            return
        output = filename if filename.lower().endswith(".pdf") else filename + ".pdf"
        if self._request("archive-export-pdf", page_id=page["page_id"], expected_revision=page["revision"],
                         expected_project_id=self.project_id, out=output) is not None:
            self.status.setText(f"已导出 {page['name']} 修订 {page['revision']}：{output}")
