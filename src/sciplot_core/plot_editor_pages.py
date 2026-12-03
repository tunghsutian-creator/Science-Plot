"""Author and publish saved paper pages in the native editor; composition owns every write and export."""

from collections.abc import Callable
from pathlib import Path
from subprocess import SubprocessError
from typing import Any
from uuid import uuid4

from PyQt6 import QtCore, QtWidgets

from sciplot_core.panel_assembly.archive import read_archive_page_workspace
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.plot_editor_dialogs import confirm
from sciplot_core.plot_editor_saved_pages import EXPORT_FORMATS, SavedPageActions
from sciplot_core.project_lifecycle.project_file_summary import (
    figure_choices, project_file_read_session, saved_project_file_entries,
)

_EXPORT_STALE = {"assembly_archive_source_stale", "assembly_revision_conflict", "assembly_archive_changed"}


_SOURCE_CHANGES = {"missing": "原图缺失", "scientific": "科研数据或定义已变",
                   "presentation": "图形样式已变", "revision": "来源修订已变"}


def paper_pages_button(parent: QtWidgets.QWidget, path: Path, project_id: Callable[[], str | None],
                       refresh_original: Callable[[], None], can_review: Callable[[], bool]) -> QtWidgets.QPushButton:
    def open_pages() -> None:
        identity = project_id()
        if identity is not None:
            dialog = PaperPages(parent, path, identity, can_review=can_review)
            dialog.exec()
            dialog.deleteLater()
            refresh_original()

    button = QtWidgets.QPushButton("查看稿件版面…", parent)
    button.clicked.connect(open_pages)
    return button


