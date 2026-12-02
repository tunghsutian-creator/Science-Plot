"""One explicit ordered native publication through the shared paper checkpoint."""

from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from subprocess import SubprocessError
from typing import Any, NamedTuple

from PyQt6 import QtCore, QtWidgets

from sciplot_core.panel_assembly.archive_source_data import supports_figure_source_data
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.project_file_summary import (
    project_file_read_session, saved_project_file_entries, saved_project_file_figure,
)
from sciplot_core.task_paper_contract import normalize_archive_paper_request, paper_stem
from sciplot_core.task_storage import archive_paper_checkpoint

_LABELS = {"pdf": "矢量 PDF", "tiff_300": "300 dpi TIFF", "editable_vsz": "可编辑 VSZ",
           "plotted_csv": "绘图数据 CSV", "source_data": "本图原始行"}
_ERRORS = (OSError, ValueError, RuntimeError, SubprocessError)


class _Figure(NamedTuple):
    title: str
    label: str
    revision: RevisionToken
    source_data: bool
    plotted_files: Callable[[], tuple[str, ...]]


class CataloguePublication(QtWidgets.QDialog):
    def __init__(self, parent: QtWidgets.QWidget, path: Path, project_id: str, figures: list[_Figure]) -> None:
        super().__init__(parent)
        self.setWindowTitle("核对所选图的出版清单")
        self.resize(1060, 640)
        self._path, self._project_id, self._figures = path, project_id, figures
        self._out: Path | None = None
        self._receipt: Path | None = None
        self._files: dict[str, tuple[str, ...]] = {}
        self._reviewed = ""
        self.checks: list[dict[str, QtWidgets.QCheckBox]] = []
        self.outcome = ""
        layout = QtWidgets.QVBoxLayout(self)
        self.options = QtWidgets.QTableWidget(len(figures), 1 + len(_LABELS))
        self.options.setAccessibleName("按保存图的顺序明确选择交付格式")
        self.options.setHorizontalHeaderLabels(["已保存的准确原图"] + list(_LABELS.values()))
        self.options.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.options.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for row, figure in enumerate(figures):
            token = figure.revision
            item = QtWidgets.QTableWidgetItem(f"{row + 1:02d} · {figure.title} · r{token.revision}")
            item.setToolTip(f"{token.plot_id}\n科学 SHA-256：{token.scientific_hash}\n样式 SHA-256：{token.presentation_hash}")
            self.options.setItem(row, 0, item)
            choices = {}
            for index, (kind, label) in enumerate(_LABELS.items(), 1):
                box = QtWidgets.QCheckBox()
                box.setAccessibleName(f"{figure.title} · {label}")
                box.toggled.connect(self._refresh)
                self.options.setCellWidget(row, index, box)
                choices[kind] = box
            self.checks.append(choices)
        layout.addWidget(self.options, 2)
        self.scope = QtWidgets.QLabel("VSZ 是含绘图所需数据的独立可编辑 Veusz 文件。绘图 CSV 是图层坐标；原始行只含该图用过的记录，并绑定同一份 PDF。不会复制完整原件或工程。")
        self.scope.setWordWrap(True)
        layout.addWidget(self.scope)
        folder = QtWidgets.QHBoxLayout()
        self.choose = QtWidgets.QPushButton("指定一个新的输出文件夹…")
        self.choose.setAutoDefault(False)
        self.choose.clicked.connect(self._choose)
        self.destination = QtWidgets.QLineEdit()
        self.destination.setReadOnly(True)
        self.destination.setAccessibleName("确切的新输出文件夹")
        folder.addWidget(self.choose)
        folder.addWidget(self.destination, 1)
        layout.addLayout(folder)
        self.manifest = QtWidgets.QPlainTextEdit()
        self.manifest.setAccessibleName("按出版顺序显示的准确文件名和回执")
        self.manifest.setReadOnly(True)
        layout.addWidget(self.manifest, 3)
        self.status = QtWidgets.QLabel()
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        actions = QtWidgets.QHBoxLayout()
        self.inspect = QtWidgets.QPushButton("核对原任务回执")
        self.resume = QtWidgets.QPushButton("继续原任务")
        self.cancel = QtWidgets.QPushButton("关闭")
        self.publish = QtWidgets.QPushButton("按清单出版")
        for item, action in ((self.inspect, self._inspect), (self.resume, self._resume), (self.cancel, self.reject),
                             (self.publish, self._publish)):
            item.setAutoDefault(False)
            item.clicked.connect(action)
            actions.addWidget(item)
        layout.addLayout(actions)
        self.inspect.setEnabled(False)
        self.resume.setEnabled(False)
        self._refresh()

    def _choose(self) -> None:
        chosen, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "指定一个新的出版文件夹", str(self._path.with_name(self._path.stem + " - 出版")), "",
            options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
        if chosen:
            self._out = Path(chosen)
            self.destination.setText(chosen)
            self._refresh()

    def _selected(self, row: int) -> list[str]:
        return [kind for kind, choice in self.checks[row].items() if choice.isChecked()]

    def _row_files(self, index: int, formats: list[str]) -> list[str]:
        from sciplot_core.task_paper_contract import archive_paper_artifact_name

        figure = self._figures[index]
        stem = paper_stem(index + 1, {"label": figure.label})
        result = []
        for kind in formats:
            if kind == "plotted_csv":
                plot_id = figure.revision.plot_id
                if plot_id not in self._files:
                    self._files[plot_id] = figure.plotted_files()
                result.extend(archive_paper_artifact_name(stem, kind, filename) for filename in self._files[plot_id])
            else:
                result.append(archive_paper_artifact_name(stem, kind))
        return result

    def _refresh(self) -> None:
        lines, complete = [], True
        self.status.clear()
        try:
            for row, (figure, choices) in enumerate(zip(self._figures, self.checks, strict=True)):
                source = choices["source_data"]
                available = figure.source_data and choices["pdf"].isChecked()
                source.setEnabled(available)
                source.setToolTip("与同一份 PDF 一起交付已核对的原始行。" if available else
                                  "需选择 PDF，且这张图必须有可逐行追溯的已封存原始记录。")
                if not available:
                    with QtCore.QSignalBlocker(source):
                        source.setChecked(False)
                formats = self._selected(row)
                complete &= bool(formats)
                files = self._row_files(row, formats)
                lines.append(f"{row + 1:02d} · {figure.title} · r{figure.revision.revision}\n  "
                             + ("\n  ".join(files) if files else "未指定格式"))
        except _ERRORS as error:
            self.status.setText(str(error))
            complete = False
        self.manifest.setPlainText("\n\n".join(lines))
        self.publish.setEnabled(complete and self._out is not None)

    def _request(self) -> dict[str, Any]:
        return normalize_archive_paper_request({
            "version": 1, "title": "Selected figures: " + self._path.stem[:150],
            "project_file": str(self._path), "expected_project_id": self._project_id, "out": str(self._out),
            "items": [{"plot_id": fig.revision.plot_id, "label": fig.label, "expected_revision": fig.revision.to_payload(),
                       "formats": self._selected(index)} for index, fig in enumerate(self._figures)],
        })

    def _publish(self) -> None:
        from sciplot_core.task_papers import start_paper

        try:
            request = self._request()
            root = archive_paper_checkpoint(request)
            result = start_paper(request, paper_dir=root)
        except _ERRORS as error:
            self.status.setText(f"未出版：{error}")
            return
        self._receipt = root
        self._reviewed = self.manifest.toPlainText()
        self.options.setEnabled(False)
        self.choose.setEnabled(False)
        self.publish.setEnabled(False)
        self.inspect.setEnabled(True)
        self._show_result(result)

    def _show_result(self, result: dict[str, Any]) -> None:
        ready = result.get("ready_to_use") is True
        blocker = result.get("blocker", {})
        self.resume.setEnabled(not ready and result.get("source_versions_current") is True
                               and blocker.get("reason_code") != "paper_delivery_changed")
        if ready:
            items = result["result"]["items"]
            files = [record["relative_path"] for item in items for record in item["exports"]]
            self.outcome = f"已出版 {len(items)} 张图、{len(files)} 个文件：{result['out']}"
            self.manifest.setPlainText("\n".join(files) + f"\n\n共同回执：{result['paper_dir']}")
        else:
            problem = blocker.get("message", "原任务尚未完成。")
            self.outcome = f"未确认出版：{problem}"
            self.manifest.setPlainText(f"{self._reviewed}\n\n共同回执：{result['paper_dir']}")
        self.status.setText(self.outcome)

    def _inspect(self) -> None:
        from sciplot_core.task_papers import inspect_paper

        self._check(inspect_paper)

    def _resume(self) -> None:
        from sciplot_core.task_papers import resume_paper

        self._check(resume_paper)

    def _check(self, action: Callable[[Path], dict[str, Any]]) -> None:
        assert self._receipt is not None
        try:
            self._show_result(action(self._receipt))
        except _ERRORS as error:
            self.status.setText(f"未能核对原任务：{error}")


