"""Exercise the catalogue's actual modal controls and native reviewed archive save."""

import pytest


@pytest.mark.comprehensive
def test_native_qt_catalogue_categorical_two_figure_cancel_review_save(tmp_path, monkeypatch):
    from PyQt6 import QtCore, QtWidgets
    from openpyxl import Workbook
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.plot_editor_catalog import CatalogDialog
    from sciplot_core.plot_editor_dialogs import NativePairReview
    from sciplot_core.project_lifecycle.project_file_catalog import project_file_catalog
    from sciplot_core.project_lifecycle.project_file_summary import project_file_summary
    from test_task_ordinary_categorical_native import _cli, _request

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    path = tmp_path / "both.sciplot"
    plots = []
    for i, mode in enumerate(("given_values", "mean_sample_sd_n")):
        source = tmp_path / f"{mode}.xlsx"
        wb = Workbook()
        sheet = wb.active
        sheet.title = "Run"
        sheet.append(["Sample", "Condition", "Strength (MPa)"])
        for j, sample in enumerate(("A", "B", "C")):
            for k, cond in enumerate(("wet", "dry")):
                for rep in range(i + 1):
                    sheet.append([sample, cond, 3 + j * 2 + k + rep])
        wb.save(source)
        binding = {"mode": mode, "source_sha256": file_sha256(source), "sample_column": 0, "condition_column": 1,
                   "value_columns": [{"column_index": 2}], "table_selection": {"sheet": "Run", "header_rows": [0],
                       "data_start_row": 1, "data_end_row": sheet.max_row}}
        target = {"project_file": str(path)} if not i else {"append_to": str(path), "expected_generation": generation}
        req = _request(tmp_path, source, binding, **target)
        result = _cli("task", "start", "--request", req, "--task-dir", tmp_path / mode)["result"]
        plots.append(result["plot_id"])
        generation = result["generation"]

    def read(plot):
        summary = project_file_summary(path, plot)
        return summary, next(info["categorical_display"]["current"] for info in summary["edit_targets"].values()
                             if "categorical_display" in info)

    record = project_file_catalog(path)
    original = path.read_bytes()
    state = {"approve": False, "reviews": 0}
    def drive_modal(dialog):
        if isinstance(dialog, NativePairReview):
            assert not dialog.save.isEnabled()
            for j in range(2):
                dialog.choices.setCurrentIndex(j)
                assert not dialog.after.pixmap().isNull() and not dialog.before.pixmap().isNull()
                assert "Fresh" in dialog.detail.toPlainText()
            assert dialog.save.isEnabled()
            state["reviews"] += 1
            action = QtWidgets.QDialogButtonBox.StandardButton.Save if state["approve"] else QtWidgets.QDialogButtonBox.StandardButton.Cancel
            dialog.buttons.button(action).click()
            return
        tabs = dialog.findChild(QtWidgets.QTabWidget)
        assert tabs.count() == 2
        for j in range(2):
            tab = tabs.widget(j)
            fields = {f.accessibleName(): f for f in tab.findChildren(QtWidgets.QLineEdit)}
            fields["样品 A · 显示名"].setText("Fresh")
            fields["wet · 颜色"].setText("#336699")
            combos = {f.accessibleName(): f for f in tab.findChildren(QtWidgets.QComboBox)}
            if "wet · 标记" in combos:
                combos["wet · 标记"].setCurrentText("diamond")
                combos["wet · 填充"].setCurrentText("open")
        dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.StandardButton.Ok).click()

    native_exec = QtWidgets.QDialog.exec
    def handle_modal(dialog):
        errors = []
        def on_open():
            try:
                drive_modal(dialog)
            except Exception as error:
                errors.append(error)
                dialog.reject()
        QtCore.QTimer.singleShot(0, on_open)
        result = native_exec(dialog)
        if errors:
            raise errors[0]
        return result

    monkeypatch.setattr(QtWidgets.QDialog, "exec", handle_modal)
    for confirmed in (False, True):
        state["approve"] = confirmed
        editor = CatalogDialog(None, record, lambda _: pytest.fail("Unexpected uncertain save"))
        editor.show()
        editor.figures.selectAll()
        app.processEvents()
        assert editor.category_edit.isEnabled()
        editor.category_edit.click()
        assert "未保存分类图：" not in editor.feedback.text(), editor.feedback.text()
        if not confirmed:
            assert path.read_bytes() == original
        else:
            assert editor.result() == editor.STYLES_FINISHED
        editor.close()
    assert state["reviews"] == 2
    for plot in plots:
        summary, display = read(plot)
        assert summary["revision"] == 1 and summary["generation"] != generation
        assert summary["generation"] == project_file_catalog(path)["generation"]
        assert display["category_aliases"]["A"] == "Fresh"
        wet = next(s for s in display["series_styles"].values() if s["label"] == "wet")
        assert wet["color"] == "#336699"
        if plot == plots[0]:
            assert (wet["marker"], wet["marker_fill_mode"]) == ("diamond", "open")
        else:
            assert "marker" not in wet


def test_selected_figure_stages_sparse_alias_marker_and_legend_without_writing():
    from PyQt6 import QtCore, QtWidgets
    from sciplot_core.plot_editor_presentation import ArchivePresentationDraft

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    state = {"category_aliases": {"P": "Untreated", "Q": "Wet"},
             "series_styles": {"physical:01": {"label": "Series A", "marker": "circle", "marker_fill_mode": "filled",
                                              "color": "#334455"}},
             "legend": {"location": "top-left", "columns": 1}}
    summary = {"edit_targets": {"figure:main": {"label": "Figure 1", "properties": ["categorical.display"],
                                                 "categorical_display": {"current": state}}}}
    submitted = []
    draft = ArchivePresentationDraft(None, summary, lambda edits: (submitted.extend(edits) is None, ""))
    draft.show()
    app.processEvents()
    draft.add_edit.click()
    assert draft.pending.count() == 0
    fields = {field.accessibleName(): field for field in draft.categorical.findChildren(QtWidgets.QWidget)}
    fields["样品 P · 显示名"].setText("Baseline")
    fields["Series A · 标记"].setCurrentText("triangle")
    fields["图例列数"].setValue(2)
    fields["图例位置"].setCurrentText("bottom-right")
    draft.add_edit.click()
    assert not submitted and draft.pending.count() == 1
    item = draft.pending.item(0)
    assert dict(item.data(QtCore.Qt.ItemDataRole.UserRole)["value"]) == {
        "category_aliases": {"P": "Baseline"}, "series_styles": {"physical:01": {"marker": "triangle"}},
        "legend": {"columns": 2, "location": "bottom-right"}}
    assert "Baseline" in item.text() and "自动刻度" not in item.text()
    draft.review.click()
    assert submitted[0]["target_id"] == "figure:main"
