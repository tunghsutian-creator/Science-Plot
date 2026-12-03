"""Receive Finder document events in the bundled Qt application process."""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
import subprocess
import sys
from typing import TYPE_CHECKING, Any, cast

from PyQt6.QtCore import QEvent, QTimer, Qt
from PyQt6.QtGui import QFileOpenEvent
from PyQt6.QtWidgets import QApplication, QFileDialog, QInputDialog, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.paths import is_standalone_project

if TYPE_CHECKING:
    from sciplot_core.plot_editor import PlotEditor


class FinderApplication(QApplication):
    """Dispatch both cold and warm file requests, not just launcher arguments."""

    def __init__(
        self, argv: list[str], open_document: Callable[[Path], None], rejected: Callable[[], None],
    ) -> None:
        self._open_document = open_document
        self._rejected = rejected
        self._received_document_event = False
        super().__init__(argv)

    def start(self, arguments: list[str], show_empty: Callable[[], None]) -> None:
        if arguments:
            for argument in arguments:
                self._queue_document(argument)
        else:
            # Avoid flashing the empty state when Finder opens a project promptly.
            QTimer.singleShot(400, lambda: self._show_if_empty(show_empty))

    def _show_if_empty(self, show_empty: Callable[[], None]) -> None:
        if not self._received_document_event:
            show_empty()

    def _queue_document(self, local_path: str) -> None:
        self._received_document_event = True
        QTimer.singleShot(0, lambda: self.open_path(Path(local_path)))

    def open_path(self, path: Path) -> None:
        if is_standalone_project(path):
            self._open_document(path)
        else:
            self._rejected()

    def event(self, event: QEvent | None) -> bool:
        if event is not None and event.type() == QEvent.Type.FileOpen:
            opened = cast(QFileOpenEvent, event)
            url = opened.url()
            self._queue_document(url.toLocalFile() if not url.isEmpty() else opened.file())
            return True
        return super().event(event)


def migrate_saved_plot(
    parent: QWidget, open_document: Callable[[Path, dict[str, Any], str], None],
) -> None:
    """Explicit conversion from the existing no-document window; only open a verified receipt."""
    options = ("旧 .vsz 图", "旧版项目文件夹", "已完成的 Managed 目录或 Store")
    kind, accepted = QInputDialog.getItem(parent, "转换旧绘图项目", "明确选择原来的保存方式", options, editable=False)
    if not accepted:
        return
    if kind == options[0]:
        source, _ = QFileDialog.getOpenFileName(parent, "选择旧版绘图文件", filter="Veusz 图 (*.vsz)")
    else:
        source = QFileDialog.getExistingDirectory(parent, "选择确切的旧项目文件夹")
    if not source:
        return
    raw = Path(source)
    initial = raw.parent / f"{raw.stem}.sciplot"
    destination, _ = QFileDialog.getSaveFileName(
        parent, "另存为可编辑 SciPlot 项目（保留原件）", str(initial), "SciPlot 项目 (*.sciplot)",
    )
    if not destination:
        return
    output = Path(destination)
    if output.suffix != ".sciplot":
        raise ValueError("请选择以 .sciplot 结尾的新文件名，原项目未改动。")
    if kind == options[2]:
        from sciplot_core.project_lifecycle.relocation import export_project_bundle

        receipt = export_project_bundle(raw, output, single_file=True)
    else:
        from sciplot_core.studio_core.legacy_conversion import convert_legacy_plot

        try:
            receipt = convert_legacy_plot(raw, output=output)
        except (RuntimeError, ValueError) as error:
            if getattr(error, "reason_code", None) != "legacy_conversion_unit_required":
                raise
            units = {}
            for axis in ("x", "y"):
                unit, ok = QInputDialog.getText(parent, "补充原始轴单位",
                    f"{axis.upper()} 轴原件单位（已有明确单位可以留空）")
                if not ok:
                    return
                if literal := unit.strip():
                    units[f"{axis}_unit"] = literal
            if not units:
                raise
            receipt = convert_legacy_plot(raw, output=output, **units)
    project = receipt.get("project_file")
    if not project or receipt.get("status") not in {"exported", "already_saved"}:
        raise ValueError("没有取得可打开的单文件保存凭证；原项目未改动。")
    selection = receipt.get("next_step", {}).get("arguments", {})
    plot_id = receipt.get("plot_id") or selection.get("figure_id")
    opened: dict[str, Any] = {"plot_id": plot_id} if plot_id else {}
    warning = {"not_embedded_missing": "原始 VSZ 文件未找到，未装入单文件。",
               "not_embedded_unverified": "原始 VSZ 无法按记录核验，未装入单文件。"}.get(
        (receipt.get("original_vsz") or {}).get("custody"), "")
    open_document(Path(project), opened, f"已确认单文件；原项目保留。{warning}")


