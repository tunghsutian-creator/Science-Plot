"""Read one sealed stress-relaxation analysis in the current native figure editor."""

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PyQt6 import QtWidgets

if TYPE_CHECKING:
    from sciplot_core.plot_engine.service import PlotService


_STATUS = {
    "exact": "实测点恰好达到阈值", "interpolated": "从相邻实测点插值",
    "right_censored": "观察终点仍未达到阈值，仅有下界",
    "left_censored": "首次可用点已低于阈值，仅有上界",
    "indeterminate": "现有观测不能确定",
}
_METHOD = {
    "first_reaches_strain": "首次实测达到指定应变",
    "first_measured_strain_target": "以首个实测达标点为时间原点",
    "supplied_clock_zero": "使用原归一化表的时钟零点",
    "already_normalized": "保留输入的归一化比值，不重复归一化",
    "legacy_final_common_interval_start": "以原有共同终段的起点归一化",
    "source_time_s": "原文件时钟（秒）",
}


def _shown(value: object) -> str:
    return "未记录" if value is None else str(value)


def _method(value: object) -> str:
    return _METHOD.get(str(value), _shown(value))


def _render_series(series: dict[str, Any], curve: dict[str, Any]) -> str:
    method, origin, tau = (series[field] for field in ("normalization", "origin", "tau_1e"))
    display = series["display_clock"]
    source = curve["source"]
    fields = [
        f"样品：{series['sample']}  ·  {series['series_id']}",
        f"原件：{source['file_name']} · {source['table_id']} · {source['source_id']}",
        f"原始数据 SHA256：{series['source_sha256']}",
        f"保留观测：{curve['observation_count']} 个；参与图形显示：{curve['display_count']} 个",
        f"归一化：{_method(method.get('mode'))}",
    ]
    if "target" in method:
        fields.append(f"指定应变：{method['target']} {method['unit']}")
    fields.extend([
        f"时间参考：{_method(origin.get('time_reference'))}；图中时钟：{_method(display)}",
        f"基准：原始物理行 {_shown(origin.get('physical_row'))}（0 起），"
        f"原时间 {_shown(origin.get('source_time_s'))} s，原应力 {_shown(origin.get('source_stress'))}"
        + (f" {method['source_stress_unit']}" if method.get("source_stress_unit") else ""),
        "",
        f"1/e（归一化阈值 {_shown(tau['threshold'])}） · {_STATUS[tau['status']]}",
    ])
    if tau["elapsed_s"] is not None:
        fields.append(f"相对基准时间：{tau['elapsed_s']} s；原时钟：{_shown(tau['source_time_s'])} s")
    if tau["lower_bound_s"] is not None:
        fields.append(f"相对基准时间下界：{tau['lower_bound_s']} s")
    if tau["upper_bound_s"] is not None:
        fields.append(f"相对基准时间上界：{tau['upper_bound_s']} s")
    if tau["reason"]:
        fields.append(f"证据说明：{tau['reason']}")
    if tau["recross_count"]:
        fields.append(f"后续重复穿越：{tau['recross_count']} 次")
    if tau["observations"]:
        fields.append("用于核对的实测点（0 起原始物理行｜原时钟 s｜归一化应力｜原应力｜原应变）：")
        fields.extend("  " + " ｜ ".join(_shown(point.get(key)) for key in
            ("physical_row", "source_time_s", "normalized_value", "source_stress", "source_strain"))
            for point in tau["observations"])
    if series["legacy_metrics"]:
        fields.extend(("", "其余已封存指标（按各自定义）："))
        for metric in series["legacy_metrics"]:
            value = f"{metric['value']} {metric['unit']}".strip() if metric["value"] is not None else "未测得"
            fields.append(f"  {metric['metric']}：{value} · {_STATUS.get(metric['status'], metric['status'])}"
                          + (f"（{metric['reason']}）" if metric["reason"] else ""))
    return "\n".join(fields)


class RelaxationReport(QtWidgets.QDialog):
    def __init__(self, parent: QtWidgets.QWidget, path: Path, summary: dict[str, Any], service: "PlotService") -> None:
        super().__init__(parent)
        self.path, self.summary, self.service = path, summary, service
        self.discovery = summary["stress_relaxation_report"]
        self.report: dict[str, Any] | None = None
        self.setWindowTitle("应力松弛 · 已保存的测量与分析")
        self.resize(760, 510)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel(f"所选图 · r{summary['revision']}；只读，不改变图或测量。"))
        self.curves = QtWidgets.QComboBox()
        self.curves.setAccessibleName("选择要核对的松弛曲线")
        self.curves.setPlaceholderText("选择要核对的曲线")
        for key, target in self.discovery["targets"].items():
            label = target["label"]
            sample = target["sample"]
            self.curves.addItem(f"{sample} · {key}" if label == sample else f"{sample}（图例 {label}）· {key}", key)
        layout.addWidget(self.curves)
        self.details = QtWidgets.QPlainTextEdit()
        self.details.setAccessibleName("所选曲线的封存基准、实测行与指标")
        self.details.setReadOnly(True)
        layout.addWidget(self.details)
        self.curves.setCurrentIndex(-1)
        self.curves.currentIndexChanged.connect(self._read)
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        if self.curves.count() == 1:
            self.curves.setCurrentIndex(0)

    def _read(self, index: int) -> None:
        self.report = None
        self.details.clear()
        if index < 0:
            return
        selector = {**self.discovery["selector"], "target": self.curves.itemData(index)}
        try:
            result = self.service.open(self.path, self.summary["plot_id"], description=selector)
            [series], [curve] = result["series"], result["curves"]
            self.details.setPlainText(_render_series(series, curve))
        except (OSError, ValueError, RuntimeError) as exc:
            self.details.setPlainText(f"未读取分析：{exc}")
        else:
            self.report = result


def archive_relaxation_action(window: QtWidgets.QMainWindow, path: Path, current: Callable[[], dict[str, Any]], *,
                              service: "PlotService") -> Callable[[dict[str, Any]], None]:
    menu = window.menuBar().addMenu("分析")
    action = menu.addAction("应力松弛依据与指标…")
    menu.menuAction().setVisible(False)

    def open_report() -> None:
        selected = current()
        if selected.get("stress_relaxation_report"):
            dialog = RelaxationReport(window, path, selected, service)
            try:
                dialog.exec()
            finally:
                dialog.deleteLater()

    action.triggered.connect(open_report)
    return lambda summary: menu.menuAction().setVisible(bool(summary.get("stress_relaxation_report")))
