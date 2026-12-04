"""A native figure view with edits owned by the existing plot protocol."""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from subprocess import SubprocessError
from typing import Any

from PyQt6 import QtCore, QtGui, QtWidgets

from sciplot_core.archive_plot_view import ArchiveNativeView, archive_plot_view, editor_target_path
from sciplot_core.panel_assembly.archive_selection import PageFigureReader
from sciplot_core.plot_editor_presentation_notes import draft_recovery_notes
from sciplot_core.plot_editor_catalog import catalog_button
from sciplot_core.plot_editor_dialogs import (
    approve_edit, archive_export_actions, build_plot_editor_controls,
    editor_tick_text, editor_ticks_value, review_native_decision, update_archive_figure_choices,
)
from sciplot_core.plot_editor_history import archive_history_action
from sciplot_core.plot_editor_hit_inspector import HitInspector, install_hit_inspector
from sciplot_core.plot_editor_native_hit import native_hits
from sciplot_core.plot_editor_native_view import open_plot_view
from sciplot_core.plot_editor_pages import paper_pages_button
from sciplot_core.plot_editor_peaks import archive_peak_action
from sciplot_core.plot_editor_presentation import (
    ArchivePresentationDraft, create_presentation_editor, editor_intent_address,
    has_presentation_styles, release_native_approval, review_archive_edit, show_archive_apply_error,
)
from sciplot_core.plot_editor_save_confirmation import complete_archive_confirmation, receipt_summary
from sciplot_core.plot_editor_sources import source_workbench_button
from sciplot_core.plot_engine.service import public_plot_service
from sciplot_core.plot_protocol.client import call
from sciplot_core.plot_protocol.paths import TransportError
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_mark_evidence import read_mark_evidence
from sciplot_core.project_lifecycle.paths import is_standalone_project
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from sciplot_core.project_lifecycle.project_file_catalog import project_file_read_session
from sciplot_core.studio_core.qt_compat import ensure_veusz_qsettings_compat
from sciplot_core.studio_core.runtime import ensure_veusz_runtime_path


