"""Exercise measured peak review through actual Qt and a cold Official Daily connection."""

from contextlib import suppress
from hashlib import sha256
import os
from pathlib import Path
import signal
import sys

import pytest


@pytest.mark.comprehensive
def test_native_peak_editor_and_official_daily_share_one_saved_anchor(tmp_path, monkeypatch):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PyQt6 import QtCore, QtTest, QtWidgets
    import pymupdf
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_editor import _run

    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_dialogs import NativePairReview
    from sciplot_core.plot_editor_peaks import ArchivePeakEditor
    from sciplot_core.plot_ir.figure_document import figure_spec
    from sciplot_core.plot_protocol.paths import read_owner
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure

    source = tmp_path / "Original DSC.csv"
    source.write_text("Temperature,Heat Flow\nC,W/g\n9-4001,9-4001\n"
                      "100,0\n112.5,0.05\n125,0.30\n137.5,-0.08\n150,0.05\n162.5,0.25\n175,0.11\n187.5,0.0\n")
    original_sha = sha256(source.read_bytes()).hexdigest()
    archive = tmp_path / "Offline peak review.sciplot"
    response, _ = _run("task", "create", source, "--rule", "dsc_curve", "--x", "temperature", "--y", "heat_flow",
                       "--project-file", archive, "--task-dir", tmp_path / "task", "--full")
    plot_id = response["result"]["plot_id"]
    source.unlink()

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(archive, socket_path=None, timeout=75, figure_id=plot_id)
    window.show()
    errors = []
    initial = archive.read_bytes()
    with project_file_figure(archive, plot_id) as (_, _, stored):
        original_scales = figure_spec(stored)["scales"]
    buttons = QtWidgets.QDialogButtonBox.StandardButton

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def schedule(operation):
        def drive():
            dialog = app.activeModalWidget()
            try:
                operation(dialog)
            except Exception as exc:
                errors.append(exc)
                if dialog is not None:
                    dialog.reject()
                if (active := app.activeModalWidget()) is not None:
                    active.reject()
        QtCore.QTimer.singleShot(0, drive)

    def review(dialog, *, save, text, before):
        assert isinstance(dialog, NativePairReview)
        assert archive.read_bytes() == before
        assert text in dialog.detail.toPlainText()
        assert not dialog.before.pixmap().isNull() and not dialog.after.pixmap().isNull()
        assert dialog.before.pixmap().toImage() != dialog.after.pixmap().toImage()
        click(dialog.save if save else dialog.buttons.button(buttons.Cancel))

    def add(dialog):
        assert isinstance(dialog, ArchivePeakEditor)
        dialog.minimum.setText("115")
        dialog.maximum.setText("175")
        click(dialog.observe)
        assert dialog.candidate.count() == 2, dialog.feedback.text()
        first = dialog.candidate.currentData()
        assert first["x"] == 125 and first["y"] == .30
        detail = dialog.evidence.toPlainText()
        assert original_sha in detail and "X 行 5 = 125" in detail and "Y 行 5 = 0.3" in detail
        dialog.text.setText("Peak 125")
        dialog.dx.setText("6")
        dialog.dy.setText("4")
        schedule(lambda child: review(child, save=False, text="Peak 125", before=initial))
        click(dialog.review)
        assert not errors and archive.read_bytes() == initial
        assert "未保存此次" in dialog.feedback.text(), dialog.feedback.text()
        schedule(lambda child: review(child, save=True, text="Peak 125", before=initial))
        click(dialog.review)
        if not dialog.result():
            raise AssertionError(dialog.feedback.text())

    def edit(dialog):
        assert isinstance(dialog, ArchivePeakEditor)
        before = archive.read_bytes()
        dialog.operation.setCurrentIndex(dialog.operation.findData("edit"))
        old = dialog.annotation.currentData()
        assert old["text"] == "Peak 125" and old["offset_mm"] == [6, 4]
        dialog.text.setText("Reviewed 125")
        schedule(lambda child: review(child, save=True, text="Reviewed 125", before=before))
        click(dialog.review)
        if not dialog.result():
            raise AssertionError(dialog.feedback.text())

    def peak_action():
        [menu] = [item.menu() for item in window.menuBar().actions() if item.text() == "实测峰"]
        [action] = menu.actions()
        return action

    try:
        action = peak_action()
        window.label.setModified(True)
        action.trigger()
        assert "草稿" in window.status.text() and archive.read_bytes() == initial
        window.label.setModified(False)
        schedule(add)
        action.trigger()
        assert not errors, errors
        assert window.summary["revision"] == 1 and archive.read_bytes() != initial, window.status.text()
        window.close()
        window = PlotEditor(archive, socket_path=None, timeout=75, figure_id=plot_id)
        window.show()
        assert window.summary["revision"] == 1
        bound_science = window.summary["scientific_hash"]
        schedule(edit)
        peak_action().trigger()
        assert not errors, errors
        assert window.summary["revision"] == 2, window.status.text()
        assert window.summary["scientific_hash"] == bound_science
        with project_file_figure(archive, plot_id) as (_, _, stored):
            assert figure_spec(stored)["scales"] == original_scales
        exact = window.summary["revision_token"].to_payload()
        before_daily = archive.read_bytes()

        async def inspect_and_publish(parameters):
            async with Client(stdio_client(parameters, errlog=sys.__stderr__), read_timeout_seconds=90) as client:
                target = {"target": str(archive), "figure_id": plot_id}
                pins = {"expected_project_id": window.summary["project_id"], "expected_revision": exact}
                current = await _call(client, "sciplot_project_open", {**target, "description": {"scope": "summary", **pins}})
                assert current["current_revision"] == exact
                [annotation] = current["peak_annotations"]
                assert annotation["text"] == "Reviewed 125" and annotation["x"] == 125 and annotation["y"] == .30
                anchor = annotation["observed_peak"]
                assert anchor["source"]["x"]["sha256"] == original_sha
                peaks = await _call(client, "sciplot_project_open", {**target, "description": {
                    "scope": "observed_peaks", "target": anchor["layer_id"], "polarity": "maximum",
                    "window": {"min": 115, "max": 175, "unit": current["observed_peak_targets"][anchor["layer_id"]]["x_unit"]},
                    **pins,
                }})
                assert peaks["candidates"][0]["point_index"] == anchor["point_index"]
                return await _call(client, "sciplot_plot_export", {"plot": str(archive), "handoff": {
                    "plot_id": plot_id, "revision": 2, "output_dir": str(tmp_path / "paper"), "formats": ["pdf"], **pins,
                }})

        with socket_directory(prefix="sp-e13-", endpoints=("e.sock",)) as directory:
            socket = Path(directory) / "e.sock"
            monkeypatch.setenv("SCIPLOT_ENGINE_SOCKET", str(socket))
            try:
                publication = anyio.run(inspect_and_publish, _parameters(cli=True, profile="daily"))
            finally:
                with suppress(OSError, TypeError, KeyError):
                    os.kill(read_owner(socket)["pid"], signal.SIGTERM)
        [pdf] = publication["exports"]
        with pymupdf.open(pdf["path"]) as document:
            assert "Reviewed 125" in document[0].get_text() and not document[0].get_images()
        assert archive.read_bytes() == before_daily
    finally:
        window.close()
        app.processEvents()
