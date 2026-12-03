"""Review an exact current/historical portfolio in the native paper workbench."""

import json
from pathlib import Path
from typing import Any

from PyQt6 import QtCore, QtWidgets

from sciplot_core.plot_editor_page_review import _pdf_picture


class PortfolioReview(QtWidgets.QDialog):
    """Display ordered immutable paper proofs without opening any layout editor."""

    handoff = 0x54

    def __init__(self, parent: QtWidgets.QWidget, ticket: dict[str, Any], selection: list[dict[str, Any]]) -> None:
        super().__init__(parent)
        self.setWindowTitle("核对印刷交付集")
        self.resize(850, 680)
        receipts = ticket["items"]
        if [(item["label"], item["policy"], item.get("history_role")) for item in receipts] != [
            (item["label"], item["policy"], item.get("history_role")) for item in selection
        ]:
            raise ValueError("实际审核的图序或版本策略与所选不一致，未交付。")
        self.ticket, self.selection = ticket, selection
        self.pictures: dict[int, Any] = {}
        self.result_receipt: dict[str, Any] | None = None
        self.uncertain = False
        layout = QtWidgets.QVBoxLayout(self)
        self.items = QtWidgets.QComboBox()
        self.items.setAccessibleName("核对稿件交付项")
        for i, item in enumerate(selection):
            state = "当前" if item["policy"] == "current" else "指定版本"
            if item.get("history_role") == "superseded":
                state = "已被替代的历史证据"
            self.items.addItem(f"{i + 1}. {item['label']} · {state}")
        layout.addWidget(self.items)
        self.fact = QtWidgets.QLabel()
        self.fact.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.fact.setWordWrap(True)
        self.fact.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.fact)
        viewport = QtWidgets.QScrollArea()
        self.image = QtWidgets.QLabel()
        self.image.setAccessibleName("交付 PDF 实际显示")
        viewport.setWidget(self.image)
        viewport.setAlignment(QtCore.Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(viewport, 1)
        self.feedback = QtWidgets.QLabel()
        self.feedback.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.release = self.buttons.addButton("交付已核对的全部文件", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.delegate = self.buttons.addButton("保留审核供 AI 接手…", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.release.clicked.connect(self._publish)
        self.delegate.clicked.connect(lambda: self.done(self.handoff))
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.items.currentIndexChanged.connect(self._show_item)
        self._show_item(0)

    def _show_item(self, index: int) -> None:
        item = self.selection[index]
        exported = self.ticket["items"][index]["exports"]
        revision = item["expected_page"] if item["kind"] == "page" else item["expected_revision"]
        identity = revision["page_id"] if item["kind"] == "page" else item["plot_id"]
        self.fact.setText(f"{item['label']} · {identity} · r{revision['revision']}\n"
                          f"输出：{'、'.join(item['formats'])}")
        self.image.clear()
        try:
            pdf = next(file for file in exported if file["format"] == "pdf")
            self.fact.setText(f"{self.fact.text()}\nPDF SHA-256：{pdf['sha256']}")
            if index not in self.pictures:
                self.pictures[index] = _pdf_picture(pdf["path"], pdf["sha256"])
            self.image.setPixmap(self.pictures[index])
            self.image.adjustSize()
        except (StopIteration, OSError, ValueError, RuntimeError) as exc:
            self.feedback.setText(f"未取得原生审核 PDF：{exc}")
            self.release.setEnabled(False)
            return
        remain = self.items.count() - len(self.pictures)
        self.release.setEnabled(remain == 0 and not self.uncertain)
        self.feedback.setText(f"还需核对 {remain} 项；交付不会改动项目或旧版面。" if remain else
                              "所有原生 PDF 已核对；一次交付整组，不改动项目文件。")

    def _publish(self) -> None:
        from sciplot_core.task_papers import approve_paper

        try:
            result = approve_paper(Path(self.ticket["paper_dir"]), self.ticket["review_id"])
        except (OSError, ValueError, RuntimeError) as exc:
            self.uncertain = True
            self.release.setEnabled(False)
            self.feedback.setText(f"交付未确认：{exc}。请保留审核凭证并查询状态，不要重复发布。")
            return
        if not result.get("delivery_current"):
            blocker = result.get("blocker", {})
            self.feedback.setText(blocker.get("message", "交付尚未确认；请保留原审核并查询状态。"))
            return
        self.result_receipt = result
        self.accept()


def review_portfolio(parent: QtWidgets.QWidget, archive: Path, project_id: str, draft_path: Path) -> str:
    from sciplot_core.task_papers import cancel_paper, start_paper

    draft = json.loads(draft_path.read_text(encoding="utf-8"))
    required = {"title", "items", "out", "paper_dir"}
    if not isinstance(draft, dict) or not required <= draft.keys() or draft.keys() - required - {"recovery_key"}:
        raise ValueError("清单填写 title、items、out 和 paper_dir，可注明 recovery_key；项目由当前窗口确定。")
    root = draft_path.parent / Path(draft.pop("paper_dir")).expanduser()
    request = {"version": 1, "mode": "review", **draft, "project_file": str(archive), "expected_project_id": project_id}
    ticket = start_paper(request, paper_dir=root, base_dir=draft_path.parent)
    if ticket.get("status") != "needs_review":
        raise ValueError((ticket.get("blocker") or {}).get("message", "未取得完整交付预审。"))
    dialog = None
    command = {"paper": ticket["paper_dir"], "review_id": ticket["review_id"], "project_file": str(archive)}
    try:
        dialog = PortfolioReview(parent, ticket, request["items"])
        if dialog.exec() == dialog.handoff or dialog.uncertain:
            return "保留原审核。用 Daily paper_inspect 查询或用 paper_approve 完成核对后的交付：\n" + json.dumps(
                command, ensure_ascii=False)
        if dialog.result_receipt:
            return f"交付完成：{ticket['out']}"
        return "已取消，未交付。"
    finally:
        try:
            if dialog is None or (dialog.result() != dialog.handoff and not dialog.uncertain and not dialog.result_receipt):
                cancel_paper(Path(ticket["paper_dir"]), ticket["review_id"])
        finally:
            if dialog is not None:
                dialog.deleteLater()
