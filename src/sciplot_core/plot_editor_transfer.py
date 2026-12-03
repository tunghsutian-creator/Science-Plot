"""Review a selected donor intake in the current editable project."""

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from PyQt6 import QtGui, QtWidgets

from sciplot_core.plot_editor_dialogs import NativePairReview
from sciplot_core.plot_editor_page_review import _pdf_picture
from sciplot_core.plot_editor_source_review import verified_source_preview


def _picture(entry: dict[str, Any]) -> QtGui.QPixmap:
    if entry.get("mime_type") == "application/pdf" or Path(entry["path"]).suffix.casefold() == ".pdf":
        return _pdf_picture(entry["path"], entry["sha256"])
    return verified_source_preview(entry)


def review_transfer(parent: QtWidgets.QWidget, recipient: Path, project_id: str, generation: str, draft_path: Path) -> str:
    from sciplot_core.project_lifecycle import project_file_transfer

    draft = json.loads(draft_path.read_text(encoding="utf-8"))
    required = {"review_dir", "include_whole_originals", "donors"}
    if not isinstance(draft, dict) or not required <= draft.keys() or draft.keys() - required - {"transfer_key"}:
        raise ValueError("清单需要 review_dir、include_whole_originals 和 donors；接收项目由当前窗口确定。")
    root = draft_path.parent / Path(draft.pop("review_dir")).expanduser()
    request = {"version": 1, "recipient": str(recipient), "expected_project_id": project_id,
               "expected_generation": generation, "transfer_key": uuid4().hex, **draft}
    ticket = project_file_transfer.review(request, root)
    if ticket.get("status") != "needs_review":
        raise ValueError((ticket.get("blocker") or {}).get("message", "未取得完整导入预审。"))
    command = {"review_dir": str(root), "review_id": ticket["review_id"], "recipient": str(recipient)}
    dialog = None
    handoff = 0x55
    keep = False
    try:
        rows = [{"plot_id": str(i), **preview} for i, preview in enumerate(ticket["previews"])]
        if not rows:
            raise ValueError("未取得原生导入预览，项目未改动。")
        previews = {row["plot_id"]: (None, _picture(row)) for row in rows}
        labels = {row["plot_id"]: row["label"] for row in rows}
        def detail(row: dict[str, Any]) -> str:
            return (f"{row['label']} · 原生预览 SHA-256：{row['sha256']}\n"
                    "将完整封存所列原件和艺术素材，包括裁剪边界之外的内容。原供体保持原样。\n"
                    + json.dumps(ticket["disclosures"], ensure_ascii=False, indent=2))
        dialog = NativePairReview(parent, "核对导入当前项目的原图和版面", rows, labels, previews, detail,
                                  after_caption="接收后的实物预览", detail_name="原件、素材和目标披露",
                                  ready="全部核对。确认后一次保存到当前项目，原供体不变。")
        delegate = dialog.buttons.addButton("保留预审供 AI 接手…", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        delegate.clicked.connect(lambda: dialog.done(handoff))
        decision = dialog.exec()
        if decision == handoff:
            keep = True
            return "保留原审核。用 Daily 查询或确认此导入：\n" + json.dumps(command, ensure_ascii=False)
        if decision != QtWidgets.QDialog.DialogCode.Accepted:
            return "已取消，项目未改动。"
        # A lost response must not silently cancel or start a second archive write.
        keep = True
        try:
            receipt = project_file_transfer.approve(root, ticket["review_id"], recipient=recipient)
        except (OSError, ValueError, RuntimeError) as exc:
            return f"尚未确认导入：{exc}\n" + json.dumps(command, ensure_ascii=False)
        return "导入结果：\n" + json.dumps(receipt, ensure_ascii=False)
    finally:
        try:
            if not keep:
                project_file_transfer.cancel(root, ticket["review_id"])
        finally:
            if dialog is not None:
                dialog.deleteLater()
