"""Read-only native-editor recovery of the exact request that may have saved."""

from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any, Literal

from PyQt6 import QtGui, QtWidgets

from sciplot_core.plot_engine.contracts import archive_intent_lookup_request
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_intent import resume_project_file_intent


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