def publish_catalogue_selection(parent: QtWidgets.QWidget, path: Path, record: dict[str, Any],
                                selected: list[str]) -> str:
    from sciplot_core.plot_engine.managed_delivery_data import capture_archived_plot_data, plotted_dataset_csv_names
    from sciplot_core.project_lifecycle.context import repository_scope
    from sciplot_core.project_lifecycle.managed_application import managed_task_application

    if not 1 <= len(selected) <= 32:
        raise ValueError("每次明确选择 1 至 32 张已保存的图。")
    labels = {row["plot_id"]: row["name"] or row["label"] for row in record["items"]}
    with project_file_read_session(path) as session, closing(managed_task_application()) as service:
        if (session.project_id, session.opened_generation) != (record["project_id"], record["generation"]):
            raise ValueError("图目录已更新。请重新打开后选择要出版的准确修订。")
        entries = saved_project_file_entries(session)

        def filenames(owner: Any, document: dict[str, Any]) -> tuple[str, ...]:
            with repository_scope(service.repository, capabilities=service.capabilities):
                data = capture_archived_plot_data(session, owner, document, service.backend)
            if data is None:
                raise ValueError("这张图没有可预先核对的已封存绘图数据。请选择其他已验证的交付格式。")
            return plotted_dataset_csv_names(data)

        figures = []
        for pos, plot_id in enumerate(selected, 1):
            owner, document = saved_project_file_figure(session, plot_id, exact_plot_id=True, entries=entries)
            figures.append(_Figure(labels[plot_id], f"F{pos:02d}", RevisionToken.of(document),
                                   supports_figure_source_data(document),
                                   lambda owner=owner, document=document: filenames(owner, document)))
        dialog = CataloguePublication(parent, session.path, session.project_id, figures)
        try:
            dialog.exec()
            return dialog.outcome
        finally:
            dialog.deleteLater()
