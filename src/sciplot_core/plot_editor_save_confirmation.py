"""Review native-editor submissions and confirm uncertain saves by exact receipt lookup."""

from collections.abc import Callable
from contextlib import closing
from functools import partial
from pathlib import Path
from subprocess import SubprocessError
from typing import Any, Literal

from PyQt6 import QtGui, QtWidgets

from sciplot_core.plot_editor_dialogs import review_native_decision
from sciplot_core.plot_protocol.paths import TransportError
from sciplot_core.plot_editor_presentation import release_native_approval, review_archive_edit, show_archive_apply_error
from sciplot_core.plot_editor_presentation_notes import draft_recovery_notes
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_engine.typed_intent import intent_edits
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from sciplot_core.project_lifecycle.project_file_catalog import project_file_read_session
from sciplot_core.project_lifecycle.project_file_draft_recovery import prepare_draft_recovery
from sciplot_core.plot_engine.contracts import archive_intent_lookup_request
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_intent import resume_project_file_intent


def review_managed_edit(parent: QtWidgets.QWidget, status: QtWidgets.QLabel, request: dict[str, Any], *,
                        call: Callable[[str, dict[str, Any]], dict[str, Any]],
                        approve: Callable[[QtWidgets.QWidget, QtWidgets.QLabel, dict[str, Any]], bool],
                        unconfirmed: Callable[[str], None], disable_editing: Callable[[], None],
                        refresh: Callable[[int], None]) -> None:
    """Confirm a managed edit, retaining its operation key only for a possibly sent write."""
    applying = False
    try:
        plan = call("plot.intent", {"request": {**request, "mode": "plan"}})
        if not approve(parent, status, plan):
            return
        applying = True
        result = call("plot.intent", {"request": {**request, "mode": "apply"}})
        if result["status"] == "needs_review":
            result = call("plot.decide", {"request": review_native_decision(parent, result)})
    except TransportError as exc:
        disable_editing()
        if applying and (exc.repair or {}).get("request_sent"):
            key = (exc.repair or {}).get("idempotency_key", request["idempotency_key"])
            unconfirmed(key)
            status.setText(f"写入结果未确认。请读取最新版本；用原操作编号 {key} 恢复，不要再提交。")
            return
        status.setText(f"未发出写入：{exc} 请先读取最新版本。")
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        disable_editing()
        status.setText(f"无法确认保存：{exc} 请先读取最新版本。")
    else:
        if result["commit_status"] == "committed":
            if result["ready_to_use"]:
                refresh(result["revision"])
            else:
                disable_editing()
                status.setText(f"修订 {result['revision']} 已保存，但交付未完成。"
                               "请使用 plot export 补导出，不要再提交同一修改。")
        elif result["status"] != "rejected":
            disable_editing()
            status.setText("操作尚未确认保存。请读取最新版本并按现有项目的继续提示操作。")


def review_editor_draft(parent: QtWidgets.QWidget, status: QtWidgets.QLabel, request: dict[str, Any], *,
                        service: PlotService, plot: Path, summary: dict[str, Any], baseline: ProjectFileSession | None,
                        conflict_guidance: str, approve: Callable[[QtWidgets.QWidget, QtWidgets.QLabel, dict[str, Any]], bool],
                        save: Callable[[dict[str, Any]], bool], disable_editing: Callable[[], None]) -> bool:
    review = partial(review_archive_edit, parent, status, service=service, plot=plot,
                     approve=approve, disable_editing=disable_editing)
    try:
        changed = baseline is not None and not baseline.matches_path(plot)
    except OSError as exc:
        status.setText(f"未保存；草稿仍在。不能读取磁盘上的项目：{exc}")
        return False
    if not changed or baseline is None:
        return review(request, summary=summary, preview_session=baseline, save=save)
    try:
        with project_file_read_session(plot) as latest:
            recovery = prepare_draft_recovery(
                plot, baseline_session=baseline, baseline_token=summary["revision_token"],
                edits=[{key: edit[key] for key in ("property", "target_id", "value")}
                       for edit in intent_edits(request)], current_session=latest)
            if recovery["status"] == "conflict":
                status.setText(f"这组草稿未保存。{conflict_guidance}\n" + "\n".join(draft_recovery_notes(recovery)))
                return False
            if recovery["status"] == "no_change":
                status.setText("磁盘上的版本已包含这些值，没有再次保存。")
                return False

            def save_if_current(pending: dict[str, Any]) -> bool:
                if not latest.matches_path(plot, exact=True):
                    release_native_approval(pending)
                    status.setText("未保存；核对期间磁盘版本又变了。草稿仍在，请重新核对。")
                    return False
                return save(pending)

            return review(recovery["plan_request"], save=save_if_current, preview_session=latest, draft_recovery=recovery,
                          summary={"project_id": recovery["expected_project_id"],
                                   "revision_token": RevisionToken.from_payload(recovery["current_revision"])})
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        status.setText(f"未保存；草稿仍在。无法核对磁盘上的版本：{exc}")
        return False


