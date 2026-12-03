"""Native editor for the same project catalogue seen by CLI and MCP."""

from collections.abc import Callable
from pathlib import Path
from subprocess import SubprocessError
from typing import Any
from uuid import uuid4

from PyQt6 import QtCore, QtWidgets

from sciplot_core.plot_editor_style_cohort import SavePending, apply_catalogue_styles, edit_catalogue_categories
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_catalog import project_file_catalog


class CatalogDialog(QtWidgets.QDialog):
    STYLES_FINISHED = 2

    def __init__(self, parent: QtWidgets.QWidget, record: dict[str, Any], pending: SavePending) -> None:
        super().__init__(parent)
        self.record = record
        self._pending = pending
        self.outcome = ""
        self.path = Path(record["project_file"])
        self.setWindowTitle("项目图目录")
        self.resize(510, 480)
        layout = QtWidgets.QVBoxLayout(self)
        self.figures = QtWidgets.QListWidget()
        self.figures.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        layout.addWidget(self.figures)
        self.fork = QtWidgets.QPushButton("将所选图另存为项目…")
        self.fork.clicked.connect(self._fork_selected)
        self.issue = QtWidgets.QPushButton("交付可返还的副本…")
        self.issue.clicked.connect(self._issue_selected)
        self.feedback = QtWidgets.QLabel()
        self.feedback.setWordWrap(True)
        self.feedback.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.publish = QtWidgets.QPushButton("核对并出版所选图…")
        self.publish.clicked.connect(self._publish_selected)
        export_actions = QtWidgets.QHBoxLayout()
        export_actions.addWidget(self.fork)
        export_actions.addWidget(self.issue)
        export_actions.addWidget(self.publish)
        layout.addLayout(export_actions)
        for row in record["items"]:
            item = QtWidgets.QListWidgetItem()
            item.setData(QtCore.Qt.ItemDataRole.UserRole, row)
            self._display(item, row)
            self.figures.addItem(item)
        row_controls = QtWidgets.QHBoxLayout()
        self.name = QtWidgets.QLineEdit()
        self.name.setAccessibleName("项目图名称")
        self.name.setPlaceholderText("选择一张图改名；留空恢复自动名称")
        self.name.setMaxLength(200)
        row_controls.addWidget(self.name)
        for delta, label in ((-1, "上移"), (1, "下移")):
            button = QtWidgets.QPushButton(label)
            button.clicked.connect(lambda _=False, offset=delta: self._move(offset))
            row_controls.addWidget(button)
        layout.addLayout(row_controls)
        style = self._style_controls()
        layout.addWidget(style)
        style.setVisible(self.figures.count() > 1)
        layout.addWidget(self.feedback)
        box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Save
                                         | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)
        self.figures.itemSelectionChanged.connect(self._selected)
        self.name.textEdited.connect(self._edit_name)
        self._selected()

    def _style_controls(self) -> QtWidgets.QGroupBox:
        group = QtWidgets.QGroupBox("统一所选图的样式")
        layout = QtWidgets.QFormLayout(group)
        self.donor = QtWidgets.QComboBox()
        self.donor.setAccessibleName("样式来源图")
        self.donor.addItem("明确选择一张来源图", None)
        for row in self.record["items"]:
            self.donor.addItem(f'{row["name"] or row["label"]} [{row["figure_id"]}]', row["plot_id"])
        self.skip_styles = QtWidgets.QCheckBox("保留目标中没有匹配的曲线")
        self.style_review = QtWidgets.QPushButton("核对统一样式…")
        self.style_review.setToolTip("选定来源后，在上方多选其他目标图。默认遇到未匹配样品时停止。")
        self.donor.currentIndexChanged.connect(self._style_selection)
        self.style_review.clicked.connect(self._apply_styles)
        self.category_edit = QtWidgets.QPushButton("分别编辑所选分类图…")
        self.category_edit.clicked.connect(self._categorical)
        layout.addRow(self.category_edit)
        layout.addRow("样式来源", self.donor)
        layout.addRow(self.skip_styles, self.style_review)
        return group

    def _style_selection(self) -> None:
        self.category_edit.setEnabled(self._saveable_selection() and len(self.selected_plot_ids()) > 1)
        donor = self.donor.currentData()
        self.style_review.setEnabled(bool(donor) and self._saveable_selection() and donor not in self.selected_plot_ids())

    def _categorical(self):
        try:
            finished, self.outcome = edit_catalogue_categories(
                self, self.path, self.record, self.selected_plot_ids(), self._pending)
        except (EngineError, ValueError, OSError, RuntimeError, SubprocessError) as error:
            self.feedback.setText(f"未保存分类图：{error}")
            return
        if finished:
            self.done(self.STYLES_FINISHED)
        else:
            self.feedback.setText(self.outcome)

    def _apply_styles(self) -> None:
        try:
            finished, self.outcome = apply_catalogue_styles(
                self, self.path, self.record, self.donor.currentData(), self.selected_plot_ids(),
                skip_unmatched=self.skip_styles.isChecked(), pending=self._pending)
        except EngineError as error:
            if error.reason_code == "style_recipe_sample_missing":
                sample = error.repair["sample"]
                self.feedback.setText(f"未保存样式：来源没有样品「{sample}」的匹配曲线。可明确选择保留这条曲线。")
            else:
                self.feedback.setText(f"未保存样式：{error}")
            return
        except (ValueError, OSError, RuntimeError, SubprocessError) as error:
            self.feedback.setText(f"未保存样式：{error}")
            return
        if finished:
            self.done(self.STYLES_FINISHED)
        else:
            self.feedback.setText(self.outcome)

    def _saveable_selection(self) -> bool:
        return bool(self.selected_plot_ids()) and self._items() == [
            {key: row[key] for key in ("plot_id", "name")} for row in self.record["items"]]

    def _publish_selected(self) -> None:
        from sciplot_core.plot_editor_paper import publish_catalogue_selection

        if not self._saveable_selection():
            return
        try:
            notice = publish_catalogue_selection(self, self.path, self.record, self.selected_plot_ids())
        except (OSError, ValueError, RuntimeError, SubprocessError) as error:
            self.feedback.setText(f"未出版所选图：{error}")
            return
        if notice:
            self.feedback.setText(notice)

    def _fork_selected(self) -> None:
        from sciplot_core.plot_editor_fork import save_selected_project

        if not self._saveable_selection():
            return
        try:
            result = save_selected_project(self, self.path, project_id=self.record["project_id"],
                                           generation=self.record["generation"], plot_ids=self.selected_plot_ids())
        except (ValueError, OSError, RuntimeError) as error:
            self.feedback.setText(str(error))
            return
        if result is not None:
            self.feedback.setText(f"已另存 {result['figures']} 张图：{result['path']}")

    def _issue_selected(self) -> None:
        from sciplot_core.plot_editor_editable_handoff import issue_editable_handoff

        if not self._saveable_selection():
            return
        try:
            notice = issue_editable_handoff(self, self.path, project_id=self.record["project_id"],
                generation=self.record["generation"], plot_ids=self.selected_plot_ids())
        except (ValueError, OSError, RuntimeError) as error:
            self.feedback.setText(str(error))
            return
        if notice is not None:
            try:
                self.record = project_file_catalog(self.path)
            except (ValueError, OSError, RuntimeError) as error:
                notice += f"\n无法刷新图目录：{error}"
                self.issue.setEnabled(False)
            self.feedback.setText(notice)

    @staticmethod
    def _display(item: QtWidgets.QListWidgetItem, row: dict[str, Any]) -> None:
        item.setText(f'{row["name"] or row["label"]}   [{row["figure_id"]}]')

    def _selection_actions(self) -> None:
        allowed = self._saveable_selection()
        self.fork.setEnabled(allowed)
        self.issue.setEnabled(allowed)
        self.publish.setEnabled(allowed)
        self._style_selection()

    def _selected(self) -> None:
        selected = self.figures.selectedItems()
        one = len(selected) == 1
        self._selection_actions()
        self.name.setEnabled(one)
        with QtCore.QSignalBlocker(self.name):
            self.name.setText((selected[0].data(QtCore.Qt.ItemDataRole.UserRole)["name"] or "") if one else "")

    def _edit_name(self, text: str) -> None:
        selected = self.figures.selectedItems()
        if len(selected) == 1:
            item = selected[0]
            row = item.data(QtCore.Qt.ItemDataRole.UserRole)
            row["name"] = text.strip() or None
            item.setData(QtCore.Qt.ItemDataRole.UserRole, row)
            self._display(item, row)
            self._selection_actions()

    def _move(self, offset: int) -> None:
        selected = self.figures.selectedItems()
        if len(selected) != 1:
            return
        current = self.figures.row(selected[0])
        target = current + offset
        if 0 <= target < self.figures.count():
            item = self.figures.takeItem(current)
            self.figures.insertItem(target, item)
            self.figures.setCurrentItem(item)
            self._selection_actions()

    def _rows(self) -> list[dict[str, Any]]:
        return [self.figures.item(i).data(QtCore.Qt.ItemDataRole.UserRole) for i in range(self.figures.count())]

    def selected_plot_ids(self) -> list[str]:
        indexes = sorted(self.figures.row(item) for item in self.figures.selectedItems())
        return [self.figures.item(i).data(QtCore.Qt.ItemDataRole.UserRole)["plot_id"] for i in indexes]

    def _items(self) -> list[dict[str, Any]]:
        return [{key: row[key] for key in ("plot_id", "name")} for row in self._rows()]

    def request(self) -> dict[str, Any]:
        return {"expected_project_id": self.record["project_id"], "expected_generation": self.record["generation"],
                "idempotency_key": uuid4().hex,
                "items": self._items()}


