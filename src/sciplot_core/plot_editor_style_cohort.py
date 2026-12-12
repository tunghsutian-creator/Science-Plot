"""Catalogue selection review for one approved archive presentation cohort."""

from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from subprocess import SubprocessError
from typing import Any
from uuid import uuid4

from PyQt6 import QtCore, QtGui, QtWidgets

from sciplot_core.plot_editor_categorical import PROPERTY, CategoricalControls
from sciplot_core.plot_editor_dialogs import NativePairReview, archive_review_image
from sciplot_core.plot_editor_presentation import EDIT_LABELS, edit_value_text, native_review_problem
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from sciplot_core.project_lifecycle.project_file_catalog import (
    figure_choices, project_file_read_session, saved_project_file_entries,
)

_OPERATION_ERRORS = (ValueError, OSError, RuntimeError, SubprocessError)
_ACCEPTED = QtWidgets.QDialog.DialogCode.Accepted
SavePending = Callable[[dict[str, Any]], None]


def catalogue_cohort_request(session: ProjectFileSession, record: dict[str, Any], donor: str, plots: list[str],
                             *, skip_unmatched: bool) -> dict[str, Any]:
    from sciplot_core.project_lifecycle.project_file_style_recipe import read_style_recipe

    with session.store._validation_window():
        if (session.project_id, session.opened_generation) != (record["project_id"], record["generation"]):
            raise ValueError("项目已更新。请重新打开图目录、选择来源和目标。")
        selected = {donor, *plots}
        entries = [entry for entry in saved_project_file_entries(session, logical=True) if entry["plot_id"] in selected]
        choices = figure_choices(session, entries, include_revision_tokens=True, logical=True)
        tokens = {choice["plot_id"]: choice["revision_token"] for choice in choices if "revision_token" in choice}
        if set(tokens) != selected:
            raise ValueError("来源或目标没有可核对的有效修订。")
        recipe = read_style_recipe(session, RevisionToken.from_payload(tokens[donor]), entries=entries, logical=True)
        return {"mode": "plan", "expected_project_id": session.project_id,
                "expected_generation": session.opened_generation, "idempotency_key": uuid4().hex,
                "donor_revision": tokens[donor], "recipe_sha256": recipe["fingerprint"],
                "targets": [{"revision_token": tokens[plot_id], "unmatched": "skip" if skip_unmatched else "reject"}
                            for plot_id in plots]}


class CohortReview(NativePairReview):
    """Review only the matched style edits in the selected figures."""

    def __init__(self, parent: QtWidgets.QWidget, plan: dict[str, Any], labels: dict[str, str],
                 previews: dict[str, tuple[QtGui.QPixmap, QtGui.QPixmap]]) -> None:
        self._plan, self._labels = plan, labels
        super().__init__(parent, "核对所选图的样式", plan["targets"], labels, previews, self._detail,
                         after_caption="应用样式后", detail_name="样品匹配、样式变化与版面影响",
                         ready="全部已核对。保存只改变所选图的这些样式，不改原始数据或版面绑定。")

    def _detail(self, row: dict[str, Any]) -> str:
        old, new = (row[key]["revision"] for key in ("old_revision", "new_revision"))
        matches = {item["target_layer_id"]: item["sample"] for item in row.get("matched", ())}
        lines = [f"{self._labels[row['plot_id']]} · r{old} → r{new}"]
        if matches:
            lines.append("匹配：" + "、".join(matches.values()))
        if row.get("unmatched"):
            lines.append("保留未匹配：" + "、".join(str(item["sample"]) for item in row["unmatched"]))
        for item in row.get("matched", ()):
            if item.get("unavailable_properties"):
                absent = "、".join(EDIT_LABELS[field] for field in item["unavailable_properties"])
                lines.append(f"{item['sample']} 未改：目标没有对应标记（{absent}）。")
        for edit in row["changes"]:
            target, prop = edit["target_id"], edit["property"]
            before = f"{edit_value_text(edit['before'], prop)} → " if "before" in edit else ""
            lines.append(f"{matches.get(target, target)} · {EDIT_LABELS[prop]}：{before}{edit_value_text(edit['value'], prop)}")
        if not row["changes"]:
            lines.append("与来源样式已相同，图不保存新修订。")
        lines.extend(f"版面 {page['page_id']} / {page['panel_id']} 保持绑定原修订 r{page['revision']}，不会自动更新。"
                     for page in self._plan["page_bindings"] if page["plot_id"] == row["plot_id"])
        return "\n".join(lines)

