"""Review a selected donor intake in the current editable project."""

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from PyQt6 import QtWidgets

from sciplot_core.plot_editor_dialogs import NativePairReview
from sciplot_core.plot_editor_page_review import _pdf_picture


def _disclosure_text(disclosures: list[dict[str, Any]]) -> str:
    lines = ["完整封存下列原件和艺术素材，包括裁剪边界之外的内容；科学交付仍只包含与选图相关的行。"]
    for donor in disclosures:
        originals, assets = donor["complete_originals"], donor["complete_assets"]
        lines.append(f"{donor['project_file']}：{len(originals)} 份完整原件、{len(assets)} 件完整素材。")
        for item in donor["items"]:
            exact = "当前" if item["policy"] == "current" else "指定旧/留存版本"
            if item["kind"] == "page":
                before = item["expected_page"]
                lines.append(f"  版面 {before['page_id']} r{before['revision']}（{exact}） → {item['destination_name']}")
            else:
                before = item["expected_revision"]
                lines.append(f"  图 {item['plot_id']} r{before['revision']}（{exact}） → {item['label']}")
        lines.extend(json.dumps(entry, ensure_ascii=False) for entry in [*originals, *assets])
    return "\n".join(lines)


def _reconciliation_text(effects: dict[str, Any]) -> str:
    labels = {"advance": "采用供体新数据，保留本地样式", "keep": "保留本地分支",
              "import": "导入为独立原图", "no_change": "供体未更新，不写入也不重绘"}

    def token(entry: dict[str, Any]) -> str:
        return f"{entry['plot_id']} r{entry['revision']}"

    lines = []
    for effect in effects["decisions"]:
        lines.append(f"{labels[effect['action']]}：供体 {token(effect['donor_revision'])}")
        if "recipient_revision" not in effect:
            continue
        lines.append(f"  初次转移：供体 {token(effect['base_donor_revision'])} → 本地 {token(effect['base_recipient_revision'])}")
        lines.append(f"  当前本地：{token(effect['recipient_revision'])}；转移记录 {effect['base_transfer_key']}")
        if effect["local_science_changed"]:
            lines.append("  本地科学数据已独立修改，按选择保留。")
        if effect["local_presentation_changed"] and effect["donor_presentation_changed"]:
            lines.append("  两边均改过样式，已选择保留本地样式。")
    for item in effects["impact"]:
        was = "当前" if item["status"] == "current" else "历史"
        will = "当前" if item["resulting_status"] == "current" else "历史"
        action = "明确更新" if item["action"] == "rebind" else "保持所存绑定"
        lines.append(f"版面 {item['page_id']} / {item['panel_id']}：{action}（{was} → {will}）。")
    if effects["impact"]:
        lines.append("未选面板保持原绑定，不自动替换。")
    return "\n".join(lines)


def review_transfer(parent: QtWidgets.QWidget, recipient: Path, project_id: str, generation: str, draft_path: Path) -> str:
    from sciplot_core.project_lifecycle import project_file_transfer

    draft = json.loads(draft_path.read_text(encoding="utf-8"))
    required = {"review_dir", "include_whole_originals", "donors"}
    if not isinstance(draft, dict):
        raise ValueError("请选择一个供体导入或更正清单。")
    version = draft.get("version", 1)
    if version == 2:
        required |= {"decisions", "page_rebinds"}
    if not required <= draft.keys() or draft.keys() - required - {"transfer_key", "version"}:
        raise ValueError("清单需要 review_dir、include_whole_originals 和 donors；版本 2 还需指定 decisions 和 page_rebinds。接收项目由当前窗口确定。")
    root = draft_path.parent / Path(draft.pop("review_dir")).expanduser()
    request = {"version": version, "recipient": str(recipient), "expected_project_id": project_id,
               "expected_generation": generation, "transfer_key": uuid4().hex, **draft}
    ticket = project_file_transfer.review(request, root)
    if ticket.get("status") == "complete":
        return "已确认此前导入：\n" + json.dumps(ticket["result"], ensure_ascii=False)
    if ticket.get("status") in {"no_changes"}:
        return "所选供体版本没有需要更新的项目；没有保存。"
    if ticket.get("status") != "needs_review":
        raise ValueError((ticket.get("blocker") or {}).get("message", "未取得完整导入预审。"))
    root = Path(ticket["review_dir"])
    command = {"review_dir": str(root), "review_id": ticket["review_id"], "recipient": str(recipient)}
    dialog = None
    handoff = 0x55
    keep = False
    try:
        rows = [{"plot_id": str(i), **preview} for i, preview in enumerate(ticket["previews"])]
        if not rows:
            raise ValueError("未取得原生导入预览，项目未改动。")
        previews = {row["plot_id"]: (
            _pdf_picture(row["before_path"], row["before_sha256"]) if "before_path" in row else None,
            _pdf_picture(row["path"], row["sha256"])) for row in rows}
        labels = {row["plot_id"]: row["label"] for row in rows}
        unchanged = ticket["result"]
        disclosed = _disclosure_text(ticket["disclosures"])
        if version == 2:
            disclosed += "\n" + _reconciliation_text(unchanged["reconciliation"])
            admitted = {(row["receiver_source_id"], row["sha256"], row["admission"]) for row in unchanged["originals"]}
            if admitted:
                new_count = sum(kind == "new" for _, _, kind in admitted)
                reused_count = sum(kind == "reused" for _, _, kind in admitted)
                disclosed += f"\n{new_count} 份原件新封存；{reused_count} 份复用已封存原件。"
        else:
            disclosed += (f"\n接收项目的 {len(unchanged['unchanged_pages'])} 个已存版面和 "
                          f"{len(unchanged['unchanged_figures'])} 张原图保持不变。")

        def detail(row: dict[str, Any]) -> str:
            return (f"{row['label']} · 原生预览 SHA-256：{row['sha256']}\n"
                    f"{disclosed}\n原供体保持原样。")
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
        if receipt.get("status") != "complete":
            return "导入尚未确认，请核对原审核：\n" + json.dumps(command, ensure_ascii=False)
        result = receipt["result"]
        if version == 2:
            return "已一次保存所选更正、独立新图和明确选定的版面更新。\n" + json.dumps(command, ensure_ascii=False)
        return (f"已导入 {len(result['figures'])} 张可编辑图和 {len(result['pages'])} 个版面。\n"
                + json.dumps(command, ensure_ascii=False))
    finally:
        try:
            if not keep:
                project_file_transfer.cancel(root, ticket["review_id"])
        finally:
            if dialog is not None:
                dialog.deleteLater()
