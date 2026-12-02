"""Presentation choices for exact legend guides and retained measurements."""

from typing import Any

from PyQt6 import QtCore, QtWidgets

LEGEND_COLUMNS = "legend.columns"
LEGEND_LOCATION = "legend.location"
LEGEND_ORDER = "legend.order"
SERIES_VISIBLE = "series.visible"
_LEGEND_LOCATIONS = {"top-left": "左上", "top-right": "右上", "bottom-left": "左下",
                     "bottom-right": "右下", "inside-best": "图内自动"}
LEGIBILITY_LABELS = {LEGEND_COLUMNS: "图例列数", LEGEND_LOCATION: "图例位置", LEGEND_ORDER: "图例顺序",
                     SERIES_VISIBLE: "曲线显示状态"}


class LegibilityControls(QtWidgets.QStackedWidget):
    """Typed controls embedded in the existing presentation draft."""

    def __init__(self) -> None:
        super().__init__()
        self.columns = QtWidgets.QSpinBox()
        self.columns.setRange(1, 32)
        self.columns.setAccessibleName("图例列数")
        self.location = QtWidgets.QComboBox()
        self.location.setAccessibleName("图内图例位置")
        for key, label in _LEGEND_LOCATIONS.items():
            self.location.addItem(label, key)
        self.visibility = QtWidgets.QComboBox()
        self.visibility.setAccessibleName("曲线显示状态")
        self.visibility.addItem("显示这条原始曲线", True)
        self.visibility.addItem("在当前图隐藏，保留全部原始观测", False)
        self.order = QtWidgets.QListWidget()
        self.order.setAccessibleName("图例顺序，拖动行可重新排序")
        self.order.setDragDropMode(QtWidgets.QAbstractItemView.DragDropMode.InternalMove)
        self.order.setDefaultDropAction(QtCore.Qt.DropAction.MoveAction)
        self.automatic = QtWidgets.QCheckBox("恢复自动顺序")
        self.automatic.toggled.connect(self.order.setDisabled)
        order_group = QtWidgets.QWidget()
        order_layout = QtWidgets.QVBoxLayout(order_group)
        order_layout.setContentsMargins(0, 0, 0, 0)
        order_layout.addWidget(self.automatic)
        order_layout.addWidget(self.order)
        self._widgets = {LEGEND_COLUMNS: self.columns, LEGEND_LOCATION: self.location,
                         LEGEND_ORDER: order_group, SERIES_VISIBLE: self.visibility}
        for widget in self._widgets.values():
            self.addWidget(widget)

    def configure(self, prop: str, target: dict[str, Any]) -> str:
        self.setCurrentWidget(self._widgets[prop])
        if prop == SERIES_VISIBLE:
            visible = target["series_visibility"]["visible"]
            self.visibility.setCurrentIndex(self.visibility.findData(visible))
            state = "显示" if visible else "隐藏"
            return f"当前：{state}。只改变当前图的显示，仍可查看原始观测、再次显示或查看旧版。"
        legend = target["legend"]
        if prop == LEGEND_COLUMNS:
            self.columns.setValue(legend["columns"])
        elif prop == LEGEND_LOCATION:
            self.location.setCurrentIndex(self.location.findData(legend["location"]))
        else:
            self.order.clear()
            for layer in legend["layers"]:
                state = "" if layer["visible"] else "（当前隐藏）"
                item = QtWidgets.QListWidgetItem(f"{layer['label']} ({layer['id']}){state}")
                item.setData(QtCore.Qt.ItemDataRole.UserRole, layer["id"])
                self.order.addItem(item)
            self.automatic.setChecked(not legend["order"])
            self.order.setDisabled(not legend["order"])
            return "拖动图例项改变完整顺序；保留隐藏曲线的位置，重新显示后仍遵循此顺序。"
        return "只改变当前图的图例。"

    def value(self, prop: str) -> Any:
        if prop == LEGEND_COLUMNS:
            return self.columns.value()
        if prop == LEGEND_LOCATION:
            return self.location.currentData()
        if prop == SERIES_VISIBLE:
            return self.visibility.currentData()
        return [] if self.automatic.isChecked() else [self.order.item(i).data(QtCore.Qt.ItemDataRole.UserRole)
                                                      for i in range(self.order.count())]


def legibility_value_text(prop: str, value: Any) -> str:
    if prop == SERIES_VISIBLE:
        return "显示" if value else "当前图隐藏，原始观测保留"
    if prop == LEGEND_LOCATION:
        return _LEGEND_LOCATIONS[value]
    if prop == LEGEND_ORDER:
        return "、".join(value) if value else "自动顺序"
    return str(value)
