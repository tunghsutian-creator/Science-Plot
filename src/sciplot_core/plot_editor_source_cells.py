"""Physical row/column selection and display for sealed original tables."""

from typing import Any

from PyQt6 import QtWidgets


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
