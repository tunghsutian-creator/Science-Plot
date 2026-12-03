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
        for saved in donor.get("saved_native_coordinates", []):
            native, table = saved["original_vsz"], saved["derived_coordinates"]
            units = table["units"]
            lines.append(f"  完整原始 VSZ {native['file_name']} · SHA-256 {native['sha256']}。")
            lines.append(f"  从保存图形恢复的 XY 表：{table['rows']} 行，{units['x']} / {units['y']}，"
                         f"SHA-256 {table['sha256']}；不是原始仪器数据。")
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


def _recovery_text(request: dict[str, Any], result: dict[str, Any]) -> str:
    lines = ["旧版本仅用于核对。确认将新增修订，不回退历史记录，也不发布或覆盖任何已交付文件。"]
    if issue := request.get("trusted_issue"):
        lines.append(f"依据先前审核：{issue['review_id']}")
    if issue := request.get("superseded_issue"):
        lines.append(f"被替代的先前审核：{issue['review_id']}。已交付文件保持原样。")
    for figure in result["figures"]:
        before, old, after = (figure[key] for key in ("before_revision", "restored_revision", "revision_token"))
        chosen = next(row["appearance"] for row in request["figures"] if row["current"]["plot_id"] == before["plot_id"])
        appearance = "保留兼容的当前样式" if chosen == "keep_current" else "恢复所选历史样式"
        lines.append(f"图 {before['plot_id']}：当前 r{before['revision']} → 新修订 r{after['revision']}；"
                     f"科研数据取自历史 r{old['revision']}；{appearance}。")
    for page in result["pages"]:
        before, after = page["origin_page"], page["page_token"]
        old = page.get("restored_page")
        how = f"几何取自历史 r{old['revision']}" if old else "当前布局几何保留"
        lines.append(f"版面 {before['page_id']}：当前 r{before['revision']} → 新修订 r{after['revision']}；{how}。")
    for selection in request["pages"]:
        if selection["rebinds"]:
            names = "、".join(rebind["panel_id"] for rebind in selection["rebinds"])
            lines.append(f"版面 {selection['current']['page_id']}：仅按选择重新绑定 {names}。")
    effects = result["recovery"]
    for figure in effects["figures"]:
        if figure["changes"]:
            lines.append(f"{figure['label']}：{'科研内容将改变' if figure['science_differs'] else '科研内容不变'}。")
            if figure["axes_differ"] or figure["data_anchors_differ"]:
                lines.append("  所选历史版与当前版的轴或测量标注不同，按本次指定的样式策略核对。")
            for title, key in (("当前原件", "current_sources"), ("恢复原件", "restored_sources")):
                lines.extend(f"  {title} {source['file_name']} · SHA-256 {source['sha256']} · " +
                             json.dumps(source["table_selection"], ensure_ascii=False)
                             for source in figure[key])
    for page in effects["pages"]:
        now, selected = page["current_layout"], page["selected_layout"]
        if now == selected:
            continue
        a, b = now["layout"], selected["layout"]
        lines.append(f"{page['page_id']} 尺寸：{a['width_mm']} × {a['height_mm']} → "
                     f"{b['width_mm']} × {b['height_mm']} mm。")
        previous = {panel["panel_id"]: panel for panel in now["panels"]}
        for panel in selected["panels"]:
            before = previous.get(panel["panel_id"])
            if before is None or (before["row"], before["column"], before["crop"]) != (
                panel["row"], panel["column"], panel["crop"]
            ):
                lines.append(f"  {panel['panel_id']}：恢复行列 {panel['row']}/{panel['column']}，裁剪 {panel['crop']}。")
    choices = {"rebind": "采用恢复后的图", "restore_layout": "按旧布局所存绑定",
               "retain_historical_pin": "继续保留历史绑定"}
    for effect in effects["impact"]:
        lines.append(f"{effect['page_id']} / {effect['panel_id']}：{choices[effect['action']]}。")
    lines.append("未选图和版面保持原样；未选面板不自动采用恢复后的数据。")
    return "\n".join(lines)


def review_transfer(parent: QtWidgets.QWidget, recipient: Path, project_id: str, generation: str, draft_path: Path) -> str:
    draft = json.loads(draft_path.read_text(encoding="utf-8"))
    if not isinstance(draft, dict):
        raise ValueError("请选择一个审核清单。")
    version = draft.get("version", 1)
    if type(version) is not int:
        raise ValueError("审核清单版本须为整数。")
    necessary = {1: {"include_whole_originals", "donors"},
                 2: {"include_whole_originals", "donors", "decisions", "page_rebinds"},
                 3: {"figures", "pages"},
                 4: {"include_whole_originals", "donors", "returns", "page_rebinds", "resolutions"},
                 5: {"figures", "page_rebinds"},
                 6: {"figures", "page_rebinds", "window"}}
    required = necessary.get(version, set()) | {"review_dir"}
    optional = {"transfer_key", "version"} | ({"trusted_issue", "superseded_issue"} if version == 3 else set())
    if version not in necessary or not required <= draft.keys() or draft.keys() - required - optional:
        raise ValueError("审核清单的版本或字段不匹配。项目身份、位置及当前代次由此窗口提供。")
    root = draft_path.parent / Path(draft.pop("review_dir")).expanduser()
    request = {"version": version, "recipient": str(recipient), "expected_project_id": project_id,
               "expected_generation": generation, "transfer_key": uuid4().hex, **draft}
    return review_transfer_request(parent, recipient, request, root)


