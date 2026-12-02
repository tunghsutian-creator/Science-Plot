"""Inspect the measured witnesses of the chosen native flexural figure."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PyQt6 import QtCore, QtWidgets

from sciplot_core.archive_plot_view import ArchiveNativeView
from sciplot_core.project_lifecycle.attached_repository import AttachedProjectRepository

_ERRORS = (OSError, ValueError, RuntimeError, KeyError)


class FlexuralFigureEvidence(QtWidgets.QDialog):
    """The current main editor shows the native figure; this only shows its sealed facts."""

    def __init__(self, parent: QtWidgets.QWidget, title: str, evidence: str,
                 publish: Callable[[], str] | None) -> None:
        super().__init__(parent)
        self.resize(700, 450)
        self.setWindowTitle(title)
        layout = QtWidgets.QVBoxLayout(self)
        self.details = QtWidgets.QPlainTextEdit(evidence)
        self.details.setAccessibleName("当前图的弯曲实测原件、量与缺测")
        self.details.setReadOnly(True)
        layout.addWidget(self.details, 1)
        self.notice = QtWidgets.QLabel()
        self.notice.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self.export = QtWidgets.QPushButton("交付本图 PDF 和源数据…")
        if publish is not None:
            buttons.addButton(self.export, QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
            self.export.clicked.connect(lambda: self.notice.setText(publish()))
        else:
            self.export.hide()
        layout.addWidget(buttons)


def archive_flexural_action(window: QtWidgets.QMainWindow, path: Path, status: QtWidgets.QLabel,
                            current: Callable[[], dict[str, Any]], *,
                            publish: Callable[[dict[str, Any]], str]) -> Callable[[dict[str, Any]], None]:
    menu = window.menuBar().addMenu("弯曲试验")
    action = menu.addAction("核对当前图的实测依据…")
    menu.menuAction().setVisible(False)

    def show() -> None:
        selected = current()
        view = selected.get("native_export_view")
        if not isinstance(view, ArchiveNativeView) or not selected.get("flexural_source_role"):
            return

        def require_current() -> None:
            if current().get("native_export_view") is not view:
                raise ValueError("原选定图已切换；请重新打开实测依据。")
            view.require_current_observation(path, selected["project_id"], selected["revision_token"])

        def export() -> str:
            try:
                require_current()
            except _ERRORS as exc:
                return f"未导出：{exc}"
            return publish(selected)

        try:
            from sciplot_core.panel_assembly.archive_flexural_rows import read_flexural_evidence

            require_current()
            owner = AttachedProjectRepository(view.owner.attachment, logical_members=True)
            evidence = read_flexural_evidence(view.session, owner, view.document)
            require_current()
            details = _render(evidence)
        except _ERRORS as exc:
            status.setText(f"未读到已保存的弯曲试验证据：{exc}")
            return
        dialog = FlexuralFigureEvidence(window, f"当前图的弯曲实测依据 · r{selected['revision']}", details,
                                       export if selected.get("supports_figure_source_data") else None)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    action.triggered.connect(show)
    return lambda summary: menu.menuAction().setVisible(bool(summary.get("flexural_source_role")))


def _column(column: dict[str, Any]) -> str:
    return f"{column['header']} · 原始列 {column['column_index']} · {column['unit']}"


def _render(evidence: dict[str, Any]) -> str:
    lines = ["已保存的原件与选定物理行、列；行列编号从 0 开始。"]
    for group in evidence["groups"]:
        rows = group["rows"]
        lines.extend(("", f"{group['sample']} · {group['file_name']}", f"原件 SHA-256：{group['source_sha256']}"))
        if evidence["role"] == "representative":
            lines.extend((f"{group['sheet']}：已提供的代表性曲线，不是各试样曲线或平均曲线。",
                          _column(group["x_column"]), _column(group["y_column"])))
            missing = [str(row["row_index"]) for row in rows if row["x"] is None or row["y"] is None]
            lines.append(f"源行 {len(rows)}；缺测行：{', '.join(missing) or '无'}。缺测处不连线。")
        else:
            measured = group["summary"]
            unit = group["strength_column"]["unit"]
            lines.extend((f"{group['sheet']}：各试样实际测得的弯曲强度。",
                          _column(group["strength_column"]),
                          f"有效 n={measured['n']}；总数 {len(rows)}；排除 {measured['excluded_count']}。",
                          f"中位数 {measured['median']} {unit}"))
            if measured["box_visible"]:
                lines.append(f"Q1 / Q3：{measured['q1']} / {measured['q3']} {unit}")
            lines.extend(f"  原始行 {row['row_index']} · {row['specimen']}："
                         + ("缺测（未计入）" if row["strength"] is None else f"{row['strength']} {unit}")
                         for row in rows)
    return "\n".join(lines)
