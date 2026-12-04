"""Append explicitly selected physical XY pairs to the current plot via the existing review owner."""

from contextlib import suppress
from pathlib import Path
from subprocess import SubprocessError
from typing import Any

from PyQt6 import QtGui, QtWidgets

from sciplot_core.archive_plot_view import ArchiveNativeView
from sciplot_core.data_mapping.original_tables import _source_table_catalog, observed_table_snapshot
from sciplot_core.plot_editor_dialogs import NativePairReview
from sciplot_core.plot_editor_source_cells import block_label, original_column_choice, sealed_source_address, selected_column_pair
from sciplot_core.plot_editor_source_review import SavePending, verified_source_preview
from sciplot_core.plot_engine.append_source_regions import append_source_candidates
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.source_tables.read_session import with_table_reads


def append_curve_address(summary: dict[str, Any]) -> dict[str, Any] | None:
    view = summary.get("native_export_view")
    if not isinstance(view, ArchiveNativeView):
        return None
    provenance = view.document["scientific"]["provenance"]
    if provenance.get("managed", {}).get("rule_id") != "ordinary_xy":
        return None
    return {"plot_id": summary["plot_id"], "base_revision": summary["revision"],
            "expected_revision": summary["revision_token"].to_payload(),
            "expected_project_id": summary["project_id"], "expected_generation": view.session.opened_generation}


def curve_workbench_targets(summary: dict[str, Any]) -> tuple[dict[str, Any] | None, list[tuple[str, str]]]:
    """Only replacement targets from the same native figure as the append address are eligible."""
    from sciplot_core.plot_ir.figure_document import figure_spec

    address = append_curve_address(summary)
    if address is None:
        return None, []
    spec = figure_spec(summary["native_export_view"].document)
    layers = [(layer["id"], layer["label"]) for view in spec["views"] for layer in view["layers"]
              if layer["role"] == "measurement"]
    return address, layers


def choose_curve_replacement(parent: QtWidgets.QWidget, layers: list[tuple[str, str]],
                             current: dict[str, Any], selected_columns: dict[str, Any]) -> dict[str, Any] | None:
    options = {f"{label} · {identifier}": identifier for identifier, label in layers}
    picked, accepted = QtWidgets.QInputDialog.getItem(
        parent, "更正已有曲线", "选择这次要更正原件的曲线", list(options), editable=False)
    if not accepted:
        return None
    return {"mode": "plan", "review_native": True, "plot_id": current["plot_id"],
            "base_revision": current["base_revision"], "expected_generation": current["expected_generation"],
            "replace_layer": options[picked], **selected_columns}


