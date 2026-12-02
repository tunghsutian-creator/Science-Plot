"""Catalogue selection review for one approved archive presentation cohort."""

from collections.abc import Callable
from pathlib import Path
from subprocess import SubprocessError
from typing import Any
from uuid import uuid4

from PyQt6 import QtCore, QtGui, QtWidgets

from sciplot_core.plot_editor_dialogs import archive_review_image
from sciplot_core.plot_editor_presentation import EDIT_LABELS, edit_value_text
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_summary import (
    figure_choices, project_file_read_session, saved_project_file_entries,
)

_OPERATION_ERRORS = (ValueError, OSError, RuntimeError, SubprocessError)
_PREVIEW_ERRORS = (*_OPERATION_ERRORS, KeyError)
_ACCEPTED = QtWidgets.QDialog.DialogCode.Accepted
SavePending = Callable[[dict[str, Any]], None]


def catalogue_cohort_request(path: Path, record: dict[str, Any], donor: str, plots: list[str],
                             *, skip_unmatched: bool) -> dict[str, Any]:
    from sciplot_core.project_lifecycle.project_file_style_recipe import read_style_recipe

    with project_file_read_session(path) as session:
        if (session.project_id, session.opened_generation) != (record["project_id"], record["generation"]):
            raise ValueError("项目已更新。请重新打开图目录、选择来源和目标。")
        selected = {donor, *plots}
        entries = [entry for entry in saved_project_file_entries(session) if entry["plot_id"] in selected]
        choices = figure_choices(session, entries, include_revision_tokens=True)
        tokens = {choice["plot_id"]: choice["revision_token"] for choice in choices if "revision_token" in choice}
        if set(tokens) != selected:
            raise ValueError("来源或目标没有可核对的有效修订。")
        recipe = read_style_recipe(session, RevisionToken.from_payload(tokens[donor]))
        return {"mode": "plan", "expected_project_id": session.project_id,
                "expected_generation": session.opened_generation, "idempotency_key": uuid4().hex,
                "donor_revision": tokens[donor], "recipe_sha256": recipe["fingerprint"],
                "targets": [{"revision_token": tokens[plot_id], "unmatched": "skip" if skip_unmatched else "reject"}
                            for plot_id in plots]}