class PlotEditor(QtWidgets.QMainWindow):
    def __init__(self, plot: Path, *, socket_path: Path | None, timeout: float, figure_id: str | None = None) -> None:
        super().__init__()
        self.plot, self.archive = plot, is_standalone_project(plot)
        self.figure_id, self._choose_archive_figure = figure_id, figure_id is None
        self.archive_project_id: str | None = None
        self._archive_session: ProjectFileSession | None = None
        self._archive_lifetime = ExitStack()
        self.destroyed.connect(self._archive_lifetime.close)
        self.archive_request: dict[str, Any] | None = None
        self._presentation_draft: ArchivePresentationDraft | None = None
        self.socket_path, self.timeout = socket_path, timeout
        self.summary: dict[str, Any] = {}
        self.viewer: Any = None
        self._hit_inspector: HitInspector | None = None
        self.unconfirmed: tuple[int, str] | None = None
        (self.body_layout, self.status, self.figures, self.axes, self.edit_property,
         self.label, self.review, self.refresh, self.retry, self.leave_pending, self.presentation) = build_plot_editor_controls(
            self, plot, archive=self.archive)
        self.presentation.clicked.connect(self._edit_presentation)
        self.figures.currentIndexChanged.connect(self._select_archive_plot)
        self.retry.clicked.connect(self._confirm_archive)
        self.leave_pending.clicked.connect(lambda: self._confirm_archive(leave=True))
        self.axes.currentIndexChanged.connect(self._selected_axis)
        self.edit_property.currentIndexChanged.connect(self._selected_axis)
        self.review.clicked.connect(self._edit)
        self.refresh.clicked.connect(self._refresh)
        ensure_veusz_runtime_path()
        ensure_veusz_qsettings_compat()
        self._archive_service = public_plot_service() if self.archive else None
        try:
            service = self._archive_service
            self.export_pdf, self.export_tiff, self.export_saved, self._update_exports = (
                archive_export_actions(self, plot, self.status, lambda: self.summary, service=service)
                if service is not None else (None, None, None, None))
            if service is not None:
                def current() -> dict[str, Any]:
                    return self.summary if not self._has_archive_draft() else {}
                archive_history_action(self, plot, self.status, current, service=service, save=self._save_archive)
                self._mark_annotate = archive_peak_action(
                    self, plot, self.status, current, service=service, save=self._save_archive)
                self.inspect_marks = self.menuBar().addMenu("观测").addAction("点击检查实测数据")
                self.inspect_marks.setCheckable(True)
                self.inspect_marks.setEnabled(False)
                self.inspect_marks.toggled.connect(self._toggle_inspection)
                self.destroyed.connect(service.close)
                self.pages_button = paper_pages_button(self, plot, lambda: self.archive_project_id,
                    self.refresh_on_reopen, lambda: self._source_project() is not None)
                self.body_layout.addWidget(self.pages_button)
                self.body_layout.addWidget(source_workbench_button(
                    self, plot, self.status, self._source_project, self._archive_saved, self._show_archive_unconfirmed,
                    service, self.refresh_on_reopen, lambda: self.summary))
                self.body_layout.addWidget(catalog_button(
                    self, plot, self.status, self._source_project,
                    self.refresh_on_reopen, self._show_archive_unconfirmed))
            self._refresh(initial=True)
        except Exception:
            if self._archive_service is not None:
                self._archive_service.close()
            raise

    def _call(self, method: str, **params: Any) -> dict[str, Any]:
        return call(method, {"plot": str(self.plot), **params},
                    socket_path=self.socket_path, timeout=self.timeout)

    def _selected_axis(self) -> None:
        target = self.axes.currentData()
        selected = self.summary.get("edit_targets", {}).get(target, {})
        enabled = target is not None and self.axes.isEnabled() and self.archive_request is None
        ticks = self.edit_property.currentData() == "axis.ticks"
        self.edit_property.setEnabled(enabled)
        self.label.setAccessibleName("主刻度" if ticks else "新坐标轴标题")
        self.label.setPlaceholderText("逗号分隔的主刻度" if ticks else "新坐标轴标题")
        self.label.setText("" if ticks else selected.get("label", ""))
        if enabled and ticks:
            try:
                text = editor_tick_text(self.summary, target, archive=self.archive,
                                        describe=lambda query: self._call("plot.describe", description=query))
                self.label.setText(text)
                self.label.setPlaceholderText("留空恢复自动刻度" if self.summary.get("domain_semantics")
                                              else "留空隐藏主刻度")
            except (OSError, ValueError, RuntimeError, KeyError) as exc:
                self.status.setText(f"未读取主刻度：{exc} 请读取最新版本。")
                enabled = False
        self.label.setEnabled(enabled)
        self.review.setEnabled(enabled)

    def _disable_editing(self) -> None:
        for widget in (self.axes, self.edit_property, self.label, self.review, self.presentation):
            widget.setEnabled(False)
        if self._update_exports is not None:
            self._update_exports({})

    def _refresh(self, initial: bool = False, *, saved_revision: int | None = None) -> None:
        try:
            self._load_current()
        except (OSError, ValueError, RuntimeError, KeyError, SubprocessError) as exc:
            self._disable_editing()
            if initial:
                raise
            context = "未能读取最新版本" if saved_revision is None else f"修订 {saved_revision} 已保存，但未能刷新窗口"
            detail = "原生绘图未完成，请重试读取。" if isinstance(exc, SubprocessError) else str(exc)
            self.status.setText(f"{context}：{detail}")
        else:
            if saved_revision is not None:
                self.status.setText(f"已确认保存修订 {saved_revision}。{self.status.text()}")

    def _has_archive_draft(self) -> bool:
        return self.archive_request is not None or self._presentation_draft is not None or self.label.isModified()

    def _source_project(self) -> str | None:
        return self.archive_project_id if not self._has_archive_draft() and self.pages_button.isEnabled() else None

    def refresh_on_reopen(self) -> None:
        """Keep the open figure and its draft when Finder opens this path again."""
        if self.archive_request is not None:
            return  # Do not replace an unconfirmed save's recovery instruction.
        session = self._archive_session
        try:
            if session is not None and session.matches_path(self.plot):
                return
        except OSError:
            pass
        if self._has_archive_draft():
            message = self._presentation_draft.message if self._presentation_draft is not None else self.status
            message.setText("磁盘上的项目已更改或无法读取。已保留你的草稿。请先核对最新版本，再继续编辑。")
            return
        self._refresh()

    def _load_current(self) -> None:
        if self.archive:
            self._load_archive()
            return
        summary = self._call("plot.describe", description={"scope": "summary"})
        if (summary.get("plot_type"), summary.get("plot_ir_version"), summary.get("plot")) != (
                "ManagedPlot", 2, str(self.plot)):
            raise ValueError("请提供一个现有 Managed v2 图的精确路径，不是项目目录、原始数据或 VSZ。")
        if self.summary and summary["plot_id"] != self.summary["plot_id"]:
            raise ValueError("这个路径上的图已被替换。请关闭窗口，再打开要编辑的图。")
        if self.unconfirmed is not None and summary["revision"] == self.unconfirmed[0]:
            raise ValueError(f"原操作仍未确认。请用原操作编号 {self.unconfirmed[1]} 恢复；不要再提交。")
        publication = summary["export_current"].get("publication", {})
        if summary.get("pending") or summary.get("status") != "current" or not publication.get("ready_to_use"):
            next_action = (summary.get("next_step") or {}).get("action", "plot.export")
            raise ValueError(f"这张图暂不能编辑。请先处理当前操作或恢复已核验的图：{next_action}。")
        self._view(Path(summary["artifact"]), publication["document_sha256"])
        self.unconfirmed = None
        self._show_summary(summary)

    def _show_summary(self, summary: dict[str, Any]) -> None:
        same_figure = self.summary.get("plot_id") == summary["plot_id"]
        selected = self.axes.currentData() if same_figure else None
        self.summary = summary
        if self._update_exports is not None:
            self._update_exports(summary if self.archive_request is None else {})
        self.axes.setEnabled(self.archive_request is None)
        with QtCore.QSignalBlocker(self.axes):
            self.axes.clear()
            self.axes.addItem("选择坐标轴", None)
            for target, edit in summary["edit_targets"].items():
                if "axis.label" in edit["properties"]:
                    self.axes.addItem(f"{edit['label']}  ({target})", target)
            self.axes.setCurrentIndex(max(0, self.axes.findData(selected)))
        batch = self.archive and has_presentation_styles(summary["edit_targets"])
        self.presentation.setVisible(batch)
        self.presentation.setEnabled(batch and self.archive_request is None)
        for widget in (self.axes, self.edit_property, self.label, self.review):
            widget.setVisible(not batch)
        edits = "坐标轴与曲线样式，修改可以一次保存" if batch else "坐标轴标题和主刻度"
        self.status.setText(f"修订 {summary['revision']} · {summary['plot_id']}。可修改{edits}。")
        self._selected_axis()
        if self.archive_request is not None:
            self._show_archive_unconfirmed(self.archive_request)

    def _select_archive_plot(self) -> None:
        plot_id = self.figures.currentData()
        if plot_id is None or plot_id == self.figure_id or self.archive_request is not None:
            return
        try:
            self._load_archive(plot_id)
        except (OSError, ValueError, RuntimeError, KeyError, SubprocessError) as exc:
            self._disable_editing()
            with QtCore.QSignalBlocker(self.figures):
                self.figures.setCurrentIndex(self.figures.findData(self.figure_id))
            detail = "原生绘图未完成，请重新选择要打开的图。" if isinstance(exc, SubprocessError) else str(exc)
            self.status.setText(f"无法打开所选图：{detail}")

    def _load_archive(self, selection: str | None = None) -> None:
        target = self.figure_id if selection is None else selection
        session = self._archive_session
        if session is not None and session.matches_path(self.plot):
            replace_session = False
            if target == self.summary.get("plot_id") and self.viewer is not None:
                self._show_summary(self.summary)
                return
            summary, has_view = self._show_archive_view(session, target)
        else:
            replace_session = True
            with ExitStack() as staged:
                session = staged.enter_context(project_file_read_session(self.plot))
                summary, has_view = self._show_archive_view(session, target)
                self._archive_lifetime.close()
                self._archive_lifetime.enter_context(staged.pop_all())
                self._archive_session = session
        self.archive_project_id = summary["project_id"]
        self.pages_button.setEnabled(summary.get("kind") != "sciplot_project_file_prepared_migration")
        if summary.get("kind") == "sciplot_project_file_prepared_migration":
            self.summary = summary
            self._close_viewer()
            self._disable_editing()
            self.figures.hide()
            names = "、".join(figure["figure_id"] for figure in summary["figures"])
            command = summary["next_step"]["command"]
            self.status.setText(f"旧版流变套图（只读）。现有图：{names}。\n"
                                f"要继续编辑，请用 {command} 将所选图保存到新的项目文件。原文件不变。")
            return
        if not has_view:
            update_archive_figure_choices(self.figures, summary["figures"], self.figure_id, self._choose_archive_figure)
            self._disable_editing()
            self.status.setText("请选择要查看和编辑的图。" if summary["figures"] else "此项目仅有版面，点击「查看稿件版面」打开。")
            return
        self.figure_id = summary["plot_id"]
        if replace_session:
            update_archive_figure_choices(self.figures, summary["figures"], self.figure_id, self._choose_archive_figure)
        self.figures.setEnabled(self.archive_request is None)
        self._show_summary(summary)

    def _show_archive_view(self, session: ProjectFileSession, target: str | None) -> tuple[dict[str, Any], bool]:
        assert self._archive_service is not None
        summary, native, seal = archive_plot_view(
            self._archive_service, session, target, expected_project_id=self.archive_project_id,
            include_choices=self._choose_archive_figure and (target is None or session is not self._archive_session))
        if native is not None:
            assert seal is not None
            self._view(native, seal, exact_scalar_grid=summary.get("exact_scalar_grid", False))
            self._inspect_native_view(summary["native_export_view"], summary["revision_token"])
        return summary, native is not None

    def _toggle_inspection(self, enabled: bool) -> None:
        if self._hit_inspector is not None:
            self._hit_inspector.set_enabled(enabled)

    def _inspect_native_view(self, view: ArchiveNativeView, token: RevisionToken) -> None:
        session = view.session
        reader = PageFigureReader(session)
        witness = None

        def check() -> None:
            view.require_current_observation(self.plot, session.project_id, token)

        def locate(viewer, position):
            nonlocal witness
            check()
            if witness is None:
                with session.archive_read_scope():
                    head = reader.selected_figure(token, "current")
                    witness = reader.retained_witness(head.owner, head.envelope, token)
            return native_hits(viewer, witness.ir, position)

        def observe(reference: dict[str, Any]) -> dict[str, Any]:
            check()
            assert witness is not None
            with session.archive_read_scope():
                result = read_mark_evidence(session, witness, reference)
            check()
            return result

        def can_annotate(reference: dict[str, Any], receipt: dict[str, Any]) -> bool:
            from sciplot_core.plot_ir.figure_document import figure_spec
            from sciplot_core.project_lifecycle.project_file_observed_peaks import observed_peak_targets

            return (not self._has_archive_draft() and reference["family"] == "curve"
                    and reference["layer_id"] in observed_peak_targets(view.document, figure_spec(view.document)))

        self._hit_inspector = install_hit_inspector(
            self.viewer, locate, observe, parent=self, annotate=self._mark_annotate,
            can_annotate=can_annotate)
        self.inspect_marks.setEnabled(True)
        self._toggle_inspection(self.inspect_marks.isChecked())

    def _view(self, path: Path, expected_sha: str, *, exact_scalar_grid: bool = False) -> None:
        viewer = open_plot_view(self, path, expected_sha, exact_scalar_grid=exact_scalar_grid)
        self._close_viewer()
        self.viewer = viewer
        self.body_layout.insertWidget(0, viewer, 1)
        viewer.actionForceUpdate()

    def _close_viewer(self) -> None:
        self._hit_inspector = None
        if getattr(self, "inspect_marks", None) is not None:
            self.inspect_marks.setEnabled(False)
        if self.viewer is not None:
            self.removeToolBar(self.viewer.viewtoolbar)
            self.viewer.viewtoolbar.deleteLater()
            self.body_layout.removeWidget(self.viewer)
            self.viewer.close()
            self.viewer.deleteLater()
            self.viewer = None

    def closeEvent(self, event: QtGui.QCloseEvent | None) -> None:
        self._close_viewer()
        if self._archive_service is not None:
            self._archive_service.close()
        self._archive_lifetime.close()
        self._archive_session = None
        super().closeEvent(event)

    def _edit_presentation(self) -> None:
        draft = create_presentation_editor(self, self.summary, self.status, self._edit_archive)
        self._presentation_draft = draft
        try:
            draft.exec()
        finally:
            self._presentation_draft = None
            draft.deleteLater()

    def _edit(self) -> None:
        prop = self.edit_property.currentData()
        value: str | list[float] | dict[str, str] | None
        value = (editor_ticks_value(self.label.text(), self.status,
                                    automatic=bool(self.summary.get("domain_semantics")))
                 if prop == "axis.ticks" else self.label.text())
        if value is None:
            return
        request = {**editor_intent_address(self.summary), "property": prop, "target_id": self.axes.currentData(), "value": value}
        if self.archive:
            self._edit_archive(request)
            return
        applying = False
        try:
            plan = self._call("plot.intent", request={**request, "mode": "plan"})
            if not approve_edit(self, self.status, plan):
                return
            applying = True
            result = self._call("plot.intent", request={**request, "mode": "apply"})
            if result["status"] == "needs_review":
                result = self._call("plot.decide", request=review_native_decision(self, result))
        except TransportError as exc:
            self._disable_editing()
            if applying and (exc.repair or {}).get("request_sent"):
                key = (exc.repair or {}).get("idempotency_key", request["idempotency_key"])
                self.unconfirmed = self.summary["revision"], key
                self.status.setText(f"写入结果未确认。请读取最新版本；用原操作编号 {key} 恢复，不要再提交。")
            else:
                self.status.setText(f"未发出写入：{exc} 请先读取最新版本。")
            return
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            self._disable_editing()
            self.status.setText(f"无法确认保存：{exc} 请先读取最新版本。")
            return
        if result["commit_status"] == "committed":
            if result["ready_to_use"]:
                self._refresh(saved_revision=result["revision"])
            else:
                self._disable_editing()
                self.status.setText(f"修订 {result['revision']} 已保存，但交付未完成。"
                                    "请使用 plot export 补导出，不要再提交同一修改。")
        elif result["status"] != "rejected":
            self._disable_editing()
            self.status.setText("操作尚未确认保存。请读取最新版本并按现有项目的继续提示操作。")

    def _edit_archive(self, request: dict[str, Any]) -> bool:
        assert self._archive_service is not None
        if self.archive_request is not None:
            return False  # The existing unresolved receipt owns this editor.
        baseline = self._archive_session
        try:
            changed = baseline is not None and not baseline.matches_path(self.plot)
        except OSError as exc:
            self.status.setText(f"未保存；草稿仍在。不能读取磁盘上的项目：{exc}")
            return False
        if changed and baseline is not None:
            return self._review_archive_draft_recovery(request, baseline)
        return review_archive_edit(
            self._presentation_draft or self, self.status, request, service=self._archive_service,
            plot=self.plot, summary=self.summary, preview_session=baseline,
            approve=approve_edit, save=self._save_archive, disable_editing=self._disable_editing,
        )

    def _review_archive_draft_recovery(self, request: dict[str, Any],
                                       baseline: ProjectFileSession) -> bool:
        from sciplot_core.plot_engine.typed_intent import intent_edits
        from sciplot_core.project_lifecycle.contracts import RevisionToken
        from sciplot_core.project_lifecycle.project_file_draft_recovery import prepare_draft_recovery

        assert self._archive_service is not None
        draft = self._presentation_draft or self
        try:
            with project_file_read_session(self.plot) as latest:
                recovery = prepare_draft_recovery(
                    self.plot, baseline_session=baseline, baseline_token=self.summary["revision_token"],
                    edits=[{key: edit[key] for key in ("property", "target_id", "value")}
                           for edit in intent_edits(request)], current_session=latest)
                if recovery["status"] == "conflict":
                    guidance = ("可移除冲突项后重新核对，或取消草稿后再读取新版。"
                                if self._presentation_draft is not None else
                                f"已保留输入。要放弃这次输入，请选择“{self.refresh.text()}”。")
                    self.status.setText(f"这组草稿未保存。{guidance}\n" + "\n".join(draft_recovery_notes(recovery)))
                    return False
                if recovery["status"] == "no_change":
                    self.status.setText("磁盘上的版本已包含这些值，没有再次保存。")
                    return False
                def save(pending: dict[str, Any]) -> bool:
                    if not latest.matches_path(self.plot, exact=True):
                        release_native_approval(pending)
                        self.status.setText("未保存；核对期间磁盘版本又变了。草稿仍在，请重新核对。")
                        return False
                    return self._save_archive(pending)

                return review_archive_edit(
                    draft, self.status, recovery["plan_request"], service=self._archive_service,
                    plot=self.plot, summary={"project_id": recovery["expected_project_id"],
                                            "revision_token": RevisionToken.from_payload(recovery["current_revision"])},
                    preview_session=latest, approve=approve_edit, save=save,
                    disable_editing=self._disable_editing, draft_recovery=recovery,
                )
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            self.status.setText(f"未保存；草稿仍在。无法核对磁盘上的版本：{exc}")
            return False

    def _confirm_archive(self, *, leave: bool = False) -> None:
        if self.archive_request is not None:
            complete_archive_confirmation(self.plot, self.archive_request, self.status, leave_button=self.leave_pending,
                                          saved_action=self.export_saved, finish=self._archive_saved, leave=leave)

    def _show_archive_unconfirmed(self, pending: dict[str, Any]) -> None:
        self.archive_request = pending
        self.figures.setEnabled(False)
        self._disable_editing()
        self.retry.show()
        self.leave_pending.hide()
        self.status.setText("上一笔保存未确认。请确认原操作，不要重新提交。"
                            f"操作编号：{pending['idempotency_key']}")

    def _save_archive(self, pending: dict[str, Any]) -> bool:
        """Close the draft only after a save or handoff to receipt recovery."""
        assert self._archive_service is not None
        try:
            receipt = (self._archive_service.rollback if "expected_target_revision" in pending else self._archive_service.intent)(self.plot, pending)
        except EngineError as exc:
            if exc.reason_code == "project_file_save_unconfirmed":
                self._show_archive_unconfirmed(pending)
                return True
            show_archive_apply_error(self.status, exc, self._disable_editing)
            return False
        except (OSError, ValueError, RuntimeError, KeyError, SubprocessError):
            self._show_archive_unconfirmed(pending)
            return True
        if not (receipt.get("saved") is True and receipt.get("idempotency_key") == pending["idempotency_key"]):
            self._show_archive_unconfirmed(pending)
            return True
        self._archive_saved(receipt)
        return True

    def _archive_saved(self, receipt: dict[str, Any] | None) -> None:
        self.archive_request = None
        self.retry.hide()
        self.leave_pending.hide()
        if receipt and receipt.get("kind") == "sciplot_project_file_append":
            self.figure_id = receipt["plot_id"]
        self._refresh(saved_revision=receipt.get("revision") if receipt else None)
        if note := receipt_summary(receipt):
            self.status.setText(f"{note} {self.status.text()}")

def run_editor(plot: Path, *, socket_path: Path | None, timeout: float, figure_id: str | None = None) -> int:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(editor_target_path(plot, figure_id), socket_path=socket_path, timeout=timeout, figure_id=figure_id)
    window.show()
    return app.exec()
