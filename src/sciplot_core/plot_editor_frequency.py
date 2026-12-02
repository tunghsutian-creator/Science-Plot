"""Inspect the saved point evidence and terminal report of a frequency figure."""

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PyQt6 import QtCore, QtWidgets

if TYPE_CHECKING:
    from sciplot_core.plot_engine.service import PlotService

_PAGE = 20
_ERRORS = (OSError, ValueError, RuntimeError, KeyError)


class FrequencyInspector(QtWidgets.QDialog):
    """Read and publish the figure already selected in the existing native editor."""

    def __init__(self, parent: QtWidgets.QWidget, path: Path, summary: dict[str, Any], service: "PlotService",
                 publish: Callable[[], str] | None) -> None:
        super().__init__(parent)
        self.path, self.summary, self.service = path, summary, service
        self.targets = _frequency_targets(summary)
        self.report_targets = summary.get("frequency_terminal_report", {}).get("targets", {})
        self._selector = {"expected_project_id": summary["project_id"],
                          "expected_revision": summary["revision_token"].to_payload()}
        self._page: dict[str, Any] | None = None
        self._start, self._count = 0, 0
        self.setWindowTitle(f"频率扫描：贡献证据 · r{summary['revision']}")
        self.resize(740, 640)
        layout = QtWidgets.QVBoxLayout(self)
        self.condition = QtWidgets.QComboBox()
        self.condition.setAccessibleName("原始频扫条件")
        for target, item in self.targets.items():
            self.condition.addItem(item["label"] or str(item.get("sample") or target), target)
        form = QtWidgets.QFormLayout()
        form.addRow("测量条件 / 曲线", self.condition)
        self.points = QtWidgets.QComboBox()
        self.points.setAccessibleName("实际测得的角频率")
        form.addRow("本页角频率", self.points)
        layout.addLayout(form)

        paging = QtWidgets.QHBoxLayout()
        self.previous, self.next = QtWidgets.QPushButton("上一页"), QtWidgets.QPushButton("下一页")
        self.page_label = QtWidgets.QLabel()
        self.previous.clicked.connect(lambda: self._read_page(max(0, self._start - _PAGE)))
        self.next.clicked.connect(lambda: self._read_page(self._start + _PAGE))
        paging.addWidget(self.previous)
        paging.addWidget(self.next)
        paging.addWidget(self.page_label, 1)
        layout.addLayout(paging)

        self.details = QtWidgets.QPlainTextEdit()
        self.details.setAccessibleName("所选实测点、参与计算的原件和物理行列")
        self.details.setReadOnly(True)
        layout.addWidget(self.details, 1)
        self.terminal = QtWidgets.QPushButton("最低实测频率 G′ 报告…")
        self.terminal.clicked.connect(self._terminal)
        self.endpoint = QtWidgets.QPlainTextEdit()
        self.endpoint.setAccessibleName("最低实测频率及其封存贡献；不是零频平台")
        self.endpoint.setReadOnly(True)
        self.endpoint.hide()
        layout.addWidget(self.terminal)
        layout.addWidget(self.endpoint, 1)

        controls = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        controls.rejected.connect(self.reject)
        self.export = QtWidgets.QPushButton("交付本图 PDF 和源数据…")
        if publish is not None:
            controls.addButton(self.export, QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
            def publish_current() -> None:
                if notice := publish():
                    self.notice.setText(notice)

            self.export.clicked.connect(publish_current)
        else:
            self.export.hide()
        layout.addWidget(controls)
        self.notice = QtWidgets.QLabel()
        self.notice.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)

        self.condition.currentIndexChanged.connect(self._condition_changed)
        self.points.currentIndexChanged.connect(self._show_point)
        self._condition_changed()

    def _open(self, scope: str, **extra: Any) -> dict[str, Any]:
        result = self.service.open(self.path, self.summary["plot_id"], description={
            "scope": scope, "target": self.condition.currentData(), **self._selector, **extra,
        })
        if result["current_revision"] != self._selector["expected_revision"]:
            raise ValueError("当前图已经更新；请回到编辑器重新读取。")
        return result

    def _condition_changed(self) -> None:
        self.endpoint.clear()
        self.endpoint.hide()
        self.terminal.setEnabled(self.condition.currentData() in self.report_targets)
        try:
            self._count = self._open("curve_trace")["point_count"]
        except _ERRORS as exc:
            self._count = 0
            self._read_page(0)
            self.details.setPlainText(f"未读到封存贡献：{exc}")
        else:
            self._read_page(0)

    def _read_page(self, start: int) -> None:
        self._page, self._start = None, start
        self.points.clear()
        self.details.clear()
        stop = min(start + _PAGE, self._count)
        self.previous.setEnabled(start > 0)
        self.next.setEnabled(stop < self._count)
        self.page_label.setText(f"点 {start + 1}–{stop} / {self._count}" if stop > start else "无实测点")
        if stop <= start:
            return
        try:
            page = self._open("curve_trace", point_start=start, point_end=stop)
            self._page = page
            unit = _units(page)[0]
            for point in page["points"]:
                self.points.addItem(f"{_number(point['mapped']['x'])} {unit} · 点 {point['point_index'] + 1}", point)
        except _ERRORS as exc:
            self.details.setPlainText(f"未读到所选测量页：{exc}")

    def _show_point(self) -> None:
        point, page = self.points.currentData(), self._page
        if point is None or page is None:
            return
        x_unit, y_unit = _units(page)
        x, y = point["mapped"]["x"], point["mapped"]["y"]
        metric = page["frequency_sweep"]["metric"]
        lines = [f"{metric} · ω = {_number(x)} {x_unit} · y = {_number(y)} {y_unit}",
                 f"实际贡献数 n = {point['contributor_count']}；原始物理行列从 0 计。"]
        lines.extend(_origin_lines(point["contributors"]))
        self.details.setPlainText("\n".join(lines))

    def _terminal(self) -> None:
        self.endpoint.show()
        try:
            result = self._open("frequency_terminal")
            point = result["endpoint"]
            if point is None:
                self.endpoint.setPlainText("没有经核实的有限实测终点。")
                return
            lines = [f"最低有限实测 ω = {point['x']:g} {point['x_unit']}：G′ = {point['y']:g} {point['y_unit']}",
                     f"实际贡献数 n = {point['n']}；这不是零频平台或外推值。"]
            lines.extend(_origin_lines(point["members"]))
            self.endpoint.setPlainText("\n".join(lines))
        except _ERRORS as exc:
            self.endpoint.setPlainText(f"未读到最低实测频率报告：{exc}")