class PaperPages(QtWidgets.QDialog):
    def __init__(self, parent: QtWidgets.QWidget, path: Path, project_id: str, *,
                 can_review: Callable[[], bool] = lambda: True) -> None:
        super().__init__(parent)
        self.path, self.project_id, self.can_review = path, project_id, can_review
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
        self.saved_actions = SavedPageActions(self)
        layout.addWidget(self.saved_actions.view, 1)
        self.status = QtWidgets.QLabel()
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        buttons = QtWidgets.QHBoxLayout()
        layout.addLayout(buttons)
        self.new_page = QtWidgets.QPushButton("新建版面…")
        self.add_figure = QtWidgets.QPushButton("添加原图…")
        self.move_panel = QtWidgets.QPushButton("移动或交换面板…")
        self.update_panel = QtWidgets.QPushButton("更新所选面板…")
        self.update_sources = QtWidgets.QPushButton("核对并更新多个来源…")
        self.export_page = self.saved_actions.export
        self.review_page = QtWidgets.QPushButton("编辑并预审印刷版面…")
        self.inspect_panel = QtWidgets.QPushButton("检查所选面板的实测数据…")
        self.inspect_panel.clicked.connect(self._inspect_panel)
        self.refresh = QtWidgets.QPushButton("读取最新版本")
        self.back = QtWidgets.QPushButton("返回原图")
        for button in (self.new_page, self.add_figure, self.move_panel, self.update_panel, self.update_sources):
            buttons.addWidget(button)
        delivery = QtWidgets.QHBoxLayout()
        layout.addLayout(delivery)
        for button in (self.review_page, self.saved_actions.fork, self.saved_actions.preview,
                       self.export_page, self.refresh, self.back):
            delivery.addWidget(button)
        self.pages.currentIndexChanged.connect(self.load_page)
        self.grid.itemSelectionChanged.connect(self._selection_changed)
        self.new_page.clicked.connect(self._create)
        self.add_figure.clicked.connect(self._add)
        self.move_panel.clicked.connect(self._move)
        self.update_panel.clicked.connect(self._rebind)
        self.update_sources.clicked.connect(self._rebind_many)
        self.review_page.clicked.connect(self._review_page)
        copy = QtWidgets.QHBoxLayout()
        copy.addWidget(self.saved_actions.saved)
        copy.addWidget(self.saved_actions.copy_project)
        copy.addWidget(self.saved_actions.issue)
        self.review_portfolio = QtWidgets.QPushButton("核对并交付多个版本…")
        self.review_portfolio.clicked.connect(self._review_portfolio)
        self.reuse_issue = QtWidgets.QPushButton("沿用已交付稿件…")
        self.reuse_issue.clicked.connect(self._review_prior_issues)
        copy.addWidget(self.review_portfolio)
        copy.addWidget(self.reuse_issue)
        self.transfer_in = QtWidgets.QPushButton("核对布点、导入、更正、返还或恢复…")
        self.transfer_in.clicked.connect(self._transfer_in)
        copy.addWidget(self.transfer_in)
        self.physical_window = QtWidgets.QPushButton("对齐物理观察范围…")
        self.physical_window.clicked.connect(self._physical_window)
        copy.addWidget(self.physical_window)
        copy.addWidget(self.inspect_panel)
        layout.addLayout(copy)
        self.refresh.clicked.connect(self.reload)
        self.back.clicked.connect(self.accept)
        self.page: dict[str, Any] | None = None
        self._page_generation: str | None = None
        self.reload()

    def _request(self, action: str, **fields: Any) -> dict[str, Any] | None:
        from sciplot_core.panel_assembly.service import compose

        try:
            result = compose({"action": action, "project_file": str(self.path), **fields})
            if result["project_id"] != self.project_id:
                raise AssemblyError("project_file_identity_conflict", "同一路径的项目已被替换。请重新打开原项目。")
            return result
        except (OSError, ValueError, RuntimeError, SubprocessError) as exc:
            if action.startswith("archive-export-") and isinstance(exc, AssemblyError) and exc.code in _EXPORT_STALE:
                self.reload()
                if self.page is not None:
                    self.status.setText(f"未导出：{exc} {self.status.text()}")
            else:
                self._show_failure(exc, placing=action == "archive-apply")
            return None

    def _show_failure(self, exc: Exception, *, placing: bool = False) -> None:
        code = exc.code if isinstance(exc, AssemblyError) else None
        if code == "assembly_output_exists":
            self.status.setText("目标已存在，未覆盖。请换一个名称再导出。")
            return
        if placing and code == "figure_layout_cell":
            self.status.setText("目标位置放不下面板，版面未改。请选择其他位置。")
            return
        self._clear_page()
        if code == "project_file_identity_conflict":
            with QtCore.QSignalBlocker(self.pages):
                self.pages.clear()
            self.new_page.setEnabled(False)
            self.review_page.setEnabled(False)
            self.status.setText("同一路径的项目已被替换。请关闭窗口，重新打开项目。")
        else:
            self.status.setText(f"操作未确认：{exc} 请读取最新版本。")

    def _clear_page(self) -> None:
        self.page = None
        self.saved_actions.update(None)
        self.grid.clearSpans()
        self.grid.clearContents()
        self.grid.setRowCount(0)
        for button in (self.add_figure, self.move_panel, self.update_panel, self.update_sources,
                       self.export_page, self.inspect_panel):
            button.setEnabled(False)

    def reload(self, *, selected: str | None = None) -> None:
        self._read_page(selected or self.pages.currentData())

    def load_page(self) -> None:
        self._read_page(self.pages.currentData(), known_generation=self._page_generation)

    def _read_page(self, selected: str | None, *, known_generation: str | None = None) -> None:
        self._clear_page()
        try:
            view = read_archive_page_workspace(self.path, expected_project_id=self.project_id, page_id=selected,
                                               known_generation=known_generation)
        except (OSError, ValueError, RuntimeError) as exc:
            self.new_page.setEnabled(False)
            self.review_page.setEnabled(False)
            self._show_failure(exc)
            return
        self._page_generation = view["generation"]
        page, listing = view["selected"], view["listing"]
        if listing is not None:
            with QtCore.QSignalBlocker(self.pages):
                self.pages.clear()
                stale = {issue["page_id"] for issue in listing["source_issues"]}
                for row in listing["pages"]:
                    key = row["page_id"]
                    self.pages.addItem(row["name"] + ("（有待更新面板）" if key in stale else ""), key)
                self.pages.setCurrentIndex(self.pages.findData(page["page_id"]) if page else -1)
        self.new_page.setEnabled(True)
        self.review_page.setEnabled(self.can_review() and (page is None or not page["source_issues"]))
        self.review_page.setToolTip("请先处理当前图的草稿或待确认的保存。" if not self.can_review() else "")
        if page is None:
            self.status.setText("项目里还没有保存的版面。可新建版面并添加项目里的原图。")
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
                change = _SOURCE_CHANGES.get(issue.get("change"), "嵌入素材无效")
                revision = (issue.get("current_source") or {}).get("revision")
                text += f"\n{change}" + (f" → r{revision}" if revision is not None else "")
            item = QtWidgets.QTableWidgetItem(text)
            item.setToolTip(text)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, (key, issue))
            row, col = panel["row"], panel["column"]
            if panel["row_span"] > 1 or panel["column_span"] > 1:
                self.grid.setSpan(row, col, panel["row_span"], panel["column_span"])
            self.grid.setItem(row, col, item)
        self.add_figure.setEnabled(bool(self._cells(page)))
        self.update_sources.setEnabled(sum(bool(issue.get("current_source")) for issue in issues.values()) > 1)
        self.saved_actions.update(page)
        self.status.setText(f"{page['name']} · 修订 {page['revision']} · {grid['width_mm']:g} × "
                            f"{grid['height_mm']:g} mm · {len(page['panels'])} 个面板"
                            + (f"；{len(issues)} 个来源已变化；默认不导出。" if issues else "。"))

    def _selected(self) -> tuple[str | None, dict[str, Any] | None]:
        items = self.grid.selectedItems()
        return items[0].data(QtCore.Qt.ItemDataRole.UserRole) if items else (None, None)

    def _selection_changed(self) -> None:
        panel, issue = self._selected()
        self.move_panel.setEnabled(self.page is not None and panel is not None)
        self.inspect_panel.setEnabled(self.page is not None and panel is not None)
        self.update_panel.setEnabled(bool(self.page and issue and issue.get("current_source")))

    def _inspect_panel(self) -> None:
        panel, _ = self._selected()
        if self.page is None or panel is None:
            return
        from sciplot_core.plot_editor_paper_hits import inspect_paper_panel

        try:
            inspect_paper_panel(self, self.path, self.page["page_token"], panel)
        except (OSError, ValueError, RuntimeError, SubprocessError) as exc:
            self.status.setText(f"不能读取面板证据：{exc}")

    def _figures(self) -> list[dict[str, Any]]:
        try:
            with project_file_read_session(self.path) as session:
                if session.project_id != self.project_id:
                    raise AssemblyError("project_file_identity_conflict", "The project file changed.")
                choices = figure_choices(session, saved_project_file_entries(session), include_content=True)
        except (OSError, ValueError, RuntimeError) as exc:
            self._show_failure(exc)
            return []
        available = [choice for choice in choices if "revision" in choice]
        if not available:
            self.status.setText("项目里没有可添加的已保存原图。")
        return available

    def _figure_box(self) -> QtWidgets.QComboBox:
        box = QtWidgets.QComboBox()
        for figure in self._figures():
            box.addItem(f"{figure['label']} · r{figure['revision']}", figure)
        return box

    def _entry_form(self, title: str, fields: list[tuple[str, QtWidgets.QWidget]]) -> bool:
        from sciplot_core.plot_editor_page_draft import page_entry_form

        return page_entry_form(self, title, fields)

    @staticmethod
    def _cells(page: dict[str, Any], *, allow_swap: bool = False) -> dict[str, tuple[int, int, bool]]:
        panels = {(r, c): panel for panel in page["panels"]
                  for r in range(panel["row"], panel["row"] + panel["row_span"])
                  for c in range(panel["column"], panel["column"] + panel["column_span"])}
        cells = {}
        for row in range(page["layout"]["rows"]):
            for col in range(page["layout"]["columns"]):
                panel = panels.get((row, col))
                if panel is None:
                    cells[f"第 {row+1} 行，第 {col+1} 列"] = (row, col, False)
                elif allow_swap and (row, col) == (panel["row"], panel["column"]):
                    cells[f"第 {row+1} 行，第 {col+1} 列（交换 {panel['label'] or panel['id']}）"] = (row, col, True)
        return cells

    def _apply(self, operations: list[dict[str, Any]], *, page_id: str, expected_revision: int | None) -> None:
        if self._request("archive-apply", page_id=page_id, expected_revision=expected_revision,
                         expected_project_id=self.project_id, operations=operations) is not None:
            self.reload(selected=page_id)

    def _binding(self, figure: dict[str, Any], row: int, col: int) -> dict[str, Any]:
        from sciplot_core.panel_assembly.document import archive_figure_binding

        return {"op": "add_figure", "id": "panel-" + uuid4().hex[:12], "row": row, "column": col,
                "plot_id": figure["plot_id"], "expected_figure_binding": archive_figure_binding(self.project_id, figure)}

    def _create(self) -> None:
        figure = self._figure_box()
        if not figure.count():
            return
        name = QtWidgets.QLineEdit(f"版面 {self.pages.count() + 1}")
        name.setMaxLength(80)
        grid = {}
        for key, high, default in (("rows", 16, 1), ("columns", 16, 2),
                                   ("width_mm", 1000, 235), ("height_mm", 1000, 100)):
            size = QtWidgets.QSpinBox()
            size.setRange(1, high)
            size.setValue(default)
            grid[key] = size
        fields = list(zip(("行数", "列数", "宽度 (mm)", "高度 (mm)"), grid.values(), strict=True))
        if not self._entry_form("新建版面", [("名称", name), *fields, ("首张原图", figure)]):
            return
        if not name.text().strip():
            self.status.setText("请填写版面名称。")
            return
        operation = {"op": "create_page", "name": name.text().strip(), **{k: v.value() for k, v in grid.items()}}
        self._apply([operation, self._binding(figure.currentData(), 0, 0)],
                    page_id="page-" + uuid4().hex[:12], expected_revision=None)

    def _add(self) -> None:
        page = self.page
        if page is None:
            return
        figure = self._figure_box()
        cells = self._cells(page)
        if not figure.count() or not cells:
            return
        cell = QtWidgets.QComboBox()
        cell.addItems(list(cells))
        if not self._entry_form("添加原图", [("原图", figure), ("空位", cell)]):
            return
        row, col, _ = cells[cell.currentText()]
        self._apply([self._binding(figure.currentData(), row, col)],
                    page_id=page["page_id"], expected_revision=page["revision"])

    def _move(self) -> None:
        page = self.page
        selected, _ = self._selected()
        if page is None or selected is None:
            return
        panel = next(item for item in page["panels"] if item["id"] == selected)
        cells = {label: cell for label, cell in self._cells(page, allow_swap=True).items()
                 if cell[:2] != (panel["row"], panel["column"])}
        if not cells:
            self.status.setText("当前版面没有其他可选位置。")
            return
        destination, accepted = QtWidgets.QInputDialog.getItem(
            self, "移动或交换面板", "目标位置", list(cells), editable=False)
        if accepted:
            row, col, swap = cells[destination]
            self._apply([{"op": "move_panel", "id": selected, "row": row, "column": col, "swap": swap}],
                        page_id=page["page_id"], expected_revision=page["revision"])

    def _apply_bindings(self, page: dict[str, Any], issues: list[dict[str, Any]]) -> None:
        if issues:
            self._apply([{"op": "rebind_figure", "id": issue["panel_id"],
                          "expected_plot_revision": issue["current_source"]["revision"],
                          "expected_figure_binding": issue["current_source"]} for issue in issues],
                        page_id=page["page_id"], expected_revision=page["revision"])

    def _rebind(self) -> None:
        page, (_, issue) = self.page, self._selected()
        if not page or not issue or not issue.get("current_source"):
            return
        revision = issue["current_source"]["revision"]
        if confirm(self, "核对来源修订", f"{page['name']} · {issue['panel_id']}\n"
                   f"{issue['plot_id']}：由 r{issue['bound_revision']} 更新到 r{revision}。\n"
                   f"{_SOURCE_CHANGES[issue['change']]}。其他面板不变。"):
            self._apply_bindings(page, [issue])

    def _rebind_many(self) -> None:
        page = self.page
        if page is None:
            return
        issues = [issue for issue in page["source_issues"] if issue.get("current_source")]
        if len(issues) < 2:
            return
        choices = QtWidgets.QListWidget()
        for issue in issues:
            current = issue["current_source"]["revision"]
            item = QtWidgets.QListWidgetItem(
                f"{issue['panel_id']} · r{issue['bound_revision']} → r{current} · {_SOURCE_CHANGES[issue['change']]}")
            item.setCheckState(QtCore.Qt.CheckState.Checked if issue["change"] == "presentation"
                               else QtCore.Qt.CheckState.Unchecked)
            choices.addItem(item)
        if self._entry_form(f"核对来源修订 · {page['name']}", [("选择本次更新的面板", choices)]):
            self._apply_bindings(page, [issue for idx, issue in enumerate(issues)
                                        if choices.item(idx).checkState() == QtCore.Qt.CheckState.Checked])

    def _physical_window(self) -> None:
        from sciplot_core.plot_editor_physical_window import review_physical_window

        if not self.can_review():
            self.status.setText("请先处理当前图的草稿或待确认的保存。")
            return
        try:
            message = review_physical_window(self, self.path, self.project_id)
            self.reload()
            self.status.setText(message)
        except (OSError, ValueError, RuntimeError, SubprocessError) as exc:
            self.status.setText(f"未保存：{exc}")

    def _transfer_in(self) -> None:
        from sciplot_core.plot_editor_transfer import review_transfer
        from sciplot_core.project_lifecycle.errors import EngineError

        if not self.can_review() or self._page_generation is None:
            self.status.setText("请先处理草稿或待确认的保存，再审核此项目的更改。")
            return
        name, _ = QtWidgets.QFileDialog.getOpenFileName(self, "打开精确导入、更正或历史恢复清单", str(self.path.parent),
                                                       "项目更改清单 (*.json)")
        if name:
            try:
                message = review_transfer(self, self.path, self.project_id, self._page_generation, Path(name))
                self.reload()
                self.status.setText(message)
            except EngineError as exc:
                details = "、".join(f"{label}：{exc.repair[key]}" for key, label in (
                    ("recipient_plot_id", "本地原图"), ("base_transfer_key", "初始转移记录"),
                    ("plot_id", "原图"), ("page_id", "版面"), ("panel_id", "面板"),
                ) if key in exc.repair)
                self.status.setText(f"未保存：{exc}" + (f"\n{details}" if details else ""))
            except (OSError, ValueError, RuntimeError, SubprocessError) as exc:
                self.status.setText(f"未保存：{exc}")

    def _review_prior_issues(self) -> None:
        from sciplot_core.plot_editor_paper_prior import fresh_item_label, review_from_prior
        from sciplot_core.task_paper_contract import PAPER_PAGE_TRIO

        if not self.can_review():
            self.status.setText("请先处理当前图的草稿或待确认的保存。")
            return
        fresh = []
        if self.page is not None and not self.page["source_issues"]:
            name, pid = self.page["name"], self.page["page_token"]["page_id"]
            choice = {"label": fresh_item_label(pid), "display_name": name, "expected_page": self.page["page_token"],
                      "kind": "page", "policy": "current", "formats": list(PAPER_PAGE_TRIO)}
            fresh.append(choice)
            if panel := self._selected()[0]:
                fresh.append({**choice, "label": fresh_item_label(pid, panel), "kind": "panel", "panel_id": panel})
        try:
            self.status.setText(review_from_prior(self, self.path, self.project_id, fresh))
        except (OSError, ValueError, RuntimeError, SubprocessError) as exc:
            self.status.setText(f"未交付：{exc}")

    def _review_portfolio(self) -> None:
        from sciplot_core.plot_editor_paper_portfolio import review_portfolio

        if not self.can_review():
            self.status.setText("请先处理当前图的草稿或待确认的保存。")
            return
        name, _ = QtWidgets.QFileDialog.getOpenFileName(self, "打开精确版本交付清单", str(self.path.parent),
                                                       "稿件交付清单 (*.json)")
        if name:
            try:
                self.status.setText(review_portfolio(self, self.path, self.project_id, Path(name)))
            except (OSError, ValueError, RuntimeError, SubprocessError) as exc:
                self.status.setText(f"未交付：{exc}")

    def _review_page(self) -> None:
        from sciplot_core.plot_editor_page_draft import edit_page_draft

        if self._page_generation is not None and self.can_review():
            result = edit_page_draft(self, self.page, self._selected()[0], project=self.project_id,
                generation=self._page_generation, path=str(self.path), new_name=f"版面 {self.pages.count() + 1}",
                formats=EXPORT_FORMATS, figures=self._figure_box, bind=self._binding)
            if result:
                self.reload(selected=result["page_id"])
                state = "；已交付审核版" if result.get("delivery") else "；未交付" if result.get("delivery_error") else ""
                self.status.setText(f"已确认保存修订 {result['revision']}{state}。{self.status.text()}")
