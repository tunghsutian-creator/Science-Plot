"""Observe original measured peaks and review native edits of the selected archive figure."""

from collections.abc import Callable
from math import inf, isfinite, nextafter
from pathlib import Path
from subprocess import SubprocessError
from typing import Any

from PyQt6 import QtCore, QtWidgets

from sciplot_core.plot_editor_dialogs import NativePairReview, archive_review_image
from sciplot_core.plot_editor_presentation import editor_intent_address
from sciplot_core.plot_engine.service import PlotService

_ERRORS = (OSError, ValueError, RuntimeError, KeyError, SubprocessError)


class ArchivePeakEditor(QtWidgets.QDialog):
    """The archive owns the measured candidates, actual previews and committed revision."""

    def __init__(self, parent: QtWidgets.QWidget, path: Path, scope: dict[str, Any], current: dict[str, Any],
                 service: PlotService, save: Callable[[dict[str, Any]], bool], status: QtWidgets.QLabel) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"实测峰标注 · r{current['revision']}")
        self.resize(650, 460)
        self._path, self._scope, self._current, self._service, self._save, self._status = (
            path, scope, current, service, save, status)
        self._observed: dict[str, Any] | None = None
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.operation = QtWidgets.QComboBox()
        for label, value in (("添加", "add"), ("编辑文字或位置", "edit"), ("删除", "remove"), ("换绑实测点", "rebind")):
            self.operation.addItem(label, value)
        self.annotation = QtWidgets.QComboBox()
        for item in current.get("peak_annotations", ()):
            self.annotation.addItem(f"{item['text']} · {item['id']}", item)
        self.curve = QtWidgets.QComboBox()
        for target, item in current.get("observed_peak_targets", {}).items():
            self.curve.addItem(f"{item['label'] or target} · {item['sample']}", (target, item))
        self.minimum, self.maximum = QtWidgets.QLineEdit(), QtWidgets.QLineEdit()
        self.polarity = QtWidgets.QComboBox()
        self.polarity.addItem("局部最大", "maximum")
        self.polarity.addItem("局部最小", "minimum")
        self.observe = QtWidgets.QPushButton("查找实测峰")
        self.candidate = QtWidgets.QComboBox()
        self.text = QtWidgets.QLineEdit()
        self.text.setPlaceholderText("例如：Peak 125")
        self.dx, self.dy = QtWidgets.QLineEdit("4"), QtWidgets.QLineEdit("4")
        for label, widget in (
            ("操作", self.operation), ("已有实测标注", self.annotation),
            ("原始曲线 / 样品", self.curve), ("搜索下界", self.minimum), ("搜索上界", self.maximum),
            ("峰类型", self.polarity), ("", self.observe), ("已核证的实测峰", self.candidate),
            ("标注文字", self.text), ("文字水平偏移（mm，向右为正）", self.dx), ("文字垂直偏移（mm，向下为正）", self.dy),
        ):
            form.addRow(label, widget)
        layout.addLayout(form)
        self.evidence = QtWidgets.QPlainTextEdit(readOnly=True)
        self.evidence.setAccessibleName("候选实测峰的三点、原始行列和源 SHA")
        layout.addWidget(self.evidence, 1)
        self.feedback = QtWidgets.QLabel()
        self.feedback.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        actions = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.review = QtWidgets.QPushButton("核对原生图并保存…")
        actions.addButton(self.review, QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        actions.rejected.connect(self.reject)
        self.review.clicked.connect(self._review)
        layout.addWidget(actions)

        self.observe.clicked.connect(self._observe)
        self.operation.currentIndexChanged.connect(self._configure_operation)
        self.annotation.currentIndexChanged.connect(self._configure_operation)
        self.curve.currentIndexChanged.connect(self._configure_window)
        self.candidate.currentIndexChanged.connect(self._show_evidence)
        self.polarity.currentIndexChanged.connect(self._clear_candidates)
        for endpoint in (self.minimum, self.maximum):
            endpoint.textChanged.connect(self._clear_candidates)
        self._configure_window()
        self._configure_operation()

    def select_inspected_point(self, reference: dict[str, Any], receipt: dict[str, Any]) -> bool:
        if (receipt["revision_token"] != self._scope["expected_revision"]
                or receipt["project_id"] != self._scope["expected_project_id"]):
            return False
        for index in range(self.curve.count()):
            if self.curve.itemData(index)[0] == reference["layer_id"]:
                self.curve.setCurrentIndex(index)
                break
        else:
            return False
        x = receipt["evidence"]["point"]["mapped"]["x"]
        self.minimum.setText(str(nextafter(x, -inf)))
        self.maximum.setText(str(nextafter(x, inf)))
        for polarity in range(self.polarity.count()):
            self.polarity.setCurrentIndex(polarity)
            self._observe()
            for position in range(self.candidate.count()):
                if self.candidate.itemData(position)["point_index"] == reference["index"]:
                    self.candidate.setCurrentIndex(position)
                    return True
        return False

    def _configure_window(self) -> None:
        selection = self.curve.currentData()
        if selection is None:
            return
        _, source = selection
        window = source["window"]
        for key, control in (("min", self.minimum), ("max", self.maximum)):
            control.setText(str(window[key]))
            control.setToolTip(f"显示坐标：{source['x_quantity']} ({window['unit']})")
        self._clear_candidates()

    def _configure_operation(self) -> None:
        op = self.operation.currentData()
        item = self.annotation.currentData()
        self.annotation.setEnabled(op != "add")
        self.text.setEnabled(op in {"add", "edit"})
        self.dx.setEnabled(self.text.isEnabled())
        self.dy.setEnabled(self.text.isEnabled())
        self.text.setText(item["text"] if op != "add" and item else "")
        dx, dy = item["offset_mm"] if op != "add" and item else (4, 4)
        self.dx.setText(str(dx))
        self.dy.setText(str(dy))
        observe = op in {"add", "rebind"} and self.curve.count() > 0
        for control in (self.curve, self.minimum, self.maximum, self.polarity, self.observe, self.candidate):
            control.setEnabled(observe)
        self._update_review()

    def _update_review(self) -> None:
        op = self.operation.currentData()
        has_target = op == "add" or self.annotation.currentData() is not None
        needs_candidate = op in {"add", "rebind"}
        self.review.setEnabled(has_target and (not needs_candidate or self.candidate.currentData() is not None))

    def _clear_candidates(self) -> None:
        self._observed = None
        self.candidate.clear()
        self.evidence.clear()
        self.feedback.clear()
        self._update_review()

    def _selector(self) -> dict[str, Any]:
        target, source = self.curve.currentData()
        lower, upper = float(self.minimum.text()), float(self.maximum.text())
        if not isfinite(lower) or not isfinite(upper) or lower >= upper:
            raise ValueError("搜索下界必须小于上界。")
        return {"target": target, "window": {"min": lower, "max": upper, "unit": source["window"]["unit"]},
                "polarity": self.polarity.currentData()}

    def _observe(self) -> None:
        self._clear_candidates()
        try:
            result = self._service.open(self._path, self._current["plot_id"], description={
                "scope": "observed_peaks", **self._scope, **self._selector(),
            })
            if result["current_revision"] != self._scope["expected_revision"]:
                raise ValueError("这张图已更新；请先重新读取最新版本。")
            self._observed = result
            for item in result["candidates"]:
                self.candidate.addItem(f"{item['x']:g} {item['x_unit']} · {item['y']:g} {item['y_unit']}", item)
            if not result["candidates"]:
                self.feedback.setText("这个区间没有符合条件的实测峰。")
        except _ERRORS as exc:
            self.feedback.setText(f"未完成实测峰读取：{exc}")

    def _show_evidence(self) -> None:
        item = self.candidate.currentData()
        if item is None or self._observed is None:
            self.evidence.clear()
        else:
            self.evidence.setPlainText(_candidate_evidence(self._observed, item))
        self._update_review()

    def _request(self) -> dict[str, Any]:
        op = self.operation.currentData()
        item = self.annotation.currentData()
        target = editor_intent_address(self._current)
        annotation_id = f"annotation:peak-{target['idempotency_key']}" if op == "add" else item["id"]
        value = {"op": op}
        if op in {"add", "rebind"}:
            value.update({"selector": self._selector(), "candidate_id": self.candidate.currentData()["candidate_id"]})
        if op in {"add", "edit"}:
            text = self.text.text().strip()
            if not text:
                raise ValueError("请输入标注文字。")
            offset = [float(control.text()) for control in (self.dx, self.dy)]
            if not all(isfinite(part) for part in offset):
                raise ValueError("请输入有限的毫米偏移。")
            value.update({"text": text, "offset_mm": offset})
        return {**target, **self._scope, "expected_generation": self._current["generation"],
                "mode": "plan", "property": "annotation.peak", "target_id": annotation_id, "value": value}

    def _review(self) -> None:
        try:
            request = self._request()
            plan = self._service.intent(self._path, request)
            if plan["status"] == "no_change":
                self.feedback.setText("这条标注未改变。")
                return
            if plan["status"] != "needs_review":
                raise ValueError("没有取得可批准的原生预览。")
            plot_id = self._current["plot_id"]
            images = tuple(archive_review_image(plan[variant]).scaled(
                425, 330, QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                QtCore.Qt.TransformationMode.SmoothTransformation) for variant in ("before_preview", "preview"))
            detail = self._review_detail(request["value"])
            dialog = NativePairReview(self, "核对实测峰标注", [{"plot_id": plot_id}], {plot_id: plot_id},
                                      {plot_id: (images[0], images[1])}, lambda _row: detail,
                                      after_caption="标注修改后", detail_name="实测锚点和标注修改",
                                      ready="请核对当前图，批准后保存为新修订。")
            dialog.save.setText("保存当前图")
            try:
                if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
                    self.feedback.setText("未保存此次标注修改。")
                elif self._save(plan["apply_request"]):
                    self.accept()
                else:
                    self.feedback.setText(self._status.text())
            finally:
                dialog.deleteLater()
        except _ERRORS as exc:
            self.feedback.setText(f"未提交峰标注：{exc}")

    def _review_detail(self, value: dict[str, Any]) -> str:
        saved = self.annotation.currentData()
        lines = [f"当前图 r{self._current['revision']} · {self.operation.currentText()}"]
        if value["op"] != "add":
            lines.append(f"现有标注：{saved['text']} · {saved['id']} · 偏移 {saved['offset_mm']} mm")
            anchor = saved["observed_peak"]
            positions = " · ".join(f"{axis.upper()} 原始行 {part['row_index']}、列 {part['column_index']}"
                                   for axis, part in anchor["source"].items())
            lines.append(f"现有锚点：{anchor['layer_id']} · ({saved['x']:g}, {saved['y']:g}) · {positions}")
        if "text" in value:
            lines.append(f"新文字：{value['text']} · 偏移 {value['offset_mm']} mm")
        if "candidate_id" in value:
            lines.append(self.evidence.toPlainText())
        return "\n".join(lines)


def _candidate_evidence(observed: dict[str, Any], candidate: dict[str, Any]) -> str:
    lines = [f"样品：{observed['sample']} · {candidate['x']:g} {candidate['x_unit']} / "
             f"{candidate['y']:g} {candidate['y_unit']}"]
    for axis, coordinate in observed["coordinates"].items():
        original = coordinate["original"]
        lines.append(f"{axis.upper()} 原件：{original['file_name']} · 列 {original['column_index']} "
                     f"· {original['unit']} · SHA-256 {original['sha256']}")
    for point in candidate["neighbors"]:
        lines.append(" · ".join(f"{axis.upper()} 行 {item['row_index']} = {item['value']}"
                               for axis, item in point["original"].items()))
    return "\n".join(lines)


def archive_peak_action(window: QtWidgets.QMainWindow, path: Path, status: QtWidgets.QLabel,
                        current: Callable[[], dict[str, Any]], *, service: PlotService,
                        save: Callable[[dict[str, Any]], bool]) -> Callable[..., None]:
    def open_peaks(reference=None, receipt=None) -> None:
        selected = current()
        if "revision_token" not in selected:
            status.setText("请先处理当前草稿或待确认的保存，再选择当前可编辑的图。")
            return
        scope = {"expected_project_id": selected["project_id"],
                 "expected_revision": selected["revision_token"].to_payload()}
        try:
            summary = service.open(path, selected["plot_id"], description={"scope": "summary", **scope})
            if summary["current_revision"] != scope["expected_revision"]:
                raise ValueError("这张图已更新；请先重新读取最新版本。")
            if not (summary.get("observed_peak_targets") or summary.get("peak_annotations")):
                status.setText("当前图没有支持的实测峰曲线或已有峰标注。")
                return
            dialog = ArchivePeakEditor(window, path, scope, summary, service, save, status)
            try:
                if reference is not None and not dialog.select_inspected_point(reference, receipt):
                    status.setText("该实测点不是可标注的局部极值；未修改项目。")
                    return
                dialog.exec()
            finally:
                dialog.deleteLater()
        except _ERRORS as exc:
            status.setText(f"未打开实测峰标注：{exc}")

    window.menuBar().addMenu("实测峰").addAction("观察与编辑标注…").triggered.connect(lambda: open_peaks())
    return open_peaks