class AppendCurveSelection(QtWidgets.QDialog):
    """One selected physical block; preserve pair entry order."""

    def __init__(self, parent: QtWidgets.QWidget, block: dict[str, Any]) -> None:
        super().__init__(parent)
        self._block = block
        self.pairs: list[dict[str, Any]] = []
        self.setWindowTitle("指定追加到当前图的原始曲线")
        self.resize(940, 395)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel(block_label(block)))
        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["X 原始列", "Y 原始列", "科学样品", "图例名称（可选）", "原始点标记", "每隔 N 个原始点"])
        header = self.table.horizontalHeader()
        assert header is not None
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table, 1)
        actions = QtWidgets.QHBoxLayout()
        self.add_pair = QtWidgets.QPushButton("再加一组 X/Y")
        self.remove_pair = QtWidgets.QPushButton("移除所选组")
        self.add_pair.clicked.connect(self._add)
        self.remove_pair.clicked.connect(self._remove)
        actions.addWidget(self.add_pair)
        actions.addWidget(self.remove_pair)
        layout.addLayout(actions)
        self.feedback = QtWidgets.QLabel()
        layout.addWidget(self.feedback)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok |
                                                   QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        accept = self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        assert accept is not None
        accept.setText("核对原生图…")
        self.buttons.accepted.connect(self._collect)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._add()

    def _add(self) -> None:
        row = self.table.rowCount()
        if row == 32:
            return
        self.table.insertRow(row)
        for index, axis in enumerate(("X", "Y")):
            self.table.setCellWidget(row, index, original_column_choice(self.table, self._block, axis))
        for index, caption in enumerate(("科学样品", "图例名称"), 2):
            field = QtWidgets.QLineEdit()
            field.setAccessibleName(caption)
            self.table.setCellWidget(row, index, field)
        mark = QtWidgets.QComboBox()
        for label, style in (("默认", None), ("只画线", "line_only"), ("抽稀标记", "marker_every")):
            mark.addItem(label, style)
        stride = QtWidgets.QSpinBox()
        stride.setRange(1, 100_000)
        stride.setEnabled(False)
        mark.currentIndexChanged.connect(lambda: stride.setEnabled(mark.currentData() == "marker_every"))
        self.table.setCellWidget(row, 4, mark)
        self.table.setCellWidget(row, 5, stride)
        self.add_pair.setEnabled(self.table.rowCount() < 32)
        self.remove_pair.setEnabled(self.table.rowCount() > 1)

    def _remove(self) -> None:
        if self.table.currentRow() >= 0 and self.table.rowCount() > 1:
            self.table.removeRow(self.table.currentRow())
            self.remove_pair.setEnabled(self.table.rowCount() > 1)
            self.add_pair.setEnabled(True)

    def _collect(self) -> None:
        pairs = []
        for row in range(self.table.rowCount()):
            x, y, sample, label, mark, stride = (self.table.cellWidget(row, col) for col in range(6))
            if not (isinstance(x, QtWidgets.QComboBox) and isinstance(y, QtWidgets.QComboBox)
                    and isinstance(sample, QtWidgets.QLineEdit) and isinstance(label, QtWidgets.QLineEdit)
                    and isinstance(mark, QtWidgets.QComboBox) and isinstance(stride, QtWidgets.QSpinBox)):
                self.feedback.setText(f"第 {row + 1} 组的原始列或样品设置不完整。")
                return
            columns = selected_column_pair(x, y)
            if columns is None or not sample.text().strip():
                self.feedback.setText(f"第 {row + 1} 组需要两个不同的原始列和科学样品名称。")
                return
            pair = {"x_column": columns[0], "y_column": columns[1], "sample": sample.text().strip()}
            if label.text().strip():
                pair["label"] = label.text().strip()
            if style := mark.currentData():
                pair["display"] = {style: True if style == "line_only" else stride.value()}
            pairs.append(pair)
        self.pairs = pairs
        self.accept()


def _literal_choice(parent: QtWidgets.QWidget, title: str, values: list[str]) -> int | None:
    if not values:
        raise ValueError(f"{title}：没有可选项。")
    if len(values) == 1:
        return 0
    pick, ok = QtWidgets.QInputDialog.getItem(parent, title, "明确选择", values, editable=False)
    return values.index(pick) if ok else None


@with_table_reads
def _local_original(parent: QtWidgets.QWidget, archive: Path) -> tuple[dict[str, Any], dict[str, Any]] | None:
    path, _ = QtWidgets.QFileDialog.getOpenFileName(parent, "选择新增曲线的本地原件", str(archive.parent),
                                                   "原始数据 (*.csv *.tsv *.xlsx)")
    if not path:
        return None
    original = Path(path).resolve()
    observed = _source_table_catalog(original, None)
    if observed is None:
        raise ValueError("请选择原始 CSV、TSV 或 XLSX。")
    catalog, _ = observed
    tables = catalog["tables"]
    sheet = _literal_choice(parent, "原始页签", [item["sheet"] or "原始文本表" for item in tables])
    if sheet is None:
        return None
    snapshot = observed_table_snapshot(observed, rule_id="ordinary_xy", sheets=[tables[sheet]["sheet"]])
    blocks = append_source_candidates(snapshot)
    pick = _literal_choice(parent, "原始行区块", [block_label(block) for block in blocks])
    if pick is None:
        return None
    return {"source": str(original), "source_sha256": catalog["file_sha256"]}, blocks[pick]


