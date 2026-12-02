"""Register measured-evidence inspectors in the existing archive window."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PyQt6 import QtWidgets

from sciplot_core.plot_editor_flexural import archive_flexural_action
from sciplot_core.plot_editor_frequency import archive_frequency_action
from sciplot_core.plot_editor_grouped_replicates import archive_grouped_replicates_action
from sciplot_core.plot_editor_relaxation import archive_relaxation_action
from sciplot_core.plot_editor_scalar import archive_scalar_action
from sciplot_core.plot_engine.service import PlotService


def archive_evidence_actions(window: QtWidgets.QMainWindow, plot: Path, status: QtWidgets.QLabel,
                             current: Callable[[], dict[str, Any]], *, service: PlotService,
                             publish: Callable[[dict[str, Any]], str]) -> tuple[Callable[[dict[str, Any]], None], ...]:
    return (
        archive_relaxation_action(window, plot, current, service=service),
        archive_frequency_action(window, plot, current, publish=publish),
        archive_flexural_action(window, plot, status, current, publish=publish),
        archive_grouped_replicates_action(window, plot, current, publish=publish),
        archive_scalar_action(window, plot, current),
    )
