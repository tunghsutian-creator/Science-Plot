"""Gather explicit previously issued sources for the existing native portfolio review."""

from collections.abc import Callable
from pathlib import Path
import re
from typing import Any

from PyQt6 import QtCore, QtWidgets

from sciplot_core.plot_editor_paper_portfolio import review_portfolio_request
from sciplot_core.task_paper_contract import review_paper_request_schema

Record = dict[str, Any]
_ERRORS = (OSError, ValueError, RuntimeError, KeyError)
_LABEL = re.compile(review_paper_request_schema()["properties"]["items"]["items"]["oneOf"][0]["properties"]["label"]["pattern"])


def _pin_name(item: Record) -> str:
    page = item["expected_page"]
    panel = f" / 面板 {item['panel_id']}" if item["kind"] == "panel" else ""
    return f"{page['page_id']}{panel} · 版面 r{page['revision']}"


def fresh_item_label(page_id: str, panel_id: str | None = None) -> str:
    """Use durable IDs for filenames and keep the user's page title as display text."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", "_".join(("Fresh", page_id, *([panel_id] if panel_id else []))))[:64]


class PriorIssueDraft(QtWidgets.QDialog):
    """Choose recorded issue objects, never infer ownership from delivered filenames."""

    def __init__(self, parent: QtWidgets.QWidget, here: Path, project_id: str, fresh: list[Record],
                 read: Callable[[Path, Path, str], Record]) -> None:
        super().__init__(parent)
        self.setWindowTitle("从已交付版本组建新稿件")
        self.resize(860, 550)
        self.here, self.project_id, self._read = here, project_id, read
        self.origins: dict[str, Record] = {}
        self.title = QtWidgets.QLineEdit("稿件交付")
        self.candidates = QtWidgets.QComboBox()
        self.candidates.setAccessibleName("选择已核证的旧交付项或新绘制项")
        self.exact = QtWidgets.QCheckBox("使用旧交付绑定的修订（不以当前版本替换）")
        self.exact.setChecked(True)
        self.exact.setEnabled(False)
        self.reused_formats = {fmt: QtWidgets.QCheckBox(text) for fmt, text in
                               (("tiff_300", "300 dpi TIFF"), ("source_data", "原始数据 CSV"))}
        for control in self.reused_formats.values():
            control.setEnabled(False)
        self.label = QtWidgets.QLineEdit()
        self.label.setPlaceholderText("例如 Figure-3；英文或数字开头，可用 - 和 _")
        self.items = QtWidgets.QListWidget()
        self.items.setAccessibleName("本次有序交付项")
        self.status = QtWidgets.QLabel("先选择旧审核凭证及它现在的交付目录。")
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.add_origin = QtWidgets.QPushButton("添加旧审核凭证与交付目录…")
        self.add_origin.clicked.connect(self._add_origin)
        self.add = QtWidgets.QPushButton("加入所选交付项")
        self.add.clicked.connect(self._append)
        self.remove = QtWidgets.QPushButton("移除所选项")
        self.remove.clicked.connect(self._remove)
        self.review = QtWidgets.QPushButton("提交原生预审…")
        self.review.clicked.connect(self._start)
        layout = QtWidgets.QVBoxLayout(self)
        fields = QtWidgets.QFormLayout()
        fields.addRow("新稿件标题", self.title)
        fields.addRow(self.add_origin)
        fields.addRow("交付来源", self.candidates)
        fields.addRow(self.exact)
        optional = QtWidgets.QHBoxLayout()
        for control in self.reused_formats.values():
            optional.addWidget(control)
        fields.addRow("沿用文件（PDF 必选）", optional)
        fields.addRow("本次交付项名", self.label)
        layout.addLayout(fields)
        actions = QtWidgets.QHBoxLayout()
        for action in (self.add, self.remove):
            actions.addWidget(action)
        layout.addLayout(actions)
        layout.addWidget(self.items, 1)
        layout.addWidget(self.status)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.addButton(self.review, QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.draft: tuple[Record, Path] | None = None
        self.candidates.addItem("明确选择一个交付项", None)
        for item in fresh:
            human = item.get("display_name", item["expected_page"]["page_id"])
            candidate = {key: value for key, value in item.items() if key != "display_name"}
            self.candidates.addItem(f"本次原生绘制 · {human} · {_pin_name(candidate)}", candidate)
        self.candidates.currentIndexChanged.connect(self._selected)

    def _selected(self) -> None:
        item = self.candidates.currentData()
        self.label.setText(item["label"] if item is not None else "")
        self.exact.setEnabled(bool(item and "reuse_from" in item and item.get("history_role") != "superseded"))
        self.exact.setChecked(True)
        for fmt, control in self.reused_formats.items():
            available = bool(item and "reuse_from" in item and fmt in item["formats"])
            control.setEnabled(available)
            control.setChecked(available)
        if item is not None and (source := item.get("reuse_from")):
            picked = self.origins[source["issue_id"]]
            self.status.setText(f"审核 {picked['review_id']}\n旧交付目录：{picked['delivery_dir']}")
        elif item is not None:
            self.status.setText("此项将在本次原生绘制，不沿用旧文件。")

    def _add_origin(self) -> None:
        path = QtWidgets.QFileDialog.getExistingDirectory(self, "选择已经批准的旧稿件审核目录", str(self.here))
        if not path:
            return
        try:
            moved = QtWidgets.QFileDialog.getExistingDirectory(self, "选择该旧稿件现有交付文件夹", str(self.here))
            if moved:
                self.add_inventory(self._read(Path(path), Path(moved), self.project_id))
        except _ERRORS as exc:
            self.status.setText(f"未能读取旧审核：{exc}")

    def add_inventory(self, inventory: Record) -> None:
        if any(previous["review_id"] == inventory["review_id"] and previous["delivery_dir"] == inventory["delivery_dir"]
               for previous in self.origins.values()):
            raise ValueError("这份旧审核和现有交付目录已加入。")
        origin = f"issue-{len(self.origins) + 1}"
        self.origins[origin] = {key: inventory[key] for key in ("paper_dir", "review_id", "delivery_dir")}
        for prior in inventory["items"]:
            uid = {"issue_id": origin, "page_id": prior["expected_page"]["page_id"], "prior_label": prior["label"]}
            if prior["kind"] == "panel":
                uid["panel_id"] = prior["panel_id"]
            item = {key: prior[key] for key in ("kind", "label", "expected_page", "panel_id", "policy", "history_role")
                    if key in prior}
            item.update(formats=prior["formats"], reuse_from=uid)
            caption = f"{origin} · {Path(inventory['paper_dir']).name} · {prior['label']} · {_pin_name(item)}"
            self.candidates.addItem(caption, item)
        self.status.setText(f"{origin} 已添加。只会验证和沿用明确选择的交付项。")

    def _append(self) -> None:
        item = self.candidates.currentData()
        label = self.label.text().strip()
        if item is None or not label:
            self.status.setText("请选择准确的交付项及它在新稿件中的名称。")
            return
        if _LABEL.fullmatch(label) is None:
            self.status.setText("交付项名须由英文、数字、短横线或下划线组成，以英文或数字开头，最多 64 字符。")
            return
        role = QtCore.Qt.ItemDataRole.UserRole
        if any(self.items.item(i).data(role)["label"].casefold() == label.casefold()
               for i in range(self.items.count())):
            self.status.setText("本次交付项名称必须不同；可以给同名的旧交付项起新名。")
            return
        row = QtWidgets.QListWidgetItem(f"{label} · {self.candidates.currentText()}")
        policy = ("exact" if self.exact.isChecked() else "current") if "reuse_from" in item else item["policy"]
        formats = ([fmt for fmt in item["formats"] if fmt == "pdf" or self.reused_formats[fmt].isChecked()]
                   if "reuse_from" in item else item["formats"])
        row.setData(role, {**item, "label": label, "policy": policy, "formats": formats})
        self.items.addItem(row)
        self.items.setCurrentItem(row)

    def _remove(self) -> None:
        if (index := self.items.currentRow()) >= 0:
            self.items.takeItem(index)

    def request(self, output: Path) -> Record:
        role = QtCore.Qt.ItemDataRole.UserRole
        items = [self.items.item(i).data(role) for i in range(self.items.count())]
        chosen = {item["reuse_from"]["issue_id"] for item in items if "reuse_from" in item}
        title = self.title.text().strip()
        if not title or not chosen:
            raise ValueError("填写标题，并明确选择至少一项已交付内容。")
        return {"title": title, "items": items, "out": str(output),
                "reuse_issues": {key: value for key, value in self.origins.items() if key in chosen}}

    def _start(self) -> None:
        try:
            self.request(self.here)
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        choose = QtWidgets.QFileDialog.getSaveFileName
        out, _ = choose(self, "为新交付选择尚不存在的文件夹名", str(self.here / "New manuscript"))
        if not out:
            return
        receipt, _ = choose(self, "为新审核凭证选择单独的文件夹名", str(self.here / "New manuscript review"))
        if receipt:
            self.draft = self.request(Path(out)), Path(receipt)
            self.accept()


def review_from_prior(parent: QtWidgets.QWidget, archive: Path, project_id: str, fresh: list[Record]) -> str:
    from sciplot_core.task_paper_prior_issue import issued_inventory

    dialog = PriorIssueDraft(parent, archive.parent, project_id, fresh, issued_inventory)
    try:
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted or dialog.draft is None:
            return "已取消，未交付。"
        draft, root = dialog.draft
    finally:
        dialog.deleteLater()
    return review_portfolio_request(parent, archive, project_id, draft, root, archive.parent)