def submit_archive_edit(service: PlotService, plot: Path, pending: dict[str, Any], status: QtWidgets.QLabel, *,
                        saved: Callable[[dict[str, Any]], None], unconfirmed: Callable[[dict[str, Any]], None],
                        disable_editing: Callable[[], None]) -> bool:
    try:
        submit = service.rollback if "expected_target_revision" in pending else service.intent
        receipt = submit(plot, pending)
    except EngineError as exc:
        if exc.reason_code != "project_file_save_unconfirmed":
            show_archive_apply_error(status, exc, disable_editing)
            return False
    except (OSError, ValueError, RuntimeError, KeyError, SubprocessError):
        pass  # Submission may have completed; retain this request for lookup.
    else:
        if receipt.get("saved") is True and receipt.get("idempotency_key") == pending["idempotency_key"]:
            saved(receipt)
            return True
    unconfirmed(pending)
    return True


def _lookup(archive: Path, request: dict[str, Any]) -> dict[str, Any]:
    if "source_correction" in request or "source_append" in request:
        from sciplot_core.plot_engine.service import public_plot_service

        replace = "source_correction" in request
        approval = request["source_correction" if replace else "source_append"]
        with closing(public_plot_service()) as service:
            return service.add_series_project_file(archive, {**approval, "mode": "lookup"}, replace=replace)
    if "source_capture" in request:
        from sciplot_core.project_lifecycle.project_file_source_capture import project_file_source_capture

        return project_file_source_capture(archive, {"mode": "lookup", "approval": request["source_capture"]})
    if "source_figure" in request:
        from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
        from sciplot_core.project_lifecycle.project_file_append import project_file_append_xy

        return project_file_append_xy(archive, {**request["source_figure"], "mode": "lookup"},
                                      expected_generation=request["generation"], capabilities=COMPATIBILITY_CAPABILITIES)
    if "recipe_sha256" in request:
        from sciplot_core.project_lifecycle.project_file_style_cohort import project_file_style_cohort

        return project_file_style_cohort(archive, {"mode": "lookup", "approval": request})
    return resume_project_file_intent(archive, archive_intent_lookup_request(request))


def confirm_archive_save(plot: Path, request: dict[str, Any], status: QtWidgets.QLabel) -> dict[str, Any] | Literal[False] | None:
    """Return a receipt, proved absence (False), or an unresolved result (None); never submit."""
    key = request["idempotency_key"]
    try:
        receipt = _lookup(plot, request)
        if receipt["status"] == "already_saved":
            return receipt
        if receipt["status"] in {"not_saved", "not_found", "missing"}:
            status.setText("此文件现在没有记录这笔保存，未重新提交。可再次确认，或读取最新版本。"
                           f"操作编号：{key}")
            return False
    except EngineError as exc:
        if (exc.reason_code == "project_file_intent_unconfirmed"
                and exc.repair.get("action") == "retry_same_request" and exc.repair.get("automatic_retry") is False
                and request.get("expected_project_id") == exc.repair.get("project_id") is not None):
            status.setText("此文件现在没有记录这笔保存，未重新提交。可再次确认，或退出等待并读取最新版本。"
                           f"操作编号：{key}")
            return False
        elif exc.reason_code == "project_file_identity_conflict":
            status.setText(f"文件已被替换，不是原项目，未重新提交。操作编号：{key}")
        else:
            status.setText(f"未能确认这笔保存，未重新提交。{exc} 操作编号：{key}")
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        status.setText(f"未能确认这笔保存，未重新提交。{exc} 操作编号：{key}")
    return None


def complete_archive_confirmation(plot: Path, request: dict[str, Any], status: QtWidgets.QLabel, *,
                                  leave_button: QtWidgets.QPushButton, saved_action: QtGui.QAction | None,
                                  finish: Callable[[dict[str, Any] | None], None], leave: bool) -> None:
    receipt = confirm_archive_save(plot, request, status)
    leave_button.setVisible(receipt is False and not leave)
    if receipt is False and leave:
        finish(None)
    elif isinstance(receipt, dict):
        if "revision" in receipt and saved_action is not None:
            saved_action.setData(receipt)
        finish(receipt)


def receipt_summary(receipt: dict[str, Any] | None) -> str:
    if receipt is None or "revision" in receipt:
        return ""
    if receipt.get("created") and "modified" in receipt:
        return f"已确认一次保存：更新 {len(receipt['modified'])} 张图，新增 {len(receipt['created'])} 张图。"
    if receipt.get("kind") == "sciplot_project_file_shared_source_correction":
        return f"已确认一次保存 {len(receipt['modified'])} 张图的原件更正。"
    if receipt.get("kind") == "sciplot_project_file_source_capture":
        return "已确认原件已完整封存。"
    return "已确认这组图的样式保存。"
