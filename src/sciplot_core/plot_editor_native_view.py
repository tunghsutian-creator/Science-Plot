"""Load the exact native document for the editor's noninteractive view."""

from importlib import import_module
from pathlib import Path
from typing import Any

from PyQt6 import QtCore, QtWidgets

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.veusz_worker.document_edit import loaded_native_document


def open_plot_view(parent: QtWidgets.QMainWindow | None, path: Path, expected_sha: str, *,
                   exact_scalar_grid: bool = False) -> Any:
    if file_sha256(path) != expected_sha:
        raise ValueError("原生图已改变，请读取最新版本。")
    with loaded_native_document(path, exact_scalar_grid=exact_scalar_grid) as document:
        if file_sha256(path) != expected_sha:
            raise ValueError("加载时原生图已改变，请读取最新版本。")
        PlotWindow = import_module("veusz.windows.plotwindow").PlotWindow
        viewer = PlotWindow(document, parent)
    viewer.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    viewer.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
    return viewer
