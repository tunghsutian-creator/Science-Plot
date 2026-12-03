"""Select exact figures and saved placements for one physical observation window."""

from pathlib import Path
from typing import Any
from uuid import uuid4

from PyQt6 import QtCore, QtWidgets


def _item(text: str, value: dict[str, Any], *, enabled: bool = True) -> QtWidgets.QListWidgetItem:
    row = QtWidgets.QListWidgetItem(text)
    row.setData(QtCore.Qt.ItemDataRole.UserRole, value)
    row.setFlags((QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
                 if enabled else QtCore.Qt.ItemFlag.NoItemFlags)
    row.setCheckState(QtCore.Qt.CheckState.Unchecked)
    return row


def _checked(choices: QtWidgets.QListWidget) -> list[dict[str, Any]]:
    return [choices.item(index).data(QtCore.Qt.ItemDataRole.UserRole)
            for index in range(choices.count()) if choices.item(index).checkState() == QtCore.Qt.CheckState.Checked]


class PhysicalWindowAuthor(QtWidgets.QDialog):
    def __init__(self, parent: QtWidgets.QWidget, path: Path, inventory: dict[str, Any]) -> None:
        super().__init__(parent)
        self.path, self.inventory = path, inventory
        self.setWindowTitle("对齐多个原图的物理观察范围")
        self.resize(650, 630)
        layout = QtWidgets.QVBoxLayout(self)
        help_text = QtWidgets.QLabel("选择同一物理量、同一轴向（X 或 Y）的当前坐标轴。范围按所填单位解释；每张图保留原有单位和实测数据。")
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        self.figures = QtWidgets.QListWidget()
        self.figures.setAccessibleName("明确选择原图和坐标轴")
        for axis in inventory["axes"]:
            label = " / ".join((axis["display_label"], axis["dimension"].upper(),
                               axis["quantity"], axis["unit"]))
            self.figures.addItem(_item(label, axis))
        layout.addWidget(self.figures)
        form = QtWidgets.QFormLayout()
        layout.addLayout(form)
        self.unit = QtWidgets.QComboBox()
        self.lower, self.upper, self.ticks = (QtWidgets.QLineEdit() for _ in range(3))
        self.ticks.setPlaceholderText("例如 15, 25, 45, 65")
        self.crop = QtWidgets.QComboBox()
        self.crop.addItem("裁剪到实测几何时拒绝整批", "refuse")
        self.crop.addItem("明确允许裁剪可见几何（仍保留原件）", "crop")
        for title, widget in (("统一输入单位", self.unit), ("下限", self.lower), ("上限", self.upper),
                              ("固定刻度（逗号分隔）", self.ticks), ("超出范围时", self.crop)):
            form.addRow(title, widget)
        layout.addWidget(QtWidgets.QLabel("选择要更新到新图修订的面板（默认不更新任何版面）："))
        self.panels = QtWidgets.QListWidget()
        self.panels.setAccessibleName("明确选择需要重新绑定的版面面板")
        layout.addWidget(self.panels)
        self.feedback = QtWidgets.QLabel()
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.review = self.buttons.addButton("核对原生图和版面预览…", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.rejected.connect(self.reject)
        self.buttons.accepted.connect(self._accept_request)
        layout.addWidget(self.buttons)
        self.figures.itemChanged.connect(self._choose_figures)
        self._choose_figures()

    def _choose_figures(self) -> None:
        previous = {(row["expected_page"]["page_id"], row["panel_id"]) for row in _checked(self.panels)}
        selected = _checked(self.figures)
        plots = {row["expected_revision"]["plot_id"] for row in selected}
        groups = {(row["quantity"], row["dimension"]) for row in selected}
        well_formed = 2 <= len(selected) <= 12 and len(plots) == len(selected) and len(groups) == 1
        old_unit = self.unit.currentData()
        self.unit.clear()
        if well_formed:
            for unit in dict.fromkeys(unit for row in selected for unit in row.get("input_units", [row["unit"]])):
                self.unit.addItem(unit, unit)
            if self.unit.findData(old_unit) >= 0:
                self.unit.setCurrentIndex(self.unit.findData(old_unit))
        self.panels.clear()
        for scope in self.inventory["panels"]:
            if scope["recipient_plot_id"] not in plots:
                continue
            label = f"{scope['page_name']} / {scope['panel_id']}"
            current = scope["status"] == "current"
            choice = _item(label if current else label + "（保留历史绑定）", scope, enabled=current)
            if (scope["expected_page"]["page_id"], scope["panel_id"]) in previous:
                choice.setCheckState(QtCore.Qt.CheckState.Checked)
            self.panels.addItem(choice)
        self.review.setEnabled(well_formed)
        self.feedback.setText("" if well_formed else "请选择至少两张图中物理量和轴向一致的坐标轴，每张图只选一个。")

    def _accept_request(self) -> None:
        from sciplot_core.project_lifecycle.project_file_transfer_contract import parse_request

        try:
            self.review_request = parse_request(self.request())
        except (ValueError, RuntimeError) as exc:
            self.feedback.setText(str(exc))
            return
        self.accept()

    def request(self) -> dict[str, Any]:
        figures = _checked(self.figures)
        first = figures[0]
        page_rebinds = {}
        for scope in _checked(self.panels):
            token = scope["expected_page"]
            page = page_rebinds.setdefault(token["page_id"], {"expected_page": token, "panels": []})
            page["panels"].append({field: scope[field] for field in ("panel_id", "recipient_plot_id")})
        return {"version": 6, "recipient": str(self.path), "expected_project_id": self.inventory["project_id"],
                "expected_generation": self.inventory["generation"], "transfer_key": uuid4().hex,
                "figures": [{field: axis[field] for field in ("expected_revision", "scale_id", "label")} for axis in figures],
                "window": {"quantity": first["quantity"], "dimension": first["dimension"], "unit": self.unit.currentData(),
                           "domain": [float(self.lower.text()), float(self.upper.text())],
                           "ticks": [float(value) for value in self.ticks.text().replace("，", ",").split(",")],
                           "out_of_range": self.crop.currentData()},
                "page_rebinds": list(page_rebinds.values())}


def _inventory(path: Path, project_id: str) -> dict[str, Any]:
    import re

    from sciplot_core.panel_assembly.document import archive_figure_binding
    from sciplot_core.plot_engine.physical_axis_window import physical_window_targets
    from sciplot_core.plot_ir.figure_document import figure_spec, is_figure
    from sciplot_core.project_lifecycle.project_file_summary import (
        figure_choices, project_file_read_session, saved_project_file_entries, saved_project_file_figure,
    )

    from sciplot_core.project_lifecycle.project_file_source_usage import source_change_page_impact

    axes, bindings = [], {}
    with project_file_read_session(path, logical=True) as session, session.store._validation_window():
        if session.project_id != project_id:
            raise ValueError("同一路径的项目已被替换。请重新打开原项目。")
        generation = session.opened_generation
        entries = saved_project_file_entries(session, logical=True)
        figures = figure_choices(session, entries, include_revision_tokens=True, logical=True)
        for index, figure in enumerate(figures, 1):
            if "revision_token" not in figure:
                continue
            _, document = saved_project_file_figure(session, figure["plot_id"], entries=entries,
                                                    exact_plot_id=True, logical=True)
            if not is_figure(document):
                continue
            title = figure["label"]
            label = f"{index}-" + (re.sub(r"[^A-Za-z0-9_.-]+", "-", title).strip("-.") or "Figure")[:70]
            targets = physical_window_targets(figure_spec(document))
            for scale_id, context in targets.items():
                if context["unit"]:
                    axes.append({**context, "scale_id": scale_id, "display_label": title, "label": label,
                                 "expected_revision": figure["revision_token"]})
            if targets:
                bindings[figure["plot_id"]] = archive_figure_binding(project_id, document)
        panels = [{**row, "recipient_plot_id": row["binding"]["plot_id"]}
                  for row in source_change_page_impact(session, bindings)]
    return {"project_id": project_id, "generation": generation, "axes": axes, "panels": panels}


def review_physical_window(parent: QtWidgets.QWidget, path: Path, project_id: str) -> str:
    from sciplot_core.plot_editor_transfer import review_transfer_request
    from sciplot_core.project_lifecycle.errors import EngineError

    inventory = _inventory(path, project_id)
    dialog = PhysicalWindowAuthor(parent, path, inventory)
    try:
        if not dialog.exec():
            return "已取消，项目未改动。"
        request = dialog.review_request
    finally:
        dialog.deleteLater()
    name = QtWidgets.QFileDialog.getExistingDirectory(parent, "选择用于保存审核的上级文件夹", str(path.parent))
    if not name:
        return "已取消，项目未改动。"
    root = Path(name) / f"Physical window review-{request['transfer_key'][:12]}"
    try:
        return review_transfer_request(parent, path, request, root)
    except EngineError as exc:
        plot_id = exc.repair.get("plot_id")
        choice = next((axis for axis in inventory["axes"]
                       if axis["expected_revision"]["plot_id"] == plot_id and axis["scale_id"] == exc.repair.get("scale_id")),
                      None)
        target = choice["display_label"] if choice else exc.repair.get("label", plot_id)
        return f"未保存：{target} · {exc}" if target else f"未保存：{exc}"

