"""Use one existing archive window as a workbench for exact original measurements."""

from collections.abc import Callable
from pathlib import Path
from subprocess import SubprocessError
from typing import Any

from PyQt6 import QtCore, QtWidgets

from sciplot_core.plot_editor_source_review import (
    SavePending, _RULES, append_original_figure, capture_originals, review_shared_source,
)
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.project_file_sources import inspect_project_file_sources

_ROLE = QtCore.Qt.ItemDataRole.UserRole
_ERRORS = (ValueError, OSError, RuntimeError, SubprocessError, KeyError)


def _text(text: str = "") -> QtWidgets.QLabel:
    label = QtWidgets.QLabel(text)
    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _table() -> QtWidgets.QTableWidget:
    result = QtWidgets.QTableWidget()
    result.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    return result


def _button(text: str, click: Callable[[], None]) -> QtWidgets.QPushButton:
    widget = QtWidgets.QPushButton(text)
    widget.setAutoDefault(False)
    widget.clicked.connect(click)
    return widget


def _window_ranges(text: str, columns: str) -> list[dict[str, int]]:
    try:
        ranges = [tuple(map(int, window.split(":"))) for window in text.replace("，", ",").split(",")]
        if not 1 <= len(ranges) <= 3 or any(len(pair) != 2 for pair in ranges):
            raise ValueError
    except ValueError as error:
        raise ValueError("输入 1 至 3 个半开行区间，如 0:8,32:40。") from error
    selected = {}
    if columns.strip():
        try:
            start, end = map(int, columns.split(":"))
        except ValueError as error:
            raise ValueError("列范围用一个半开区间，如 2:6。留空读取前 64 列。") from error
        selected = {"column_start": start, "column_end": end}
    return [{"row_start": start, "row_end": end, **selected} for start, end in ranges]


