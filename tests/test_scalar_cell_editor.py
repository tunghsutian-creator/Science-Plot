"""Real worksheet → scoped native Qt review → exact read-only historical cells."""

from contextlib import closing
import json
import sys

import pytest


@pytest.mark.comprehensive
def test_workbook_scalar_editor_review_and_exact_offline_cell_inspection(tmp_path, monkeypatch):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from openpyxl import Workbook
    from PyQt6 import QtCore, QtWidgets, QtTest
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_editor import _run

    from sciplot_core import plot_editor_presentation
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_dialogs import archive_review_image
    from sciplot_core.plot_editor_history import ArchiveHistoryObservation
    from sciplot_core.plot_editor_presentation import ArchivePresentationDraft, SCALAR_COLOR_RANGE
    from sciplot_core.plot_editor_scalar import ScalarCellInspector
    from sciplot_core.plot_engine.service import PlotService

    monkeypatch.setenv("HOME", str(tmp_path / "synthetic home"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "synthetic cache"))
    path = tmp_path / "Physical scalar data.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Measured field A"
    sheet.append(["X", "Do not include", "Y", "Stress"])
    sheet.append(["mm", "s", "mm", "Pa"])
    for y in reversed(range(3)):
        for x in reversed(range(4)):
            if (x, y) == (2, 2):
                continue
            z = None if (x, y) == (0, 0) else 0 if (x, y) == (1, 0) else x + 4 * y
            sheet.append([x, "UNSELECTED_COLUMN", y, z])
    hidden = book.create_sheet("Private hidden")
    hidden.sheet_state = "veryHidden"
    hidden.append(["UNSELECTED_WORKSHEET", 9276500])
    book.save(path)
    book.close()
    digest = file_sha256(path)

    def payload(name, value):
        request = tmp_path / f"{name}.json"
        request.write_text(json.dumps(value))
        return request

    archive = tmp_path / "True workbook field.sciplot"
    created, _ = _run("task", "start", "--request", payload("workbook request", {
        "version": 1, "action": "create", "source": str(path), "project_file": str(archive),
        "heatmap": {"table_selection": {"sheet": "Measured field A", "header_rows": [0], "unit_row": 1,
                                        "data_start_row": 2, "data_end_row": 13},
                    "column_indices": {"x": 0, "y": 2, "z": 3},
                    "grid": {"x_values": [0, 1, 2, 3], "y_values": [0, 1, 2]}}}),
        "--task-dir", tmp_path / "workbook task")
    plot = created["result"]["plot_id"]
    project = created["result"]["project_id"]
    path.unlink()
    archive = archive.rename(tmp_path / "Relocated workbook field.sciplot")
    initial = archive.read_bytes(), archive.stat().st_ino

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    editor = PlotEditor(archive, socket_path=None, timeout=75, figure_id=plot)
    editor.show()
    r0 = editor.summary["revision_token"].to_payload()
    [mark] = [key for key, target in editor.summary["edit_targets"].items() if SCALAR_COLOR_RANGE in target["properties"]]
    [cell_menu] = [action for menu in editor.menuBar().actions() if menu.text() == "标量图"
                   for action in menu.menu().actions()]
    assert editor.summary["scalar_cell_report"]["targets"][mark]["grid_shape"] == [3, 4]
    assert cell_menu.isVisible() and cell_menu.isEnabled()
    bits = QtWidgets.QDialogButtonBox.StandardButton
    failures, plans = [], []
    real_intent = plot_editor_presentation.project_file_intent

    def capture(*args, **kwargs):
        plan = real_intent(*args, **kwargs)
        if plan["status"] == "needs_review":
            plans.append(plan)
        return plan

    monkeypatch.setattr(plot_editor_presentation, "project_file_intent", capture)

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def later(action):
        def guarded():
            dialog = app.activeModalWidget()
            try:
                action(dialog)
            except BaseException as exc:
                failures.append(exc)
                for active in (app.activeModalWidget(), dialog):
                    if active:
                        active.reject()
        QtCore.QTimer.singleShot(0, guarded)

    def cells(dialog, revision, range_line):
        assert isinstance(dialog, ScalarCellInspector) and f"r{revision}" in dialog.windowTitle()
        try:
            for row, column, expected in ((0, 0, "Z 缺测"), (2, 2, "没有原始行"), (0, 1, "0.0 Pa")):
                dialog.row.setValue(row)
                dialog.column.setValue(column)
                click(dialog.peek)
                actual = dialog.details.toPlainText()
                assert expected in actual, actual
                assert range_line in actual and "Measured field A" in actual and digest in actual, actual
                assert "UNSELECTED" not in actual
                assert ("原始物理行" in actual) == (expected != "没有原始行")
        finally:
            dialog.reject()

    rival = []

    def check_preview(dialog, action):
        plan = plans[-1]
        assert plan["property"] == SCALAR_COLOR_RANGE
        assert plan["after"] == [1.0, 9.0]
        assert plan["target_context"]["unit"] == "Pa"
        expected = archive_review_image(plan["preview"]).scaled(
            600, 500, QtCore.Qt.AspectRatioMode.KeepAspectRatio)
        [image] = [pix for label in dialog.findChildren(QtWidgets.QLabel)
                   if (pix := label.pixmap()) is not None and not pix.isNull()]
        assert image.toImage() == expected.toImage()
        if action == "race":
            with closing(PlotService()) as service:
                competing = service.intent(archive, {"mode": "apply", "plot_id": plot, "base_revision": 0,
                    "expected_project_id": project, "expected_revision": r0,
                    "idempotency_key": "competing-axis-label", "property": "axis.label", "target_id": "axis:x",
                    "value": "Other verified axis edit"})
            assert competing["revision"] == 1
            rival.append((archive.read_bytes(), archive.stat().st_ino))
        click(dialog.findChild(QtWidgets.QDialogButtonBox).button(bits.Cancel if action == "cancel" else bits.Save))

    def draft_flow(draft, action):
        assert isinstance(draft, ArchivePresentationDraft)
        draft.target.setCurrentIndex(draft.target.findData(mark))
        draft.prop.setCurrentIndex(draft.prop.findData(SCALAR_COLOR_RANGE))
        assert "Pa" in draft.viewport.text()
        draft.value.setText("9, 1")
        click(draft.add_edit)
        assert draft.pending.count() == 0
        draft.value.setText("1, 9")
        click(draft.add_edit)
        assert draft.pending.count() == 1
        later(lambda dialog: check_preview(dialog, action))
        click(draft.review)
        assert plans, draft.message.text()
        if action == "cancel":
            assert (archive.read_bytes(), archive.stat().st_ino) == initial
        if action == "race":
            assert "未保存" in draft.message.text() and (archive.read_bytes(), archive.stat().st_ino) == rival[-1]
        if action != "save":
            click(draft.close_draft)

    def forbid_native(*_args, **_kwargs):
        raise AssertionError("Bound scalar-cell observation must not invoke native rendering.")

    try:
        with monkeypatch.context() as pure:
            pure.setattr(ManagedVeuszCompiler, "_run", forbid_native)
            later(lambda dialog: cells(dialog, 0, "颜色范围 0 到 11 Pa"))
            cell_menu.trigger()
        assert not failures, failures
        for action in ("cancel", "race"):
            later(lambda draft, keep=action: draft_flow(draft, keep))
            click(editor.presentation)
            assert not failures, failures
        click(editor.refresh)
        assert editor.summary["revision"] == 1
        later(lambda draft: draft_flow(draft, "save"))
        click(editor.presentation)
        assert not failures, failures
        latest = editor.summary["revision_token"].to_payload()
        assert latest["revision"] == 2 and latest["scientific_hash"] == r0["scientific_hash"]
        unchanged = archive.read_bytes(), archive.stat().st_ino

        with monkeypatch.context() as pure:
            pure.setattr(ManagedVeuszCompiler, "_run", forbid_native)
            later(lambda dialog: cells(dialog, 2, "颜色范围 1 到 9 Pa"))
            cell_menu.trigger()
        assert not failures, failures
        [history] = [action for menu in editor.menuBar().actions() if menu.text() == "历史"
                     for action in menu.menu().actions()]
        monkeypatch.setattr(QtWidgets.QInputDialog, "getItem",
                            lambda *args, **_kwargs: (next(text for text in args[3] if text.startswith("r0 ·")), True))

        def historical(dialog):
            assert isinstance(dialog, ArchiveHistoryObservation)
            later(lambda inner: cells(inner, 0, "颜色范围 0 到 11 Pa"))
            click(dialog.scalar_cells)
            dialog.reject()

        later(historical)
        history.trigger()
        assert not failures, failures
        proofs = []
        for revision, span in ((r0, [0, 11]), (latest, [1, 9])):
            window = {"row_start": 0, "row_end": 3, "column_start": 0, "column_end": 4}
            args = {"target": str(archive), "figure_id": plot, "description": {"scope": "scalar_cells",
                    "target": mark, "expected_project_id": project, "expected_revision": revision, "cell_window": window}}
            cli, _ = _run("plot", "open", archive, "--figure", plot, "--direct", "--scope", "scalar_cells",
                          "--target-id", mark, "--project-id", project,
                          "--revision-token", payload(f"revision {revision['revision']}", revision), "--cell-window", 0, 3, 0, 4)

            proofs.append((args, cli))
            assert cli["color_range"] == span and cli["source"]["sha256"] == digest
            assert {cell["status"] for cell in cli["cells"]} == {"measured", "blank_z", "unobserved"}
            cell = next(row for row in cli["cells"] if (row["row_index"], row["column_index"]) == (0, 1))
            assert cell["raw"]["z"] == 0 and cell["display"]["z"] == span[0]
        async def official():
            async with Client(stdio_client(_parameters(cli=True, profile="daily"), errlog=sys.__stderr__),
                              read_timeout_seconds=75) as client:
                for arguments, cli in proofs:
                    assert await _call(client, "sciplot_project_open", arguments) == cli

        anyio.run(official)
        assert (archive.read_bytes(), archive.stat().st_ino) == unchanged
    finally:
        editor.close()
        editor.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
