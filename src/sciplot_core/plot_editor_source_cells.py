"""Physical row/column selection and display for sealed original tables."""

from collections.abc import Callable
from typing import Any

from PyQt6 import QtCore, QtWidgets


def original_window_ranges(text: str, columns: str) -> list[dict[str, int]]:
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


def show_original_window(cells: QtWidgets.QTableWidget, selected: dict[str, Any] | None) -> None:
    cells.setRowCount(0)
    cells.setColumnCount(0)
    if selected is None:
        return
    first, last = selected["column_start"], selected["column_end"]
    rows = selected["rows"]
    cells.setColumnCount(last - first)
    cells.setHorizontalHeaderLabels([str(col) for col in range(first, last)])
    cells.setRowCount(len(rows))
    cells.setVerticalHeaderLabels([str(row["row_index"]) for row in rows])
    for row, values in enumerate(rows):
        for col, value in enumerate(values["cells"]):
            cells.setItem(row, col, QtWidgets.QTableWidgetItem("" if value is None else str(value)))


def block_label(block: dict[str, Any]) -> str:
    interval = block["table_selection"]
    names = "、".join(dict.fromkeys(str(c["sample"]) for c in block["columns"] if c.get("sample")))
    return (f"{names or '未命名区块'} · {block['block_id']} · 原始行 "
            f"[{interval['data_start_row']},{interval['data_end_row']})")


def original_column_choice(parent: QtWidgets.QWidget, block: dict[str, Any], axis: str,
                           value: int | None = None) -> QtWidgets.QComboBox:
    box = QtWidgets.QComboBox(parent)
    box.setAccessibleName(f"{block['block_id']} {axis} 原始列")
    box.addItem("明确选择原始列", None)
    for col in block["columns"]:
        box.addItem(f'{col["index"]} · {col["header"]} ({col["unit"] or "未注明单位"})', col["index"])
    box.setCurrentIndex(max(0, box.findData(value)))
    return box


def rebuild_original_axes(table: QtWidgets.QTableWidget, blocks: QtWidgets.QListWidget,
                          previous: list[tuple[dict[str, Any], QtWidgets.QComboBox, QtWidgets.QComboBox]],
                          changed: Callable[[], None]) -> list[tuple[dict[str, Any], QtWidgets.QComboBox, QtWidgets.QComboBox]]:
    existing = {block["block_id"]: (x.currentData(), y.currentData()) for block, x, y in previous}
    table.setRowCount(0)
    selected = []
    for row, item in enumerate(sorted(blocks.selectedItems(), key=blocks.row)):
        block = item.data(QtCore.Qt.ItemDataRole.UserRole)
        values = existing.get(block["block_id"], (None, None))
        table.insertRow(row)
        table.setItem(row, 0, QtWidgets.QTableWidgetItem(block_label(block)))
        x, y = (original_column_choice(table, block, axis, value) for axis, value in zip(("X", "Y"), values, strict=True))
        for column, box in enumerate((x, y), start=1):
            box.currentIndexChanged.connect(changed)
            table.setCellWidget(row, column, box)
        selected.append((block, x, y))
    return selected

def _table() -> QtWidgets.QTableWidget:
    result = QtWidgets.QTableWidget()
    result.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    return result


def selected_column_pair(x: QtWidgets.QComboBox, y: QtWidgets.QComboBox) -> tuple[int, int] | None:
    x_column, y_column = x.currentData(), y.currentData()
    if x_column is None or y_column is None or x_column == y_column:
        return None
    return x_column, y_column


def sealed_source_address(source: dict[str, Any]) -> dict[str, str]:
    return {key: source[key] for key in ("source_id", "sha256")}


def show_sealed_sources(box: QtWidgets.QComboBox, sources: list[dict[str, Any]], placeholder: str, *,
                        previous: dict[str, Any] | None = None) -> None:
    with QtCore.QSignalBlocker(box):
        box.clear()
        box.addItem(placeholder, None)
        for source in sources:
            box.addItem(f"{source['file_name']} · {source['sha256'][:12]}", source)
        box.setCurrentIndex(max(0, box.findData(previous)))


