"""Inspection, duplication and delivery actions inside the existing Paper Pages dialogue."""

from pathlib import Path
from subprocess import SubprocessError
from typing import Any
from uuid import uuid4

from PyQt6 import QtCore, QtGui, QtWidgets

from sciplot_core.plot_editor_fork import save_selected_page_project
from sciplot_core.plot_editor_page_review import review_error, review_page
from sciplot_core.source_coverage.file_snapshots import stable_file_snapshot

EXPORT_FORMATS = (
    ("PDF", ("pdf",)),
    ("300 dpi TIFF", ("tiff_300",)),
    ("PDF + 300 dpi TIFF", ("pdf", "tiff_300")),
    ("PDF + 源数据", ("pdf", "source_data")),
    ("PDF + 300 dpi TIFF + 源数据", ("pdf", "tiff_300", "source_data")),
)


class SavedPageActions:
    def __init__(self, dialog: Any) -> None:
        self.dialog = dialog
        self.view = QtWidgets.QStackedWidget(dialog)
        self.view.addWidget(dialog.grid)
        scroll = QtWidgets.QScrollArea()
        self.image = QtWidgets.QLabel()
        self.image.setAccessibleName("已存版面实际 PDF")
        scroll.setWidget(self.image)
        scroll.setAlignment(QtCore.Qt.AlignmentFlag.AlignHCenter)
        self.view.addWidget(scroll)
        self.preview = QtWidgets.QPushButton("查看已存印刷版面…")
        self.preview.clicked.connect(self._show)
        self.fork = QtWidgets.QPushButton("复制为新稿件版面…")
        self.fork.clicked.connect(self._fork)
        self.issue = QtWidgets.QPushButton("交付可返还的版面副本…")
        self.issue.clicked.connect(self._issue)
        self.copy_project = QtWidgets.QPushButton("将此已存版面另存为项目…")
        self.copy_project.clicked.connect(self._copy_project)
        self.export = QtWidgets.QPushButton("导出版面…")
        self.export.clicked.connect(self._export)
        self.saved = QtWidgets.QCheckBox("按版面保存的原图修订查看、交付或另存（不更新来源）")
        self.saved.toggled.connect(lambda: self.update(self.dialog.page, reset=False))

    def update(self, page: dict[str, Any] | None, *, reset: bool = True) -> None:
        if reset:
            with QtCore.QSignalBlocker(self.saved):
                self.saved.setChecked(False)
        self.image.clear()
        self.view.setCurrentIndex(0)
        self.preview.setText("查看已存印刷版面…")
        issues = page["source_issues"] if page else []
        populated = bool(page and page["panels"])
        self.saved.setEnabled(populated and all(issue.get("current_source") for issue in issues))
        available = populated and (not issues or (self.saved.isEnabled() and self.saved.isChecked()))
        self.preview.setEnabled(available)
        self.export.setEnabled(available)
        self.copy_project.setEnabled(available)
        self.issue.setEnabled(populated and not issues and self.dialog.can_review())
        self.fork.setEnabled(populated and not issues and self.dialog.can_review())

    def _fields(self, page: dict[str, Any]) -> dict[str, Any]:
        fields = {"page_id": page["page_id"], "expected_revision": page["revision"],
                  "expected_project_id": self.dialog.project_id}
        if self.saved.isChecked():
            fields.update(source_policy="exact_saved_bindings", expected_generation=self.dialog._page_generation)
        return fields

    def _show(self) -> None:
        dialog, page = self.dialog, self.dialog.page
        if page is None or not self.preview.isEnabled():
            return
        if self.view.currentIndex() == 1:
            self.update(page, reset=False)
            return
        fields = self._fields(page) | {"expected_generation": dialog._page_generation}
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        try:
            result = dialog._request("archive-preview", **fields)
            if result is None:
                return
            preview = result["preview"]
            raw = stable_file_snapshot(Path(preview["path"]), label="saved page preview",
                                       expected_sha256=preview["sha256"])["bytes"]
            picture = QtGui.QPixmap()
            if not picture.loadFromData(raw, "PNG"):
                raise ValueError("无法显示实际保存版面。")
            self.image.setPixmap(picture)
            self.image.resize(picture.size())
        except (OSError, ValueError, RuntimeError, SubprocessError) as exc:
            dialog._show_failure(exc)
            return
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.view.setCurrentIndex(1)
        self.preview.setText("返回面板位置")
        self._message(page, "正在查看", "。未修改项目。")

    def _issue(self) -> None:
        from sciplot_core.plot_editor_editable_handoff import issue_editable_handoff

        dialog, page = self.dialog, self.dialog.page
        if page is None or not self.issue.isEnabled() or not dialog.can_review():
            return
        try:
            notice = issue_editable_handoff(dialog, dialog.path, project_id=dialog.project_id,
                generation=dialog._page_generation, page=page)
        except (ValueError, OSError, RuntimeError) as exc:
            dialog.status.setText(f"未确认授权副本：{exc}")
            return
        if notice is not None:
            dialog.reload(selected=page["page_id"])
            dialog.status.setText(notice)

    def _fork(self) -> None:
        dialog, page = self.dialog, self.dialog.page
        if page is None or not self.fork.isEnabled() or not dialog.can_review():
            return
        name = QtWidgets.QLineEdit()
        name.setMaxLength(80)
        if not dialog._entry_form("复制为新稿件版面", [("新稿件版面名称", name)]) or not name.text().strip():
            return
        edit = {"action": "archive-apply", "page_id": "page-" + uuid4().hex[:12], "expected_revision": None,
                "operations": [{"op": "duplicate_page", "source_page_id": page["page_id"],
                                "source_revision": page["revision"], "name": name.text().strip()}]}
        try:
            receipt = review_page(dialog, str(dialog.path), dialog.project_id, dialog._page_generation, edit, ("pdf",))
        except (OSError, ValueError, RuntimeError, SubprocessError) as exc:
            dialog.status.setText(f"未复制：{review_error(exc)} 请读取最新版本。")
            return
        if receipt and receipt.get("saved"):
            dialog.reload(selected=receipt["page_id"])
        elif receipt and receipt.get("status") == "pending":
            dialog.status.setText("新稿件版面保存尚未确认。请读取最新版本核对，勿重复保存。")

    def _copy_project(self) -> None:
        dialog, page = self.dialog, self.dialog.page
        if page is None or not self.copy_project.isEnabled():
            return
        try:
            saved = save_selected_page_project(dialog, dialog.path, project_id=dialog.project_id,
                generation=dialog._page_generation, page_id=page["page_id"], revision=page["revision"],
                exact_saved_bindings=self.saved.isChecked())
        except (OSError, ValueError, RuntimeError, SubprocessError) as exc:
            dialog.status.setText(f"未另存独立项目：{review_error(exc)}")
            return
        if saved:
            self._message(page, "已另存可编辑的", f"：{saved['project_file']}")

    def _export(self) -> None:
        dialog, page = self.dialog, self.dialog.page
        if not page or not self.export.isEnabled():
            return
        choice = QtWidgets.QComboBox()
        for title, formats in EXPORT_FORMATS:
            choice.addItem(title, ",".join(formats))
        if not dialog._entry_form("选择版面导出格式", [("文件格式", choice)]):
            return
        formats = choice.currentData().split(",")
        proposed = dialog.path.with_name(f"{dialog.path.stem} - {page['page_id']}")
        fields = self._fields(page)
        options = QtWidgets.QFileDialog.Option.DontConfirmOverwrite
        if formats == ["pdf"]:
            output, _ = QtWidgets.QFileDialog.getSaveFileName(
                dialog, "导出版面 PDF", str(proposed) + ".pdf", "PDF (*.pdf)", options=options)
            if output and not output.lower().endswith(".pdf"):
                output += ".pdf"
            action = "archive-export-pdf"
        else:
            output, _ = QtWidgets.QFileDialog.getSaveFileName(
                dialog, f"为 {choice.currentText()} 指定新的文件夹名称", str(proposed), options=options)
            action = "archive-export-source-data"
            fields["formats"] = formats
        if output and dialog._request(action, out=output, **fields) is not None:
            self._message(page, "已导出", f"：{output}")

    def _message(self, page: dict[str, Any], verb: str, tail: str) -> None:
        scope = "按版面保存的原图修订" if self.saved.isChecked() else "使用当前匹配来源"
        self.dialog.status.setText(f"{verb} {page['name']} 修订 {page['revision']}（{scope}）{tail}")