def catalog_button(parent: QtWidgets.QWidget, path: Path, status: QtWidgets.QLabel,
                   available: Callable[[], str | None], refresh: Callable[[], None],
                   confirm_pending: SavePending) -> QtWidgets.QPushButton:
    title = "管理项目图目录…"
    button = QtWidgets.QPushButton(title)
    pending: dict[str, Any] | None = None

    def open_catalog() -> None:
        nonlocal pending
        project_id = available()
        if project_id is None:
            status.setText("请先处理当前草稿或待确认的保存，再打开项目图目录。")
            return
        try:
            if pending is None:
                record = project_file_catalog(path)
                if record["project_id"] != project_id:
                    raise ValueError("该路径上的项目已被替换，请重新打开。")
                if not record["items"]:
                    status.setText("这个项目还没有保存的图。")
                    return
                dialog = CatalogDialog(parent, record, confirm_pending)
                try:
                    decision = dialog.exec()
                    if decision == CatalogDialog.STYLES_FINISHED:
                        if dialog.outcome:  # Uncertain saves already have a distinct status and recovery.
                            refresh()
                            status.setText(dialog.outcome + " " + status.text())
                        return
                    if decision != QtWidgets.QDialog.DialogCode.Accepted:
                        return
                    pending = dialog.request()
                finally:
                    dialog.deleteLater()
            result = project_file_catalog(path, pending)
        except (ValueError, OSError, RuntimeError) as error:
            uncertain = isinstance(error, EngineError) and error.reason_code == "project_file_catalog_unconfirmed"
            if not uncertain:
                pending = None
            button.setText("核对目录保存…" if uncertain else title)
            status.setText(str(error))
            return
        pending = None
        button.setText(title)
        if result["status"] != "unchanged":
            refresh()

    button.clicked.connect(open_catalog)
    return button