class SourceWorkbench(QtWidgets.QDialog):
    """Each scientific or physical selection is scoped to one verified version."""

    def __init__(self, parent: QtWidgets.QWidget, path: Path, project_id: str, pending: SavePending, service: PlotService) -> None:
        super().__init__(parent)
        self.setWindowTitle("项目原始数据")
        self.resize(865, 765)
        self._path, self._project_id, self._pending = path, project_id, pending
        self._service = service
        self.receipt: dict[str, Any] | None = None
        self.capture_receipt: dict[str, Any] | None = None
        self.catalog: dict[str, Any] = {}
        self._selection: dict[str, Any] | None = None
        self._windows: list[dict[str, Any]] = []
        self._selection_rows: list[tuple[dict[str, Any], QtWidgets.QComboBox, QtWidgets.QComboBox]] = []
        layout = QtWidgets.QVBoxLayout(self)
        authority = QtWidgets.QFormLayout()
        self.sources = QtWidgets.QComboBox()
        self.sources.setAccessibleName("项目中封存的原件版本")
        self.sheets = QtWidgets.QComboBox()
        self.sheets.setAccessibleName("确切原始页签")
        self.identity = _text("选择已完整封存的原件版本。")
        self.identity.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        authority.addRow("原件版本", self.sources)
        authority.addRow("确切原件", self.identity)
        authority.addRow("原始页签", self.sheets)
        layout.addLayout(authority)
        buttons = QtWidgets.QHBoxLayout()
        self.capture = _button("封存完整原件…", self._capture)
        self.usage = _button("查看这版本在哪些图中使用…", self._usage)
        self.reload = _button("读取最新版本", self._reload)
        for item in (self.capture, self.usage, self.reload):
            buttons.addWidget(item)
        layout.addLayout(buttons)

        self.windows_input = QtWidgets.QLineEdit("0:1")
        self.windows_input.setAccessibleName("原始行区间")
        self.windows_input.setPlaceholderText("例如 0:8,32:40；从 0 开始，结束不包含")
        self.columns_input = QtWidgets.QLineEdit()
        self.columns_input.setAccessibleName("原始列区间")
        self.columns_input.setPlaceholderText("如 2:6；留空为前 64 列")
        self.windows_box = QtWidgets.QComboBox()
        self.windows_box.setAccessibleName("选择已读取的数据窗口")
        self.cells = _table()
        self.cells.setAccessibleName("物理表格中的原始单元格")
        self.read = _button("读取 1–3 个窗口", self._window_read)
        self.blocks = QtWidgets.QListWidget()
        self.blocks.setAccessibleName("选择原始科学数据块")
        self.blocks.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.rule = QtWidgets.QComboBox()
        self.rule.setAccessibleName("科学绘图规则")
        self.rule.addItem("明确选择科学规则", None)
        for rule, caption in _RULES.items():
            self.rule.addItem(caption, rule)
        self.spectrum = QtWidgets.QComboBox()
        self.spectrum.setAccessibleName("FTIR 纵轴角色")
        for caption, item in (("明确选择纵轴角色", None), ("吸光度", "absorbance"), ("透过率", "transmittance")):
            self.spectrum.addItem(caption, item)
        self.axes = _table()
        self.axes.setColumnCount(3)
        self.axes.setHorizontalHeaderLabels(["确切区块", "X 原始列", "Y 原始列"])
        for column in range(3):
            self.axes.horizontalHeader().setSectionResizeMode(column, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.axes.setAccessibleName("指定每个区块的坐标列")
        self.feedback = _text()
        self.feedback.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self.add = _button("核对所选数据并保存新图…", self._append)
        self._add_tabs(layout)
        layout.addWidget(self.feedback)
        footer = QtWidgets.QHBoxLayout()
        footer.addWidget(_button("返回当前图", self.reject))
        footer.addWidget(self.add)
        layout.addLayout(footer)
        self.sources.currentIndexChanged.connect(self._source)
        self.sheets.currentIndexChanged.connect(self._clear_table)
        self.windows_box.currentIndexChanged.connect(self._show_window)
        self.blocks.itemSelectionChanged.connect(self._build_axes)
        self.rule.currentIndexChanged.connect(self._enable_selection)
        self.spectrum.currentIndexChanged.connect(self._enable_selection)
        self._reload()

    def _add_tabs(self, layout: QtWidgets.QVBoxLayout) -> None:
        tabs = QtWidgets.QTabWidget()
        layout.addWidget(tabs, 1)
        physical = QtWidgets.QWidget()
        controls = QtWidgets.QHBoxLayout()
        controls.addWidget(_text("原始行范围（从 0 开始，不含结束）"))
        controls.addWidget(self.windows_input)
        controls.addWidget(_text("原始列范围"))
        controls.addWidget(self.columns_input)
        controls.addWidget(self.read)
        read_layout = QtWidgets.QVBoxLayout(physical)
        read_layout.addLayout(controls)
        read_layout.addWidget(self.windows_box)
        read_layout.addWidget(self.cells, 1)
        tabs.addTab(physical, "原始单元格")
        science = QtWidgets.QWidget()
        scientific_layout = QtWidgets.QVBoxLayout(science)
        scientific_layout.addWidget(_text("先读取该页签的原始窗口，再多选要使用的区块、科学规则和原始坐标列。"))
        scientific_layout.addWidget(self.blocks, 1)
        rules = QtWidgets.QHBoxLayout()
        rules.addWidget(self.rule)
        rules.addWidget(self.spectrum)
        scientific_layout.addLayout(rules)
        scientific_layout.addWidget(self.axes, 1)
        tabs.addTab(science, "从选区出图")
        correction = QtWidgets.QWidget()
        correction_layout = QtWidgets.QVBoxLayout(correction)
        correction_layout.addWidget(_text("选择上方当前使用的原件版本。先查看影响范围，再选择要换入的封存版本或新原件。"))
        self.correction_source = QtWidgets.QComboBox()
        self.correction_source.setAccessibleName("换入的封存原件版本")
        form = QtWidgets.QFormLayout()
        form.addRow("换入版本", self.correction_source)
        correction_layout.addLayout(form)
        self.review_sealed = _button("逐图核对封存原件更正…", self._review_sealed)
        self.review_host = _button("选择新原件并逐图核对…", self._review_host)
        correction_layout.addWidget(self.review_sealed)
        correction_layout.addWidget(self.review_host)
        correction_layout.addStretch()
        self.correction_source.currentIndexChanged.connect(self._enable_correction)
        tabs.addTab(correction, "更正共享原件")
        self.tabs = tabs

    def _observed(self, query: dict[str, Any], *, latest: bool = False) -> dict[str, Any]:
        result = inspect_project_file_sources(self._path, query)
        if result["project_id"] != self._project_id:
            raise ValueError("同一路径已换成别的项目。请关闭此窗口后重新打开项目。")
        if not latest and result["generation"] != self.catalog["generation"]:
            raise ValueError("项目已被其他操作更新。请读取最新版本并重新选择。")
        return result

    def _reload(self) -> None:
        previous = self.sources.currentData()
        self.catalog = {}
        self.sources.clear()
        self.capture.setEnabled(False)
        try:
            self.catalog = self._observed({}, latest=True)
        except _ERRORS as error:
            self.feedback.setText(str(error))
            return
        with QtCore.QSignalBlocker(self.sources):
            self.sources.addItem("选择确切封存原件", None)
            for source in self.catalog["sources"]:
                self.sources.addItem(f"{source['file_name']} · {source['sha256'][:12]}", source)
            self.sources.setCurrentIndex(max(0, self.sources.findData(previous)))
        self.capture.setEnabled(True)
        self._source()

    def _source(self) -> None:
        source = self.sources.currentData()
        with QtCore.QSignalBlocker(self.correction_source):
            self.correction_source.clear()
            self.correction_source.addItem("明确选择要换入的封存原件", None)
            if source:
                for other in self.catalog["sources"]:
                    if source["sha256"] != other["sha256"]:
                        self.correction_source.addItem(f"{other['file_name']} · {other['sha256'][:12]}", other)
        self._enable_correction()
        self.usage.setEnabled(source is not None)
        with QtCore.QSignalBlocker(self.sheets):
            self.sheets.clear()
            self.sheets.addItem("明确选择原始页签", None)
        self._clear_table()
        if source is None:
            self.identity.setText("选择封存版本。整本保存和对外导出是两次独立选择。")
            self.feedback.setText("项目中还没有封存的原件。" if not self.catalog.get("sources") else "")
            return
        self.identity.setText(f"{source['file_name']} · {source['source_id']}\nSHA-256：{source['sha256']}")
        try:
            observed = self._observed(self._address(source))
        except _ERRORS as error:
            self.feedback.setText(str(error))
            return
        for table in observed["tables"]:
            self.sheets.addItem(table["sheet"] or "原始文本表（无页签）", table)
        self.feedback.setText("请选择原始页签，再读取选定的物理行。")

    @staticmethod
    def _address(source: dict[str, Any]) -> dict[str, str]:
        return {key: source[key] for key in ("source_id", "sha256")}

    def _clear_table(self) -> None:
        self._selection = None
        self._windows = []
        self.windows_box.clear()
        self._show_window()
        self.blocks.clear()
        self._build_axes()
        self.read.setEnabled(self.sheets.currentData() is not None)

    def _window_read(self) -> None:
        source, sheet = self.sources.currentData(), self.sheets.currentData()
        self._clear_table()
        try:
            address = {key: self.catalog[key] for key in ("project_id", "generation")}
            observed = self._observed({**self._address(source), "sheet": sheet["sheet"],
                **{f"expected_{key}": value for key, value in address.items()},
                "windows": _window_ranges(self.windows_input.text(), self.columns_input.text())})
        except _ERRORS as error:
            self.feedback.setText(str(error))
            return
        self._selection = observed
        self._windows = observed["windows"]
        for idx, window in enumerate(self._windows):
            self.windows_box.addItem(f"原始行 [{window['row_start']}, {window['row_end']})", idx)
        for block in observed["blocks"]:
            item = QtWidgets.QListWidgetItem(self._block_name(block))
            item.setData(_ROLE, block)
            self.blocks.addItem(item)
        notice = observed.get("block_issue")
        status = f"已读 {len(self._windows)} 个原始窗口，发现 {self.blocks.count()} 个候选科学区块。"
        self.feedback.setText(status + (f" {notice['message']}" if notice else " 请自行选择需要的区块。"))

    def _show_window(self) -> None:
        index = self.windows_box.currentData()
        self.cells.setRowCount(0)
        self.cells.setColumnCount(0)
        if index is None:
            return
        selected = self._windows[index]
        first, last = selected["column_start"], selected["column_end"]
        rows = selected["rows"]
        self.cells.setColumnCount(last - first)
        self.cells.setHorizontalHeaderLabels([str(col) for col in range(first, last)])
        self.cells.setRowCount(len(rows))
        self.cells.setVerticalHeaderLabels([str(row["row_index"]) for row in rows])
        for row, values in enumerate(rows):
            for col, value in enumerate(values["cells"]):
                self.cells.setItem(row, col, QtWidgets.QTableWidgetItem("" if value is None else str(value)))

    @staticmethod
    def _block_name(block: dict[str, Any]) -> str:
        interval = block["table_selection"]
        names = "、".join(dict.fromkeys(str(c["sample"]) for c in block["columns"] if c.get("sample")))
        return (f"{names or '未命名区块'} · {block['block_id']} · 原始行 "
                f"[{interval['data_start_row']},{interval['data_end_row']})")

    def _build_axes(self) -> None:
        existing = {r["block_id"]: (x.currentData(), y.currentData()) for r, x, y in self._selection_rows}
        self.axes.setRowCount(0)
        self._selection_rows = []
        for row, item in enumerate(sorted(self.blocks.selectedItems(), key=self.blocks.row)):
            block = item.data(_ROLE)
            values = existing.get(block["block_id"], (None, None))
            self.axes.insertRow(row)
            self.axes.setItem(row, 0, QtWidgets.QTableWidgetItem(self._block_name(block)))
            choices = []
            for number, (axis, value) in enumerate(zip(("X", "Y"), values, strict=True), start=1):
                box = QtWidgets.QComboBox()
                box.setAccessibleName(f"{block['block_id']} {axis} 原始列")
                box.addItem("明确选择原始列", None)
                for col in block["columns"]:
                    box.addItem(f'{col["index"]} · {col["header"]} ({col["unit"] or "未注明单位"})', col["index"])
                box.setCurrentIndex(max(0, box.findData(value)))
                box.currentIndexChanged.connect(self._enable_selection)
                choices.append(box)
                self.axes.setCellWidget(row, number, box)
            self._selection_rows.append((block, *choices))
        self._enable_selection()

    def _enable_selection(self) -> None:
        rule = self.rule.currentData()
        self.spectrum.setEnabled(rule == "ftir_spectrum")
        self.add.setEnabled(bool(self._selection_rows and rule
            and (rule != "ftir_spectrum" or self.spectrum.currentData())
            and all(x.currentData() is not None and y.currentData() is not None and x.currentData() != y.currentData()
                    for _block, x, y in self._selection_rows)))

    def _capture(self) -> None:
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "选择要完整封存的原件", str(self._path.parent),
                                                        "原始数据 (*.csv *.tsv *.xlsx)")
        if not paths:
            return
        try:
            receipt, result = capture_originals(self, self._path, self.catalog, paths, self._pending)
        except _ERRORS as error:
            self.feedback.setText(f"未封存：{error}")
            return
        if not result:  # The parent owns read-only confirmation of the original key.
            self.capture_receipt = None
            self.reject()
        else:
            if receipt is not None:
                self.capture_receipt = receipt
                self._reload()
            self.feedback.setText(result)

    def _usage(self) -> None:
        source = self.sources.currentData()
        try:
            observed = self._observed({**self._address(source), "usage": True})
        except _ERRORS as error:
            self.feedback.setText(str(error))
            return
        rows = []
        for use in observed["uses"]:
            samples = "、".join(str(curve["label"]) for curve in use["curves"])
            rows.append(f"{use['figure_id']} r{use['revision_token']['revision']} · 当前图 · {use['rule_id']} · {samples}")
        for use in observed["page_bindings"]:
            rows.append(f"版面 {use['page_name']} · {use['panel_id']} · "
                        + ("当前修订" if use["status"] == "current" else "历史修订"))
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Icon.Information, "此原件版本在项目中的使用",
            "\n".join(rows) or "当前图与现有版面都未绑定该版本；旧图的历史修订可在「历史」查看。", QtWidgets.QMessageBox.StandardButton.Close, self)
        box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        box.exec()
        box.deleteLater()

    def _enable_correction(self) -> None:
        eligible = self.sources.currentData() is not None and bool(self.catalog)
        self.review_sealed.setEnabled(eligible and self.correction_source.currentData() is not None)
        self.review_host.setEnabled(eligible)

    def _review_sealed(self) -> None:
        self._correct({"archived_source": self._address(self.correction_source.currentData())})

    def _review_host(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "选择用于修正的新原件", str(self._path.parent),
                                                       "原始数据 (*.csv *.tsv *.xlsx)")
        if path:
            self._correct({"source": path})

    def _correct(self, replacement: dict[str, Any]) -> None:
        source = self.sources.currentData()
        if source is None:
            return
        try:
            self.receipt, message = review_shared_source(self, self._service, self._path, self.catalog,
                                                          self._address(source), replacement, self._pending)
        except _ERRORS as error:
            self.feedback.setText(f"未保存更正：{error}")
            return
        if self.receipt is not None:
            self.accept()
        elif not message:
            self.capture_receipt = None
            self.reject()
        else:
            self.feedback.setText(message)

    def _append(self) -> None:
        assert self._selection is not None
        blocks = [{"table_id": block["candidate_id"], "block_id": block["block_id"],
                   "x_column_index": x.currentData(), "y_column_index": y.currentData()}
                  for block, x, y in self._selection_rows]
        try:
            self.receipt, message = append_original_figure(self, self._path, self.catalog, self._selection,
                                        self.rule.currentData(), self.spectrum.currentData(), blocks, self._pending)
        except _ERRORS as error:
            self.feedback.setText(f"未保存图：{error}")
            return
        if self.receipt is not None:
            self.accept()
        elif not message:
            self.capture_receipt = None
            self.reject()
        else:
            self.feedback.setText(message)


def source_workbench_button(parent: QtWidgets.QWidget, path: Path, status: QtWidgets.QLabel,
                            available: Callable[[], str | None], saved: Callable[[dict[str, Any]], None],
                            pending: SavePending, service: PlotService, refresh: Callable[[], None]) -> QtWidgets.QPushButton:
    def start() -> None:
        project = available()
        if project is None:
            status.setText("请先处理当前草稿或待确认的保存，再打开原始数据。")
            return
        dialog = SourceWorkbench(parent, path, project, pending, service)
        try:
            dialog.exec()
            receipt = dialog.receipt or dialog.capture_receipt
            if receipt is not None:
                saved(receipt)
            else:
                refresh()
        finally:
            dialog.deleteLater()
    return _button("项目原始数据…", start)