def apply_catalogue_styles(parent: QtWidgets.QWidget, path: Path, record: dict[str, Any], donor: str,
                           plots: list[str], *, skip_unmatched: bool,
                           pending: SavePending) -> tuple[bool, str]:
    def build(session):
        return catalogue_cohort_request(session, record, donor, plots, skip_unmatched=skip_unmatched)

    return review_catalogue_changes(parent, path, record, build, pending)


def review_catalogue_changes(parent, path, record, build_request, pending):
    from sciplot_core.project_lifecycle.project_file_style_cohort import project_file_style_cohort

    previews: dict[str, tuple[QtGui.QPixmap, QtGui.QPixmap]] = {}

    def thumbnail(sealed: dict[str, Any]) -> QtGui.QPixmap:
        return archive_review_image(sealed).scaled(425, 330, QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                                                  QtCore.Qt.TransformationMode.SmoothTransformation)

    def receive_preview(plot_id: str, before: dict[str, Any], after: dict[str, Any]) -> None:
        previews[plot_id] = thumbnail(before), thumbnail(after)

    with project_file_read_session(path, logical=True) as session:
        request = build_request(session)
        plan = project_file_style_cohort(path, request, preview_sink=receive_preview, plan_session=session)
    if plan["status"] == "no_change":
        return False, "这组图的样式不需要更新。"
    approval = plan["apply_request"]
    review = None
    accepted = False
    try:
        labels = {row["plot_id"]: row["name"] or row["label"] for row in record["items"]}
        if set(previews) != {row["plot_id"] for row in plan["targets"] if row["changes"]}:
            raise ValueError("核对图不完整，未保存任何图。")
        review = CohortReview(parent, plan, labels, previews)
        accepted = review.exec() == _ACCEPTED
        if not accepted:
            return False, "已取消，未更改任何图。"
    finally:
        if review is not None:
            review.deleteLater()
        if not accepted and "review_id" in approval:
            with suppress(EngineError, OSError):
                project_file_style_cohort(path, {"mode": "cancel", "approval": approval})

    try:
        receipt = project_file_style_cohort(path, approval)
    except EngineError as error:
        if message := native_review_problem(error):
            return False, message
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


def edit_catalogue_categories(parent, path, record, plots, pending):
    from sciplot_core.project_lifecycle.project_file_catalog import (
        project_file_read_session, saved_project_file_entries, saved_project_file_figure,
    )
    from sciplot_core.project_lifecycle.project_file_summary import _summarize

    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle("分别编辑所选分类图")
    dialog.resize(560, 480)
    layout = QtWidgets.QVBoxLayout(dialog)
    tabs = QtWidgets.QTabWidget()
    layout.addWidget(tabs)
    labels = {row["plot_id"]: row["name"] or row["label"] for row in record["items"]}
    drafts = []
    with project_file_read_session(path, logical=True) as session, session.store._validation_window():
        if (session.project_id, session.opened_generation) != (record["project_id"], record["generation"]):
            raise ValueError("项目已更新。请重新打开图目录。")
        entries = saved_project_file_entries(session, logical=True)
        for plot in plots:
            owner, document = saved_project_file_figure(session, plot, entries=entries, exact_plot_id=True, logical=True)
            summary = _summarize(session, document, owner=owner)
            target = next(((key, info["categorical_display"]) for key, info in summary["edit_targets"].items()
                           if PROPERTY in info["properties"]), None)
            if target is None:
                raise ValueError(f"所选图「{labels[plot]}」不是可编辑的分类图。")
            controls = CategoricalControls()
            controls.configure(target[1])
            tabs.addTab(controls, labels[plot])
            drafts.append((summary["revision_token"], target[0], controls))
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                         | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText("核对全部修改…")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
        return False, "已取消草稿，未更改任何图。"
    targets = [{"revision_token": token,
                "edits": [{"target_id": target, "property": PROPERTY, "value": controls.value()}]}
               for token, target, controls in drafts]
    return review_catalogue_changes(parent, path, record, lambda session: {
        "mode": "plan", "expected_project_id": record["project_id"], "expected_generation": record["generation"],
        "idempotency_key": uuid4().hex, "targets": targets}, pending)