class OriginalTableSelection:
    """Keep physical windows, candidate blocks and column choices on the same sealed observation."""

    def __init__(self, changed: Callable[[], None]) -> None:
        self.source: dict[str, Any] | None = None
        self.windows_input = QtWidgets.QLineEdit("0:1")
        self.windows_input.setAccessibleName("原始行区间")
        self.windows_input.setPlaceholderText("例如 0:8,32:40；从 0 开始，结束不包含")
        self.columns_input = QtWidgets.QLineEdit()
        self.columns_input.setAccessibleName("原始列区间")
        self.columns_input.setPlaceholderText("如 2:6；留空为前 64 列")
        self.windows = QtWidgets.QComboBox()
        self.windows.setAccessibleName("选择已读取的数据窗口")
        self.cells = _table()
        self.cells.setAccessibleName("物理表格中的原始单元格")
        self.blocks = QtWidgets.QListWidget()
        self.blocks.setAccessibleName("选择原始科学数据块")
        self.blocks.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.axes = _table()
        self.axes.setColumnCount(3)
        self.axes.setHorizontalHeaderLabels(["确切区块", "X 原始列", "Y 原始列"])
        header = self.axes.horizontalHeader()
        assert header is not None
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.axes.setAccessibleName("指定每个区块的坐标列")
        self._rows: list[tuple[dict[str, Any], QtWidgets.QComboBox, QtWidgets.QComboBox]] = []
        self._changed = changed
        self.windows.currentIndexChanged.connect(self.show_window)
        self.blocks.itemSelectionChanged.connect(self.rebuild_axes)

    def clear(self) -> None:
        self.source = None
        self.windows.clear()
        self.show_window()
        self.blocks.clear()
        self.rebuild_axes()

    def window_request(self, catalog: dict[str, Any], source: dict[str, Any],
                       sheet: dict[str, Any], *, rule_id: str | None = None) -> dict[str, Any]:
        request = {**sealed_source_address(source), "sheet": sheet["sheet"], "expected_project_id": catalog["project_id"],
                   "expected_generation": catalog["generation"],
                   "windows": original_window_ranges(self.windows_input.text(), self.columns_input.text())}
        if rule_id is not None:
            request["rule_id"] = rule_id
        return request

    def show_observed(self, observed: dict[str, Any]) -> str:
        self.source = observed
        for index, window in enumerate(observed["windows"]):
            self.windows.addItem(f"原始行 [{window['row_start']}, {window['row_end']})", index)
        for block in observed["blocks"]:
            item = QtWidgets.QListWidgetItem(block_label(block))
            item.setData(QtCore.Qt.ItemDataRole.UserRole, block)
            self.blocks.addItem(item)
        notice = observed.get("block_issue")
        status = f"已读 {len(observed['windows'])} 个原始窗口，发现 {self.blocks.count()} 个候选科学区块。"
        return status + (f" {notice['message']}" if notice else " 请自行选择需要的区块。")

    def show_window(self) -> None:
        index = self.windows.currentData()
        window = self.source["windows"][index] if self.source is not None and index is not None else None
        show_original_window(self.cells, window)

    def rebuild_axes(self) -> None:
        self._rows = rebuild_original_axes(self.axes, self.blocks, self._rows, self._changed)
        self._changed()

    @property
    def block_count(self) -> int:
        return len(self._rows)

    @property
    def single_block(self) -> dict[str, Any] | None:
        return self._rows[0][0] if len(self._rows) == 1 else None

    def figure_blocks(self) -> list[dict[str, Any]]:
        selected = []
        for block, x, y in self._rows:
            pair = selected_column_pair(x, y)
            if pair is None:
                return []
            selected.append({"table_id": block["candidate_id"], "block_id": block["block_id"],
                             "x_column_index": pair[0], "y_column_index": pair[1]})
        return selected

    def replacement_fields(self) -> dict[str, Any] | None:
        if self.source is None or len(self._rows) != 1:
            return None
        block, x, y = self._rows[0]
        pair = selected_column_pair(x, y)
        if pair is None:
            return None
        fields = {"archived_source": sealed_source_address(self.source), "x_column": pair[0], "y_column": pair[1]}
        if (sheet := block["table_selection"]["sheet"]) is not None:
            fields["sheet"] = sheet
        return fields
