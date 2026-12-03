"""Display a single existing reviewed-intake proof, without an independent wizard."""

from pathlib import Path
from subprocess import SubprocessError
from typing import Any

from PyQt6 import QtWidgets

from sciplot_core.plot_editor_dialogs import NativePairReview
from sciplot_core.plot_editor_page_review import _pdf_picture


def run_group_review(group: Path, ticket: dict[str, Any], parent: QtWidgets.QWidget | None = None) -> dict[str, Any]:
    """Inspect the saved group when not ready; act only on its exact native proof."""
    from sciplot_core.task_groups import inspect_group, resume_group

    if ticket.get("status") != "needs_review" or not ticket.get("review_id"):
        return ticket
    ticket = ticket["native_review"]
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    host = parent if parent is not None else QtWidgets.QWidget()
    rows = [{"plot_id": str(i), **item} for i, item in enumerate(ticket["previews"])]
    if not rows:
        raise ValueError("缺少整组原生证据，项目未保存。")
    figures = sum(row["kind"] == "figure" for row in rows)
    pages = sum(row["kind"] == "page" for row in rows)
    originals = ticket["disclosures"]["complete_originals"]
    destination = ticket["project_file"]
    ready = "全部核对。只保存一个可编辑的项目版本；不发布论文文件。"
    previews = {row["plot_id"]: (None, _pdf_picture(row["path"], row["sha256"])) for row in rows}
    labels = {row["plot_id"]: row["label"] for row in rows}

    original_lines = "\n".join(
        f"{source['path']} · {source['bytes']:,} B\nSHA-256：{source['sha256']}" for source in originals
    )

    def detail(row: dict[str, Any]) -> str:
        item = "图" if row["kind"] == "figure" else "版面"
        return (f"{item} {row['label']} · 审核 PDF SHA-256：{row['sha256']}\n"
                f"本次选择 {figures} 张图和 {pages} 个命名版面，目标：{destination}\n"
                f"项目将嵌入以下 {len(originals)} 个完整原件，并非仅保留图中选用的行。\n"
                f"确认仅保存到项目，论文交付另行审核。\n{original_lines}")

    dialog = NativePairReview(host, "核对首次绘图与稿件版面", rows, labels, previews, detail,
                              after_caption="待保存的原生 PDF", detail_name="科学原件与拟保存目标", ready=ready)
    dialog.save.setText("保存整个绘图项目（不发布）")
    handoff = 0x56
    delegate = dialog.buttons.addButton("保留审核供 AI 接手…", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
    delegate.clicked.connect(lambda: dialog.done(handoff))
    review_id = ticket["review_id"]
    try:
        selected = dialog.exec()
        if selected == handoff:
            return {"status": "needs_review", "saved": False, "project_file": destination,
                    "handoff": {"group": str(group), "review": {"action": "approve", "review_id": review_id}}}
        if selected != QtWidgets.QDialog.DialogCode.Accepted:
            return resume_group(group, review={"action": "cancel", "review_id": review_id})
        try:
            return resume_group(group, review={"action": "approve", "review_id": review_id})
        except (OSError, ValueError, RuntimeError, SubprocessError) as error:
            # Resolve this exact receipts once, never issue another approval.
            try:
                result = inspect_group(group)
                if result.get("status") == "complete" and result.get("review_id") == review_id:
                    return result
            except (OSError, ValueError, RuntimeError, SubprocessError):
                pass
            return {"status": "blocked", "message": str(error), "project_file": destination,
                    "review_id": review_id, "lookup": {"group": str(group)}}
    finally:
        dialog.deleteLater()
        # Keep the implicitly created application alive for the whole modal call.
        _ = app
