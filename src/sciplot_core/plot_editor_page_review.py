"""Display the exact native page PDF; delegate approval and delivery to compose."""

from pathlib import Path
from subprocess import SubprocessError
from typing import Any

from PyQt6 import QtCore, QtGui, QtWidgets

from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.panel_assembly.service import compose
from sciplot_core.source_coverage.file_snapshots import stable_file_snapshot


def _pdf_picture(path: str, digest: str) -> QtGui.QPixmap:
    import pymupdf

    data = stable_file_snapshot(Path(path), label="native page review", expected_sha256=digest)["bytes"]
    with pymupdf.open(stream=data, filetype="pdf") as pdf:
        page = pdf[0]
        factor = min(120 / 72, 1440 / max(page.rect.width, page.rect.height))
        pixels = page.get_pixmap(matrix=pymupdf.Matrix(factor, factor), colorspace=pymupdf.csRGB, alpha=False)
        image = QtGui.QImage(pixels.samples, pixels.width, pixels.height, pixels.stride, QtGui.QImage.Format.Format_RGB888)
        return QtGui.QPixmap.fromImage(image)


def review_error(exc: Exception) -> str:
    issues = exc.issues if isinstance(exc, AssemblyError) else ()
    ids = ", ".join(dict.fromkeys(item["panel_id"] for item in issues if item.get("panel_id")))
    return f"{exc}（面板：{ids}）" if ids else str(exc)


def _perform(request: dict[str, Any]) -> dict[str, Any]:
    QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
    try:
        return compose(request)
    finally:
        QtWidgets.QApplication.restoreOverrideCursor()


class _PageReview(QtWidgets.QDialog):
    def __init__(self, parent: QtWidgets.QWidget, ticket: dict[str, Any], request: dict[str, Any],
                 picture: QtGui.QPixmap) -> None:
        super().__init__(parent)
        self.ticket, self.request = ticket, request
        self.receipt: dict[str, Any] | None = None
        self.uncertain = False
        self.setWindowTitle("核对实际印刷版面")
        self.resize(900, 710)
        layout = QtWidgets.QVBoxLayout(self)
        grid = ticket["layout"]
        facts = QtWidgets.QLabel(f"{ticket['name']} · 待保存 r{ticket['revision']} · "
            f"{grid['width_mm']:g} × {grid['height_mm']:g} mm · {len(ticket['panels'])} 个面板\n"
            f"PDF SHA256：{ticket['pdf_sha256']}\n本次可交付：{'、'.join(ticket['files'])}")
        facts.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        facts.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        facts.setWordWrap(True)
        layout.addWidget(facts)
        viewport = QtWidgets.QScrollArea()
        preview = QtWidgets.QLabel()
        preview.setAccessibleName("审稿 PDF 实际显示")
        preview.setPixmap(picture)
        viewport.setWidget(preview)
        viewport.setAlignment(QtCore.Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(viewport, 1)
        self.status = QtWidgets.QLabel()
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.save = buttons.addButton("确认保存", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.deliver = buttons.addButton("确认保存并交付…", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.lookup = buttons.addButton("核对保存状态", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.lookup.hide()
        self.lookup.clicked.connect(lambda: self._send("lookup"))
        self.save.clicked.connect(lambda: self._send("apply"))
        self.deliver.clicked.connect(self._choose_delivery)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _choose_delivery(self) -> None:
        name = Path(self.request["project_file"]).with_suffix("").name + " - " + self.ticket["page_id"]
        proposed = Path(self.request["project_file"]).with_name(name)
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "指定新的稿件交付文件夹", str(proposed),
            options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
        if path:
            self._send("publish" if self.receipt and self.receipt.get("saved") else "apply", out=path)

    def _pending(self) -> None:
        self.uncertain = True
        self.save.setEnabled(False)
        self.deliver.setEnabled(False)
        self.lookup.show()
        self.status.setText(f"保存暂未确认。请先核对，不要重新保存。预审号：{self.ticket['review_id']}")

    def _send(self, mode: str, **fields: str) -> None:
        try:
            result = _perform(self.request | {"mode": mode, **fields})
        except (OSError, ValueError, RuntimeError, SubprocessError) as exc:
            if mode == "apply" and isinstance(exc, AssemblyError) and exc.code == "assembly_archive_save_unconfirmed":
                self._pending()
            else:
                prior = "已保存，未交付" if self.receipt and self.receipt.get("saved") else "操作未完成"
                self.status.setText(f"{prior}：{review_error(exc)}")
            return
        self.receipt = (self.receipt | result) if mode == "publish" and self.receipt else result
        if result.get("saved") or (mode == "publish" and result["status"] == "published"):
            self.uncertain = False
            failure = result.get("delivery_error")
            if failure:
                self.lookup.hide()
                self.save.setEnabled(False)
                self.deliver.setText("交付已保存的审核版…")
                self.deliver.setEnabled(True)
                self.status.setText(f"已保存，尚未交付：{failure['message']}")
            else:
                self.accept()
        elif mode == "lookup":
            self._pending()


def review_page(parent: QtWidgets.QWidget, path: str, project: str, generation: str,
                edit: dict[str, Any], formats: tuple[str, ...]) -> dict[str, Any] | None:
    common = {"project_file": path, "expected_project_id": project}
    ticket = _perform({"action": "archive-review", **common,
                       "expected_generation": generation, "edit": edit, "formats": list(formats)})
    command = {"action": "archive-confirm", **common, "review_id": ticket["review_id"]}
    dialog = None
    try:
        picture = _pdf_picture(ticket["preview_pdf"], ticket["pdf_sha256"])
        dialog = _PageReview(parent, ticket, command, picture)
        dialog.exec()
        if dialog.uncertain:
            return dialog.receipt or {"status": "pending", "saved": False}
        return dialog.receipt
    finally:
        try:
            if dialog is None or (not dialog.uncertain and not (dialog.receipt or {}).get("saved")):
                _perform(command | {"mode": "cancel"})
        finally:
            if dialog is not None:
                dialog.deleteLater()