def main() -> int:
    """Open a saved figure editor, or show the no-document actions."""
    command = Path(__file__).resolve().parents[2] / "MacOS" / "sciplot"
    dialogs: list[QMessageBox] = []
    windows: dict[Path, PlotEditor] = {}
    empty_window: QWidget | None = None

    def message(title: str, detail: str, icon: QMessageBox.Icon) -> None:
        dialog = QMessageBox()
        dialog.setWindowTitle(title)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(detail)
        dialog.setIcon(icon)
        dialog.setStandardButtons(QMessageBox.StandardButton.Close)
        dialogs.append(dialog)
        dialog.finished.connect(lambda _: dialogs.remove(dialog))
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def rejected() -> None:
        message("无法打开", "请选择本机的 .sciplot 项目文件。", QMessageBox.Icon.Warning)

    def open_document(path: Path, observed: dict[str, Any] | None = None, note: str = "") -> None:
        if observed:
            from sciplot_core.plot_editor_resume import same_current_view

        key = path.absolute()
        existing = windows.get(key)
        if existing is not None:
            if not observed or "revision_token" not in observed:
                existing.refresh_on_reopen()
            elif not same_current_view(existing, observed):
                raise ValueError("此项目已经打开，但不是选中的当前修订。请先处理打开的窗口，再重新查找。")
            else:
                existing.status.setText(f"{note} {existing.status.text()}")
            if existing.isMinimized():
                existing.showNormal()
            existing.raise_()
            existing.activateWindow()
            return
        try:
            from sciplot_core.plot_editor import PlotEditor

            selection = {"figure_id": observed["plot_id"]} if observed else {}
            window = PlotEditor(path, socket_path=None, timeout=600, **selection)
        except EngineError as error:
            if error.reason_code == "path_not_found":
                detail = "找不到项目文件或保存的项目内容。如果文件已移动，请从新位置重新打开。"
            elif error.reason_code == "project_file_access_denied":
                detail = "请检查项目文件的读取权限，以及 SciPlot 是否能使用临时文件夹，再重新打开。"
            elif error.reason_code == "project_file_invalid":
                detail = "请打开有效的 .sciplot 项目文件，不要打开替身或链接。"
            elif error.reason_code == "project_file_figure_unsupported":
                detail = "这个项目的图格式暂不支持在这里查看。"
            else:
                detail = "无法读取这个项目。请检查文件是否存在，以及是否为有效的 .sciplot 项目。"
            message("无法打开", detail, QMessageBox.Icon.Warning)
            return
        except subprocess.SubprocessError:
            message("无法打开", "原生绘图未完成。请重新打开项目。", QMessageBox.Icon.Warning)
            return
        except (ImportError, OSError, ValueError, RuntimeError, KeyError):
            message("无法打开", "无法显示所选项目中已保存的图。", QMessageBox.Icon.Warning)
            return
        if observed is not None:
            if not same_current_view(window, observed):
                window.close()
                window.deleteLater()
                raise ValueError("所选图在打开期间发生变化。没有继续到其他修订，请重新查找。")
            window.status.setText(f"{note} {window.status.text()}")
        windows[key] = window
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        window.destroyed.connect(lambda: windows.pop(key, None))
        window.show()
        if empty_window is not None:
            empty_window.close()
        window.raise_()
        window.activateWindow()

    def open_guide() -> None:
        try:
            subprocess.Popen([str(command), "--welcome"])
        except OSError:
            message("无法打开", "无法启动 AI 连接指南。", QMessageBox.Icon.Warning)

    def choose_document() -> None:
        filename, _ = QFileDialog.getOpenFileName(
            empty_window, "打开 SciPlot 项目", filter="SciPlot 项目 (*.sciplot)",
        )
        if filename:
            app.open_path(Path(filename))

    def choose_saved_work() -> None:
        from sciplot_core.plot_editor_resume import resume_from_data

        if empty_window is None:
            return
        try:
            resume_from_data(empty_window, lambda observed, note: open_document(Path(observed["project_file"]), observed, note))
        except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as error:
            message("未继续绘图", str(error), QMessageBox.Icon.Warning)

    def choose_migration() -> None:
        if empty_window is None:
            return
        try:
            migrate_saved_plot(empty_window, open_document)
        except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as error:
            guidance = ("此旧图可尝试原样只读重画；不会强行转换。"
                        if getattr(error, "reason_code", None) == "legacy_conversion_unsupported"
                        else "原件未改动。若保存结果未确认，请保留原参数并按原请求核对。")
            message("未确认转换", f"{error}\n{guidance}", QMessageBox.Icon.Warning)

    def show_empty() -> None:
        nonlocal empty_window
        empty_window = QWidget()
        empty_window.setWindowTitle("SciPlot")
        layout = QVBoxLayout(empty_window)
        layout.addWidget(QLabel("打开已有项目、从数据找回已存图、转换旧绘图项目，或连接 AI。"))
        open_button = QPushButton("打开 .sciplot 项目…")
        open_button.clicked.connect(choose_document)
        layout.addWidget(open_button)
        saved_button = QPushButton("从数据继续已保存的图…")
        saved_button.clicked.connect(choose_saved_work)
        layout.addWidget(saved_button)
        migrate_button = QPushButton("转换旧绘图项目…")
        migrate_button.clicked.connect(choose_migration)
        layout.addWidget(migrate_button)
        connect_button = QPushButton("连接 AI")
        connect_button.clicked.connect(open_guide)
        layout.addWidget(connect_button)
        empty_window.show()
        empty_window.raise_()
        empty_window.activateWindow()

    # Positional filenames belong to this launcher, not to Qt's own flags.
    app = FinderApplication(sys.argv[:1], open_document, rejected)
    app.start(sys.argv[1:], show_empty)
    return app.exec()


if __name__ == "__main__":
    if sys.argv[1:] == ["--verify-bundled-entrypoint"]:
        import PyQt6.QtCore

        # The compiled launcher reached the real packaged Finder module and
        # imported the actual Qt runtime. Do not create a window or register UI.
        print(json.dumps({"kind": "sciplot_bundled_finder_entrypoint", "finder": str(Path(__file__).resolve()),
                          "python": str(Path(sys.executable).resolve()),
                          "qt_core": str(Path(PyQt6.QtCore.__file__).resolve())}))
        raise SystemExit(0)
    raise SystemExit(main())
