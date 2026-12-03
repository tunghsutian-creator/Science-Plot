"""Review an exact current/historical portfolio in the native paper workbench."""

import json
from pathlib import Path
from typing import Any

from PyQt6 import QtCore, QtWidgets

from sciplot_core.plot_editor_page_review import _pdf_picture


class PortfolioReview(QtWidgets.QDialog):
    """Display ordered immutable paper proofs without opening any layout editor."""

    handoff = 0x54

    def __init__(self, parent: QtWidgets.QWidget, ticket: dict[str, Any], selection: list[dict[str, Any]],
                 *, reuse_issue: dict[str, Any] | None = None,
                 reuse_issues: dict[str, dict[str, Any]] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("核对印刷交付集")
        self.resize(850, 680)
        receipts = ticket["items"]
        _require_exact_portfolio(receipts, selection, reuse_issue, reuse_issues)
        self.ticket = ticket
        self.reuse_issues = reuse_issues or {}
        self.pictures: dict[int, Any] = {}
        self.result_receipt: dict[str, Any] | None = None
        self.uncertain = False
        layout = QtWidgets.QVBoxLayout(self)
        self.items = QtWidgets.QComboBox()
        self.items.setAccessibleName("核对稿件交付项")
        for i, item in enumerate(receipts):
            identity, revision = _item_identity(item)
            origin = item.get("artifact_origin", {})
            adopted = {"prior_issue": " · 沿用已发布文件",
                       "retained_unissued_page": " · 保留上次合格预览（未发布）"}.get(origin.get("kind"), "")
            self.items.addItem(f"{i + 1}. {item['label']} · {identity} r{revision} · {_item_policy(item)}{adopted}")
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
        item = self.ticket["items"][index]
        exported = item["exports"]
        identity, revision = _item_identity(item)
        selection_facts = _panel_scope_text(item) if item["kind"] == "panel" else ""
        self.fact.setText(f"{item['label']} · {identity} · r{revision} · {_item_policy(item)}\n"
                          f"{_origin_text(item, self.reuse_issues)}{selection_facts}\n输出：{'、'.join(item['formats'])}")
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


class PortfolioQualityRepair(QtWidgets.QDialog):
    """Exact blocked review evidence. This window cannot issue a paper."""

    def __init__(self, parent: QtWidgets.QWidget, ticket: dict[str, Any]) -> None:
        super().__init__(parent)
        self.setWindowTitle("稿件尚未交付：先修复标出的版面")
        self.resize(730, 440)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel(
            f"有 {len(ticket['quality_issues'])} 处未通过，保留 {len(ticket['retained_items'])} 个已核对交付项。没有审批凭证。"))
        self.issues = QtWidgets.QComboBox()
        self.issues.setAccessibleName("选择要查看的版面质量问题")
        for issue in ticket["quality_issues"]:
            panel = f" / {issue['panel_id']}" if issue.get("panel_id") else ""
            self.issues.addItem(f"{issue['label']} · {issue['name']}{panel}", issue)
        layout.addWidget(self.issues)
        self.details = QtWidgets.QPlainTextEdit(readOnly=True)
        self.details.setAccessibleName("准确物理事实及可手动进行的修复")
        layout.addWidget(self.details, 1)
        self.resume = {"quality_resume": {field: ticket[field] for field in ("paper_dir", "quality_id")}}
        self.copy_resume = QtWidgets.QPushButton("复制修复后重审的凭证")
        self.copy_resume.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(
            json.dumps(self.resume, ensure_ascii=False)))
        self.copy_resume.setToolTip("将凭证加入原交付清单，使用新审核目录和修复后选中的准确版本。")
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        buttons.addButton(self.copy_resume, QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.issues.currentIndexChanged.connect(self._show)
        self._show()

    def _show(self) -> None:
        self.details.setPlainText(_quality_details(self.issues.currentData()))


def _quality_details(issue: dict[str, Any]) -> str:
    code = issue["reason_code"]
    lines = [f"交付项 {issue['label']} · {issue['name']}" +
             (f" / 面板 {issue['panel_id']}" if issue.get("panel_id") else ""),
             issue.get("message", code)]
    if code == "paper_raster_ppi_below_minimum":
        horizontal, vertical = issue["effective_ppi"]
        lines.extend((f"有效分辨率：横向 {horizontal:.2f} PPI、纵向 {vertical:.2f} PPI；"
                      f"本次要求 {issue['minimum_raster_ppi']:g} PPI。",
                      f"实际放置 [x, y, 宽, 高]：{issue['placement_mm']} mm；"
                      f"原版面裁切（原图像素）：{issue['crop']}。",
                      "只处理该面板：可选更高像素的原图，或核对后修改放置尺寸、裁切。"
                      "文件的 DPI 标签和导出 TIFF 的 DPI 都不能提高实际图像分辨率。"))
    elif native := issue.get("native_issues"):
        for finding in native:
            identity = finding.get("semantic_id") or finding.get("guide_id") or finding.get("code", code)
            actual, allowed = finding.get("bounds_mm"), finding.get("allowed_bounds_mm")
            if actual is not None and allowed is not None:
                lines.append(f"{identity} · {finding.get('role', '')} · "
                             f"实测边界 {actual} mm；允许边界 {allowed} mm。")
            else:
                lines.append(f"{identity} · 画框空间不足（{finding.get('constraint', code)}）。未绘制字形。")
        if frame := issue.get("native_frame_mm"):
            lines.append(f"所选面板的实际画框：{frame} mm。")
        lines.append("只修改列出的原图/面板。图例边界不合格时，可调整图例位置、列数或画框布局；不要删去系列。")
    lines.append("修改必须另行核对并保存。本窗口不改图、不改版面，也不发布。")
    return "\n".join(lines)


def _item_identity(item: dict[str, Any]) -> tuple[str, int]:
    if item["kind"] in {"page", "panel"}:
        token = item["expected_page"]
        identity = token["page_id"]
        if item["kind"] == "panel":
            identity += f" / 面板 {item['panel_id']}"
        return identity, token["revision"]
    token = item["expected_revision"]
    return token["plot_id"], token["revision"]


def _panel_scope_text(item: dict[str, Any]) -> str:
    """Describe only the physical frame and crop witnessed by the publisher."""
    occurrence = item["panel_occurrence"]
    x, y, width, height = occurrence["page_cell_mm"]
    dimensions = f"原版面位置 ({x:g}, {y:g}) mm；导出画框 {width:g} × {height:g} mm"
    _, _, content_width, content_height = occurrence["page_content_mm"]
    content = f"内容尺寸 {content_width:g} × {content_height:g} mm"
    crop = occurrence["crop"]
    if crop is not None:
        content += f"；沿用原裁切 {crop}"
    return (f"\n{dimensions}；{content}。本项不包含相邻面板。"
            "\n裁切只限定显示范围，不清除所选面板内的数据或媒体内容。")


def _item_policy(item: dict[str, Any]) -> str:
    if item.get("history_role") == "superseded":
        return "已被替代的历史证据"
    return "当前" if item["policy"] == "current" else "指定版本"


def _origin_text(item: dict[str, Any], reuse_issues: dict[str, dict[str, Any]] | None = None) -> str:
    origin = item.get("artifact_origin", {})
    if origin.get("kind") == "prior_issue":
        source = (" / 面板 " + origin["panel_id"]) if origin.get("panel_id") else ""
        facts = (f"沿用已发布文件（未重绘） · 旧版面 {origin['page_id']}{source} · 旧交付项 {origin['prior_label']}"
                 f"\n原审核编号：{origin['review_id']}")
        if key := origin.get("issue_id"):
            facts += f"\n来源 {key} · 已选旧交付目录：{(reuse_issues or {})[key]['delivery_dir']}"
        return facts
    if origin.get("kind") == "retained_unissued_page":
        return "保留上次审核中仍符合要求的原生文件，未重新绘制，也未发布。请核对后再交付。"
    if origin.get("kind") == "native":
        return "本次原生绘制"
    return "原生审核证明"


def _require_exact_portfolio(receipts: list[dict[str, Any]], selection: list[dict[str, Any]],
                             reuse_issue: dict[str, Any] | None,
                             reuse_issues: dict[str, dict[str, Any]] | None = None) -> None:
    if len(receipts) != len(selection):
        raise ValueError("实际审核的交付项数量与所选不一致，未交付。")
    for actual, chosen in zip(receipts, selection, strict=True):
        fields = ("label", "kind", "policy", "formats", "history_role", "expected_page", "expected_revision", "panel_id")
        if any(actual.get(field) != chosen.get(field) for field in fields):
            raise ValueError("实际审核的图序、标识或版本策略与所选不一致，未交付。")
        if actual["kind"] == "panel":
            occurrence = actual["panel_occurrence"]
            if any(occurrence[field] != chosen[key] for field, key in (
                    ("panel_id", "panel_id"), ("page_token", "expected_page"))):
                raise ValueError("实际原生证明的版面或面板与所选不一致，未交付。")
        origin = actual.get("artifact_origin", {})
        if reuse := chosen.get("reuse_from"):
            issue = (reuse_issues or {}).get(reuse["issue_id"]) if "issue_id" in reuse else reuse_issue
            if issue is None or origin != {"kind": "prior_issue", "review_id": issue["review_id"], **reuse}:
                raise ValueError("实际沿用的旧交付凭证与所选不一致，未交付。")
        elif origin.get("kind") == "prior_issue":
            raise ValueError("未明确选择沿用旧交付文件，未交付。")


def review_portfolio(parent: QtWidgets.QWidget, archive: Path, project_id: str, draft_path: Path) -> str:
    draft = json.loads(draft_path.read_text(encoding="utf-8"))
    required = {"title", "items", "out", "paper_dir"}
    optional = {"recovery_key", "reuse_issue", "reuse_issues", "quality_review", "minimum_raster_ppi", "quality_resume"}
    if not isinstance(draft, dict) or not required <= draft.keys() or draft.keys() - required - optional:
        raise ValueError("清单填写 title、items、out、paper_dir，并可注明质量审核、修复后重审或旧交付来源；项目由当前窗口确定。")
    root = draft_path.parent / Path(draft.pop("paper_dir")).expanduser()
    return review_portfolio_request(parent, archive, project_id, draft, root, draft_path.parent)


def review_portfolio_request(parent: QtWidgets.QWidget, archive: Path, project_id: str, draft: dict[str, Any],
                             root: Path, base_dir: Path) -> str:
    """One actual native review, shared by an imported request and the Qt selection."""
    from sciplot_core.task_papers import cancel_paper, start_paper

    request = {"version": 1, "mode": "review", **draft, "project_file": str(archive), "expected_project_id": project_id}
    ticket = start_paper(request, paper_dir=root, base_dir=base_dir)
    if ticket.get("status") == "quality_blocked":
        repair = PortfolioQualityRepair(parent, ticket)
        try:
            repair.exec()
            return ("未交付。修复标出的版面或面板，再选准确修订重审；无需重新选择未变且仍合格的项目。\n"
                    + json.dumps(repair.resume, ensure_ascii=False))
        finally:
            repair.deleteLater()
    if ticket.get("status") != "needs_review":
        raise ValueError((ticket.get("blocker") or {}).get("message", "未取得完整交付预审。"))
    dialog = None
    command = {"paper": ticket["paper_dir"], "review_id": ticket["review_id"], "project_file": str(archive)}
    try:
        dialog = PortfolioReview(parent, ticket, request["items"], reuse_issue=request.get("reuse_issue"),
                                 reuse_issues=request.get("reuse_issues"))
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