def review_transfer_request(parent: QtWidgets.QWidget, recipient: Path, request: dict[str, Any], root: Path,
                            *, ticket: dict[str, Any] | None = None) -> str:
    """One native compare/approve/cancel window; any authoring UI is only a request source."""
    from sciplot_core.project_lifecycle import project_file_transfer

    version = request["version"]
    if ticket is None:
        ticket = project_file_transfer.review(request, root)
    if version == 4 and ticket.get("status") == "resolve_conflicts":
        from sciplot_core.plot_editor_return_review import choose_return_resolutions

        choices = choose_return_resolutions(parent, ticket["result"]["comparisons"], request["resolutions"])
        if choices is None:
            return "已取消，原项目未改动。"
        request = {**request, "resolutions": choices}
        ticket = project_file_transfer.review(request, root)
        if ticket.get("status") == "resolve_conflicts":
            raise ValueError("返还冲突已改变；请重新选择准确修订。")
    if ticket.get("status") == "complete":
        return "已确认此前导入：\n" + json.dumps(ticket["result"], ensure_ascii=False)
    if ticket.get("status") in {"no_changes"}:
        return "所选项目没有需要保存的变化。"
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
        disclosed = _recovery_text(request, unchanged) if version == 3 else _disclosure_text(ticket["disclosures"])
        if version == 5:
            from sciplot_core.plot_editor_presentation_notes import marker_preview_notes, marker_review_notes

            disclosed = marker_review_notes(unchanged["marker_review"])
        elif version == 6:
            from sciplot_core.plot_editor_presentation_notes import physical_window_review_notes

            disclosed = physical_window_review_notes(unchanged["physical_window"])
        elif version == 4:
            from sciplot_core.plot_editor_return_review import branch_return_text

            disclosed += "\n" + branch_return_text(unchanged["branch_return"], unchanged.get("reviewed_page_impact", ()))
        elif version == 2:
            disclosed += "\n" + _reconciliation_text(unchanged["reconciliation"])
            admitted = {(row["receiver_source_id"], row["sha256"], row["admission"]) for row in unchanged["originals"]}
            if admitted:
                new_count = sum(kind == "new" for _, _, kind in admitted)
                reused_count = sum(kind == "reused" for _, _, kind in admitted)
                disclosed += f"\n{new_count} 份原件新封存；{reused_count} 份复用已封存原件。"
        elif version == 1:
            disclosed += (f"\n接收项目的 {len(unchanged['unchanged_pages'])} 个已存版面和 "
                          f"{len(unchanged['unchanged_figures'])} 张原图保持不变。")

        def detail(row: dict[str, Any]) -> str:
            local = marker_preview_notes(row) if version == 5 else ""
            return (f"{row['label']} · 原生预览 SHA-256：{row['sha256']}\n"
                    f"{disclosed}" + ("\n" + local if local else ""))
        recovery = version == 3
        dialog = NativePairReview(parent, "核对要保存的历史恢复" if recovery else "核对当前项目的图和版面",
                                  rows, labels, previews, detail,
                                  after_caption="恢复后的原生预览" if recovery else "接收后的实物预览",
                                  detail_name="原件、素材和目标披露",
                                  ready=("全部核对。只保存此项目的新修订，不交付论文文件。" if recovery else
                                         "全部核对。确认后一次保存到当前项目，原供体不变。"))
        if version == 5:
            dialog.setWindowTitle("核对实测标记与所选面板")
            dialog.save.setText("一次保存布点和选中面板")
        elif version == 6:
            dialog.setWindowTitle("核对统一物理观察范围与所选面板")
            dialog.save.setText("一次保存范围和所选版面")
        elif version == 4:
            dialog.setWindowTitle("核对保存到原项目的返还提案")
            dialog.save.setText("一次保存所选返还")
        if recovery:
            dialog.save.setText("保存恢复修订（不发布）")
        delegate = dialog.buttons.addButton("保留预审供 AI 接手…", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        delegate.clicked.connect(lambda: dialog.done(handoff))
        decision = dialog.exec()
        if decision == handoff:
            keep = True
            return "保留原审核。用 Daily 查询或确认本次更改：\n" + json.dumps(command, ensure_ascii=False)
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
        if version == 3:
            return (f"已一次保存 {len(result['figures'])} 张图和 {len(result['pages'])} 个版面的恢复修订；未发布。\n"
                    + json.dumps(command, ensure_ascii=False))
        if version == 5:
            return "已一次保存布点和明确选中的版面绑定，未发布稿件。\n" + json.dumps(command, ensure_ascii=False)
        if version == 6:
            return "已一次保存观察范围及明确选中的版面绑定，未发布稿件。\n" + json.dumps(command, ensure_ascii=False)
        if version == 4:
            return "已一次保存选定的返还更改，未改动副本或已交付文件。\n" + json.dumps(command, ensure_ascii=False)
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