def review_appended_curves(parent: QtWidgets.QWidget, service: PlotService, archive: Path, current: dict[str, Any],
                           catalog: dict[str, Any], selected: dict[str, Any] | None, block: dict[str, Any] | None,
                           pending: SavePending) -> tuple[dict[str, Any] | None, str]:
    if catalog["project_id"] != current["expected_project_id"] or catalog["generation"] != current["expected_generation"]:
        raise ValueError("当前图已更新。请返回图编辑器读取最新版本，再选择原件。")
    if block is None:
        picked = _local_original(parent, archive)
        if picked is None:
            return None, "已取消，当前图未改变。"
        source, block = picked
    else:
        assert selected is not None
        source = {"archived_source": sealed_source_address(selected)}
    chooser = AppendCurveSelection(parent, block)
    try:
        if chooser.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return None, "已取消，当前图未改变。"
        table = block["table_selection"]
        request = {"mode": "plan", **current, **source, "block_id": block["block_id"], "curves": chooser.pairs}
        if table["sheet"] is not None:
            request["sheet"] = table["sheet"]
    finally:
        chooser.deleteLater()
    plan = service.add_series_project_file(archive, request)
    if plan["status"] != "needs_review":
        raise ValueError("未取得实际原生前后对比，当前图未改变。")
    return _show_review(parent, service, archive, plan, pending)


def _show_review(parent: QtWidgets.QWidget, service: PlotService, archive: Path,
                 plan: dict[str, Any], pending: SavePending) -> tuple[dict[str, Any] | None, str]:
    approval = plan["apply_request"]
    dialog = None
    attempted = False
    try:
        row, = plan["images"]
        plot = row["plot_id"]
        previews: dict[str, tuple[QtGui.QPixmap | None, QtGui.QPixmap]] = {
            plot: (verified_source_preview(row["before_preview"]), verified_source_preview(row["preview"]))}
        dialog = NativePairReview(parent, "核对曲线追加前后", [row], {plot: plot}, previews,
                                  lambda _: _selection_detail(plan, row),
                                  after_caption="追加后", detail_name="原始来源、测量和标记",
                                  ready="一次保存到当前图。历史版本与旧版面绑定不变。")
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return None, "已取消，当前图未改变。"
        attempted = True
        try:
            result = service.add_series_project_file(archive, approval)
        except EngineError as error:
            if error.reason_code != "project_file_save_unconfirmed":
                raise
        else:
            if result["status"] in {"saved", "already_saved"}:
                return result, ""
        pending({"idempotency_key": plan["review_id"], "source_append": approval})
        return None, ""
    finally:
        if dialog is not None:
            dialog.deleteLater()
        if not attempted:
            with suppress(ValueError, OSError, RuntimeError, SubprocessError):
                service.add_series_project_file(archive, {**approval, "mode": "cancel"})


def _selection_detail(plan: dict[str, Any], row: dict[str, Any]) -> str:
    selection = plan["selection"]
    table = selection["source"]["table_selection"]
    lines = [f"实际选区 · {table['sheet'] or '原始文本表'} · 原始行 [{table['data_start_row']}, {table['data_end_row']})",
             "保存时封存完整原件（包括未选页签），只绘制已选 X/Y 列。",
             f"原件 SHA-256：{plan['source_sha256']}"]
    for curve, relations in zip(selection["curves"], selection["unit_relations"], strict=True):
        style = curve.get("display", {})
        mark = ("只画线" if style.get("line_only") else f"原始点每隔 {style['marker_every']} 个加标记"
                if "marker_every" in style else "默认标记")
        sample = curve["sample"]
        label = style.get("label") or curve.get("label")
        units = " / ".join(f"{axis.upper()} {relations[axis]['from_unit']} → {relations[axis]['to_unit']}"
                           for axis in ("x", "y"))
        lines.append(f"{sample}" + (f" · 图例 {label}" if label else "") +
                     f" · 原始 X 列 {curve['x_column_index']} / Y 列 {curve['y_column_index']} · {units} · {mark}")
    if row.get("clipped_geometry"):
        lines.append("保留现有坐标范围，请核对图中裁切。")
    return "\n".join(lines)