def _number(value: float | None) -> str:
    return "缺测" if value is None else str(value)


def _units(trace: dict[str, Any]) -> tuple[str, str]:
    mapped = trace["coordinates"]
    return mapped["x"]["mapped"]["unit"], mapped["y"]["mapped"]["unit"]


def _origin_lines(members: list[dict[str, Any]]) -> list[str]:
    lines = []
    for member in members:
        sheet = member["table_selection"]["sheet"] or "原始文本表"
        included = "参与" if member["contributes"] else "未计入"
        lines.extend((
            f"{included} · {member['file_name']} / {sheet} · {member['table_id']}"
            f" / {member['block_id']} · 原始行 {member['row_index']}",
            f"{member['operation']}＝{_number(member['value'])} {member['unit']} · SHA-256 {member['sha256']}",
        ))
        lines.extend(f"  {name} · 原始列 {leaf['column_index']} {leaf['column_label']} · {_number(leaf['value'])} {leaf['unit']}"
                     for name, leaf in member["inputs"].items())
    return lines


def _frequency_targets(summary: dict[str, Any]) -> dict[str, Any]:
    return {key: item for key, item in summary.get("curve_trace_targets", {}).items() if item.get("frequency_sweep")}


def archive_frequency_action(window: QtWidgets.QMainWindow, path: Path, current: Callable[[], dict[str, Any]], *,
                             service: "PlotService", publish: Callable[[dict[str, Any]], str]) -> Callable[[dict[str, Any]], None]:
    menu = window.menuBar().addMenu("频率扫描")
    action = menu.addAction("实测贡献与报告…")
    menu.menuAction().setVisible(False)

    def open_inspector() -> None:
        selected = current()
        if _frequency_targets(selected):
            dialog = FrequencyInspector(window, path, selected, service,
                                        (lambda: publish(selected)) if selected.get("supports_figure_source_data") else None)
            try:
                dialog.exec()
            finally:
                dialog.deleteLater()

    action.triggered.connect(open_inspector)
    return lambda summary: menu.menuAction().setVisible(bool(_frequency_targets(summary)))
