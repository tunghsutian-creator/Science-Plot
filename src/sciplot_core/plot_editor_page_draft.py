"""Stage typed amendments to one paper page; only the native compose review can save them."""

import math
from collections.abc import Callable
from pathlib import Path
from subprocess import SubprocessError
from typing import Any
from uuid import uuid4

from PIL.Image import DecompressionBombError
from PyQt6 import QtCore, QtWidgets

from sciplot_core.panel_assembly.archive_assets import MAX_ASSET_BYTES, image_dimensions, supports_archive_asset_crop
from sciplot_core.plot_editor_page_review import review_error, review_page
from sciplot_core.source_coverage.file_snapshots import stable_file_snapshot

_FIELDS = ("row_span", "column_span")
_BOUNDS = ("左边", "上边", "右边", "下边")
_OK = QtWidgets.QDialogButtonBox.StandardButton.Ok


def page_entry_form(parent: QtWidgets.QWidget, title: str, fields: list[tuple[str, QtWidgets.QWidget]], *,
                    accept: QtWidgets.QDialogButtonBox.StandardButton =
                    QtWidgets.QDialogButtonBox.StandardButton.Save) -> bool:
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle(title)
    form = QtWidgets.QFormLayout(dialog)
    for label, field in fields:
        field.setAccessibleName(label)
        form.addRow(label, field)
    buttons = QtWidgets.QDialogButtonBox(accept | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    saved = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
    dialog.deleteLater()
    return saved


def _number(value: float, minimum: float, maximum: float, *, decimals: int = 3) -> QtWidgets.QDoubleSpinBox:
    control = QtWidgets.QDoubleSpinBox()
    control.setDecimals(decimals)
    control.setRange(minimum, maximum)
    control.setValue(value)
    return control


def _count(value: int) -> QtWidgets.QSpinBox:
    control = QtWidgets.QSpinBox()
    control.setRange(1, 16)
    control.setValue(value)
    return control


class PageDraft(QtWidgets.QDialog):
    def __init__(self, parent: QtWidgets.QWidget, page: dict[str, Any] | None, selected: str | None, *,
                 project: str, generation: str, path: str, new_name: str, formats: tuple,
                 figures: Callable[[], QtWidgets.QComboBox],
                 bind: Callable[[dict[str, Any], int, int], dict[str, Any]]) -> None:
        super().__init__(parent)
        self.project, self.generation, self.path = project, generation, path
        self.page, self.figures, self.bind = page, figures, bind
        self.page_id = page["page_id"] if page else "page-" + uuid4().hex[:12]
        self.before = {panel["id"]: panel for panel in page["panels"]} if page else {}
        self.panels = {key: dict(value) for key, value in self.before.items()}
        self.inserts: dict[str, dict[str, Any]] = {}
        self.receipt: dict[str, Any] | None = None
        self.setWindowTitle("编辑并预审稿件版面")
        self.resize(660, 510)
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        layout.addLayout(form)
        grid = page["layout"] if page else {"rows": 2, "columns": 2, "width_mm": 208, "height_mm": 158}
        self.original_grid = grid
        self.name = QtWidgets.QLineEdit(page["name"] if page else new_name)
        self.name.setMaxLength(80)
        self.name.setReadOnly(page is not None)
        form.addRow("名称", self.name)
        self.sizes = {}
        for key, label in (("rows", "行数"), ("columns", "列数"),
                           ("width_mm", "页宽 (mm)"), ("height_mm", "页高 (mm)")):
            value = grid[key]
            control = _count(value) if key in {"rows", "columns"} else _number(value, min(0.001, value), max(1000, value))
            control.setAccessibleName(label)
            self.sizes[key] = control, control.value()
            form.addRow(label, control)
        self.weights = {}
        for key, label in (("row_weights", "行高比例"), ("column_weights", "列宽比例")):
            ratios = grid.get(key)
            field = QtWidgets.QLineEdit(":".join(map(str, ratios)) if ratios else "")
            field.setAccessibleName(label)
            field.setPlaceholderText("例如 1.2:0.8；留空为等分")
            self.weights[key] = field
            form.addRow(label, field)
        self.choices = QtWidgets.QComboBox()
        for title, values in formats:
            self.choices.addItem(title, values)
        form.addRow("预审与交付格式", self.choices)
        self.items = QtWidgets.QListWidget()
        self.items.setAccessibleName("本次版面面板")
        layout.addWidget(self.items, 1)
        tools = QtWidgets.QHBoxLayout()
        layout.addLayout(tools)
        self.add_plot = QtWidgets.QPushButton("加入原图…")
        self.add_image = QtWidgets.QPushButton("嵌入照片…")
        self.span_panel = QtWidgets.QPushButton("设置位置与跨栏…")
        self.crop_panel = QtWidgets.QPushButton("裁切所选照片…")
        self.remove_new = QtWidgets.QPushButton("撤下本次新增")
        for button in (self.add_plot, self.add_image, self.span_panel, self.crop_panel, self.remove_new):
            tools.addWidget(button)
        self.items.currentItemChanged.connect(self._selection)
        self.add_plot.clicked.connect(self._add_plot)
        self.add_image.clicked.connect(self._add_image)
        self.span_panel.clicked.connect(self._span)
        self.crop_panel.clicked.connect(self._crop)
        self.remove_new.clicked.connect(self._remove_insert)
        self.status = QtWidgets.QLabel("仅此窗口暂存；查看实际印刷预览后才能确认。源图和原照片不会被改动。")
        self.status.setAccessibleName("版面草稿状态")
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.review = buttons.addButton("生成原生印刷预览…", QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.review.clicked.connect(self._review)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for key in self.panels:
            self._item(key)
        if selected in self.panels:
            self.items.setCurrentRow(list(self.panels).index(selected))
        self._selection()

    def _item(self, key: str, item: QtWidgets.QListWidgetItem | None = None) -> None:
        panel = self.panels[key]
        binding = panel["source"]["binding"]
        label = panel.get("label") or key
        title = panel.get("name") or (f"{binding['plot_id']} · r{binding['revision']}"
                                     if "plot_id" in binding else binding["media_type"])
        if item is None:
            item = QtWidgets.QListWidgetItem(self.items)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, key)
        crop = " · 已设裁切" if panel["crop"] is not None else ""
        item.setText(f"{label} · {title} · {panel['row']+1}:{panel['column']+1} · "
                     f"{panel['row_span']}×{panel['column_span']}{crop}")
        item.setToolTip(item.text())

    def _selected(self) -> tuple[QtWidgets.QListWidgetItem | None, str | None]:
        item = self.items.currentItem()
        return item, item.data(QtCore.Qt.ItemDataRole.UserRole) if item is not None else None

    def _selection(self) -> None:
        _, key = self._selected()
        self.span_panel.setEnabled(key is not None)
        self.remove_new.setEnabled(key in self.inserts)
        self.crop_panel.setEnabled(key is not None and supports_archive_asset_crop(self.panels[key]["source"]))

    def _coordinates(self, panel: dict[str, Any] | None = None) -> dict[str, QtWidgets.QSpinBox]:
        if panel is None:
            used = {(r, c) for p in self.panels.values()
                    for r in range(p["row"], p["row"] + p["row_span"])
                    for c in range(p["column"], p["column"] + p["column_span"])}
            row, column = next(((r, c) for r in range(self.sizes["rows"][0].value())
                                for c in range(self.sizes["columns"][0].value()) if (r, c) not in used), (0, 0))
            panel = {"row": row, "column": column, "row_span": 1, "column_span": 1}
        return {key: _count(panel[key] + (key not in _FIELDS)) for key in ("row", "column", *_FIELDS)}

    def _position_form(self, title: str, controls: dict[str, QtWidgets.QSpinBox],
                       fields: list[tuple[str, QtWidgets.QWidget]]) -> dict[str, int] | None:
        names = ("起始行", "起始列", "跨行数", "跨列数")
        if page_entry_form(self, title, fields + list(zip(names, controls.values(), strict=True)), accept=_OK):
            return {key: spin.value() - (key not in _FIELDS) for key, spin in controls.items()}
        return None

    def _insert(self, operation: dict[str, Any], source: dict[str, Any], name: str) -> None:
        key = operation["id"]
        self.inserts[key] = operation
        self.panels[key] = {"source": source, "name": name, "crop": None,
                            **{field: operation[field] for field in ("row", "column", *_FIELDS)}}
        self._item(key)
        self.items.setCurrentRow(self.items.count() - 1)

    def _add_plot(self) -> None:
        figures = self.figures()
        if not figures.count():
            self.status.setText("没有可加入的已保存原图。")
            return
        location = self._position_form("加入已保存原图", self._coordinates(), [("原图及修订", figures)])
        if location is not None:
            operation = self.bind(figures.currentData(), location["row"], location["column"]) | location
            source = {"kind": "archive_figure", "binding": operation["expected_figure_binding"]}
            self._insert(operation, source, figures.currentText())

    def _add_image(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "选择要嵌入原件的显微照片", "",
            "照片 (*.png *.jpg *.jpeg *.tif *.tiff)")
        if not path:
            return
        target = Path(path).absolute()
        try:
            source = stable_file_snapshot(target, label="panel image", max_bytes=MAX_ASSET_BYTES)
            media, width, height = image_dimensions(source["bytes"], pdf=False, max_pixels=40_000_000,
                                                     require_display=True)
        except (OSError, ValueError, RuntimeError, DecompressionBombError) as exc:
            self.status.setText(f"未加入照片：{exc}")
            return
        doi = QtWidgets.QLineEdit()
        location = self._position_form(f"嵌入 {target.name} 原件", self._coordinates(), [("来源 DOI（可留空）", doi)])
        if location is not None:
            binding = {"path": str(target), "expected_sha256": source["sha256"]}
            if doi.text().strip():
                binding["citation_doi"] = doi.text().strip()
            exact = {"kind": "archive_asset_import", "binding": binding}
            shown = {"kind": "archive_asset", "binding": {"media_type": media, "width": width, "height": height}}
            self._insert({"op": "add_asset", "id": "panel-" + uuid4().hex[:12], "source": exact, **location},
                         shown, target.name)

    def _span(self) -> None:
        item, key = self._selected()
        if key is None:
            return
        panel = self.panels[key]
        location = self._position_form("设置所选面板的位置与跨栏", self._coordinates(panel), [])
        if location is not None:
            panel.update(location)
            self._item(key, item)

    def _crop(self) -> None:
        item, key = self._selected()
        if key is None or not self.crop_panel.isEnabled():
            return
        panel = self.panels[key]
        fields = [(label, _number(value, 0, 1, decimals=8))
                  for label, value in zip(_BOUNDS, panel["crop"] or (0, 0, 1, 1), strict=True)]
        reset = QtWidgets.QCheckBox("保留完整照片，不裁切")
        if page_entry_form(self, "裁切照片（按显示方向的 0–1 坐标，原件不变）",
                           fields + [("取消裁切", reset)], accept=_OK):
            crop = None if reset.isChecked() else [ctrl.value() for _, ctrl in fields]
            if crop is not None and not (crop[0] < crop[2] and crop[1] < crop[3]):
                self.status.setText("裁切边界必须留出正面积，未修改。")
                return
            panel["crop"] = crop
            self._item(key, item)

    def _remove_insert(self) -> None:
        _, key = self._selected()
        if key in self.inserts:
            del self.inserts[key], self.panels[key]
            self.items.takeItem(self.items.currentRow())

    def _layout_changes(self) -> list[dict[str, Any]]:
        grid = {key: self.original_grid[key] if spin.value() == initial else spin.value()
                for key, (spin, initial) in self.sizes.items()}
        weights = {}
        axes = {"row_weights": "rows", "column_weights": "columns"}
        for key, axis in axes.items():
            line = self.weights[key].text().strip()
            try:
                parsed = [float(x) for x in line.split(":")] if line else [1] * grid[axis]
            except ValueError:
                parsed = []
            if len(parsed) != grid[axis] or not all(math.isfinite(x) and x > 0 for x in parsed):
                raise ValueError("请为每一行或列填一个正的有限比例，用冒号分开；留空为等分。")
            weights[key] = parsed
        changed = any(grid[k] != self.original_grid.get(k) for k in ("rows", "columns"))
        changed |= any(weights[key] != self.original_grid.get(key, [1] * self.original_grid[axis])
                       for key, axis in axes.items())
        if not self.page:
            name = self.name.text().strip()
            if not name:
                raise ValueError("请填写版面名称。")
            return [{"op": "create_page", "name": name, **grid, **weights}]
        changes = []
        if changed:
            changes.append({"op": "set_grid", "rows": grid["rows"], "columns": grid["columns"], **weights})
        if any(grid[k] != self.original_grid[k] for k in ("width_mm", "height_mm")):
            changes.append({"op": "set_page", "width_mm": grid["width_mm"], "height_mm": grid["height_mm"]})
        return changes

    def _operations(self) -> list[dict[str, Any]]:
        changes = self._layout_changes()
        for key, panel in self.panels.items():
            location = {field: panel[field] for field in ("row", "column", *_FIELDS)}
            if key in self.inserts:
                changes.append(self.inserts[key] | location)
            else:
                old = self.before[key]
                if any(old[field] != panel[field] for field in ("row", "column")):
                    changes.append({"op": "move_panel", "id": key, "row": panel["row"], "column": panel["column"]})
                if any(old[field] != panel[field] for field in _FIELDS):
                    changes.append({"op": "set_span", "id": key, **{field: panel[field] for field in _FIELDS}})
            if panel["crop"] != self.before.get(key, {}).get("crop"):
                changes.append({"op": "set_crop", "id": key, "crop": panel["crop"]})
        return changes

    def _review(self) -> None:
        try:
            operations = self._operations()
            if not operations:
                raise ValueError("当前没有需要预审的变更。")
            result = review_page(self, self.path, self.project, self.generation,
                                 {"action": "archive-apply", "page_id": self.page_id,
                                  "expected_revision": self.page["revision"] if self.page else None,
                                  "operations": operations}, self.choices.currentData())
        except (OSError, ValueError, RuntimeError, SubprocessError) as exc:
            self.status.setText(f"未保存：{review_error(exc)}")
            return
        if result and result.get("saved"):
            self.receipt = result
            self.accept()
        elif result:
            self.status.setText("保存暂未确认。原草稿没有重试；请先读取当前稿件状态。")
        else:
            self.status.setText("已取消本次预审；草稿仍在，未写入项目。")



def edit_page_draft(parent: QtWidgets.QWidget, page: dict[str, Any] | None, selected: str | None,
                    **fields: Any) -> dict[str, Any] | None:
    editor = PageDraft(parent, page, selected, **fields)
    try:
        editor.exec()
        return editor.receipt
    finally:
        editor.deleteLater()