class CohortReview(QtWidgets.QDialog):
    """Native before/after panes for one frozen plan; not a writer."""

    def __init__(self, parent: QtWidgets.QWidget, plan: dict[str, Any], labels: dict[str, str],
                 preview: Callable[[str], dict[str, Any]]) -> None:
        super().__init__(parent)
        self.setWindowTitle("核对所选图的样式")
        self.resize(980, 640)
        self._plan, self._labels, self._preview = plan, labels, preview
        self._reviewed: dict[str, list[QtGui.QPixmap]] = {}
        self._changed = {row["plot_id"] for row in plan["targets"] if row["changes"]}
        layout = QtWidgets.QVBoxLayout(self)
        self.choices = QtWidgets.QComboBox()
        self.choices.setAccessibleName("选择要核对的图")
        layout.addWidget(self.choices)
        self.detail = QtWidgets.QPlainTextEdit()
        self.detail.setAccessibleName("样品匹配、样式变化与版面影响")
        self.detail.setReadOnly(True)
        self.detail.setMaximumHeight(170)
        layout.addWidget(self.detail)
        images = QtWidgets.QHBoxLayout()
        self.before = self._image_pane(images, "保存前")
        self.after = self._image_pane(images, "应用样式后")
        layout.addLayout(images, 1)
        self.feedback = QtWidgets.QLabel()
        self.feedback.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Save | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.save = self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save)
        self.save.setText("一次保存整组")
        self.save.setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        for row in plan["targets"]:
            plot_id = row["plot_id"]
            self.choices.addItem(labels[plot_id], row)
        self.choices.currentIndexChanged.connect(self.load_preview)

    @staticmethod
    def _image_pane(layout: QtWidgets.QHBoxLayout, caption: str) -> QtWidgets.QLabel:
        pane = QtWidgets.QVBoxLayout()
        pane.addWidget(QtWidgets.QLabel(caption))
        image = QtWidgets.QLabel()
        image.setAccessibleName(caption)
        image.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        pane.addWidget(image, 1)
        layout.addLayout(pane, 1)
        return image

    def _detail(self, row: dict[str, Any]) -> str:
        old, new = (row[key]["revision"] for key in ("old_revision", "new_revision"))
        matches = {item["target_layer_id"]: item["sample"] for item in row["matched"]}
        lines = [f"{self._labels[row['plot_id']]} · r{old} → r{new}",
                 "匹配：" + ("、".join(matches.values()) or "无")]
        if row["unmatched"]:
            lines.append("保留未匹配：" + "、".join(str(item["sample"]) for item in row["unmatched"]))
        for item in row["matched"]:
            if item.get("unavailable_properties"):
                absent = "、".join(EDIT_LABELS[field] for field in item["unavailable_properties"])
                lines.append(f"{item['sample']} 未改：目标没有对应标记（{absent}）。")
        for edit in row["changes"]:
            target, prop = edit["target_id"], edit["property"]
            before = f"{edit_value_text(edit['before'])} → " if "before" in edit else ""
            lines.append(f"{matches.get(target, target)} · {EDIT_LABELS[prop]}：{before}{edit_value_text(edit['value'])}")
        if not row["changes"]:
            lines.append("与来源样式已相同，图不保存新修订。")
        lines.extend(f"版面 {page['page_id']} / {page['panel_id']} 保持绑定原修订 r{page['revision']}，不会自动更新。"
                     for page in self._plan["page_bindings"] if page["plot_id"] == row["plot_id"])
        return "\n".join(lines)

    def load_preview(self) -> None:
        row = self.choices.currentData()
        plot_id = row["plot_id"]
        self.detail.setPlainText(self._detail(row))
        self.before.clear()
        self.after.clear()
        self.feedback.setText("")
        if plot_id in self._changed:
            if plot_id not in self._reviewed:
                try:
                    pair = self._preview(plot_id)
                    self._reviewed[plot_id] = [archive_review_image(pair[field]).scaled(
                        425, 330, QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                        QtCore.Qt.TransformationMode.SmoothTransformation) for field in ("before_preview", "preview")]
                except _PREVIEW_ERRORS as error:
                    self.save.setEnabled(False)
                    self.feedback.setText(f"未能读取本图的核对预览，未保存：{error}")
                    return
            for pane, image in zip((self.before, self.after), self._reviewed[plot_id], strict=True):
                pane.setPixmap(image)
        remaining = len(self._changed - self._reviewed.keys())
        self.save.setEnabled(remaining == 0)
        self.feedback.setText(f"还需核对 {remaining} 张变化的图。" if remaining else
                              "全部已核对。保存只改变所选图的这些样式，不改原始数据或版面绑定。")


def apply_catalogue_styles(parent: QtWidgets.QWidget, path: Path, record: dict[str, Any], donor: str,
                           plots: list[str], *, skip_unmatched: bool,
                           pending: SavePending) -> tuple[bool, str]:
    from sciplot_core.project_lifecycle.project_file_style_cohort import project_file_style_cohort

    request = catalogue_cohort_request(path, record, donor, plots, skip_unmatched=skip_unmatched)
    plan = project_file_style_cohort(path, request)
    if plan["status"] == "no_change":
        return False, "这组图的样式不需要更新。"
    approval = plan["apply_request"]
    labels = {row["plot_id"]: row["name"] or row["label"] for row in record["items"]}
    review = CohortReview(parent, plan, labels, lambda plot_id: project_file_style_cohort(
        path, {"mode": "preview", "approval": approval, "plot_id": plot_id}))
    review.load_preview()
    try:
        if review.exec() != _ACCEPTED:
            return False, "已取消，未更改任何图。"
    finally:
        review.deleteLater()

    try:
        receipt = project_file_style_cohort(path, approval)
    except EngineError as error:
        if error.reason_code != "project_file_style_cohort_unconfirmed":
            raise
    except _OPERATION_ERRORS:
        # Backend couldn't return a typed outcome after approval. Confirm only; don't submit it again.
        pass
    else:
        if receipt["status"] in {"saved", "already_saved"}:
            return True, f"已一次保存 {sum(bool(row['changes']) for row in plan['targets'])} 张图的样式。"
    pending(approval)
    return True, ""
