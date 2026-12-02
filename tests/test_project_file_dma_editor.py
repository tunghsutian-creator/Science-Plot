"""A real DMA source selection, approved in native Qt, then observed offline through CLI and Daily."""
from contextlib import suppress
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import sys

import pytest


def dma_original(path: Path) -> None:
    import math

    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Actual measured temperature"
    sheet.append(["Temperature", "00 Storage Modulus", "Temperature", "0 Storage Modulus"])
    sheet.append(["K", "kPa", "°C", "GPa"])
    for index in range(13):
        elapsed = (index - (index == 5)) * 5
        y = 0. if index == 0 else -3.611 if index == 11 else 1000. * math.exp(-elapsed / 12.)
        sheet.append([273.15 + elapsed, None if index == 4 else y, elapsed, y * 1e-6])
    hidden = book.create_sheet("Not measured")
    hidden.sheet_state = "veryHidden"
    hidden.append(["UNSELECTED_DMA_PRIVATE", 100001])
    book.save(path)


@pytest.mark.comprehensive
def test_native_dma_workbench_approves_exact_pairs_then_daily_and_cli_observe_offline(tmp_path, monkeypatch):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    import pymupdf
    from PyQt6 import QtCore, QtTest, QtWidgets
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_editor import _run, _state

    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_sources import SourceWorkbench
    from sciplot_core.plot_protocol.paths import read_owner
    from sciplot_core.project_lifecycle.project_file_catalog import project_file_catalog
    from sciplot_core.project_lifecycle.project_file_summary import project_file_summary

    original = tmp_path / "Measured DMA.xlsx"
    dma_original(original)
    source_sha = sha256(original.read_bytes()).hexdigest()
    archive = tmp_path / "Initial.sciplot"
    seed = tmp_path / "anchor.csv"
    seed.write_text("Time,Mass\ns,%\nBaseline,Baseline\n1,35\n3,38\n5,40\n")
    _run("task", "create", seed, "--x", "time", "--y", "mass", "--project-file", archive,
         "--task-dir", tmp_path / "seed task")
    before = project_file_catalog(archive)
    capture = tmp_path / "capture.json"
    capture.write_text(json.dumps({"mode": "plan", "paths": [str(original)], "expected_project_id": before["project_id"],
                                  "expected_generation": before["generation"], "idempotency_key": "synthetic-dma-original"}))
    planned, _ = _run("project", "source-capture", archive, "--request", capture)
    capture.write_text(json.dumps(planned["apply_request"]))
    _run("project", "source-capture", archive, "--request", capture)
    seed.unlink()
    original.rename(tmp_path / "Original now offline.xlsx")
    archive = archive.rename(tmp_path / "Moved before scientific append.sciplot")
    before = project_file_catalog(archive)
    untouched, = before["items"]
    sibling_token = project_file_summary(archive, untouched["plot_id"])["revision_token"]
    sequence = _state(archive)[0]
    pristine = archive.read_bytes()

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    editor = PlotEditor(archive, socket_path=None, timeout=75)
    editor.show()
    errors, observed, selected = [], {}, {}
    [source_workbench] = [widget for widget in editor.findChildren(QtWidgets.QPushButton) if widget.text() == "项目原始数据…"]
    mouse = QtCore.Qt.MouseButton.LeftButton

    def click(widget):
        QtTest.QTest.mouseClick(widget, mouse)

    def schedule(action):
        def inspect():
            dialog = app.activeModalWidget()
            try:
                action(dialog)
            except Exception as error:
                errors.append(error)
                if dialog:
                    dialog.reject()
        QtCore.QTimer.singleShot(0, inspect)

    def approve(dialog, yes):
        assert dialog.windowTitle() == "核对原始选区并保存新图"
        text = "\n".join(label.text() for label in dialog.findChildren(QtWidgets.QLabel))
        assert all(mark in text for mark in ("DMA 实测温度", "列 0", "列 1", "列 2", "列 3", "K → °C", "kPa → MPa", "GPa → MPa",
                                            "有效测点 12 · 缺测 1", "有效测点 13 · 缺测 0", source_sha)), text
        assert "UNSELECTED_DMA_PRIVATE" not in text and archive.read_bytes() == pristine
        assert "[2, 15)" in text and "00" in text
        controls = dialog.findChild(QtWidgets.QDialogButtonBox)
        option = QtWidgets.QDialogButtonBox.StandardButton
        click(controls.button(option.Save if yes else option.Cancel))

    def workbench(work):
        assert isinstance(work, SourceWorkbench)
        index = next(i for i in range(1, work.sources.count()) if work.sources.itemData(i)["sha256"] == source_sha)
        work.sources.setCurrentIndex(index)
        selected.update(source_id=work.sources.currentData()["source_id"], sha256=source_sha)
        work.sheets.setCurrentIndex(next(i for i in range(1, work.sheets.count())
                                         if work.sheets.itemData(i)["sheet"] == "Actual measured temperature"))
        work.windows_input.setText("0:7,13:15")
        click(work.read)
        assert work.windows_box.count() == 2 and work.blocks.count() >= 1
        work.tabs.setCurrentIndex(1)
        work.rule.setCurrentIndex(work.rule.findData("dma_temperature_sweep"))
        assert work.blocks.count() == 2, work.feedback.text()
        work.blocks.selectAll()
        assert not work.spectrum.isEnabled() and not work.add.isEnabled()
        for row, (x, y) in enumerate(((0, 1), (2, 3))):
            for slot, value in ((1, x), (2, y)):
                choice = work.axes.cellWidget(row, slot)
                choice.setCurrentIndex(choice.findData(value))
        assert work.add.isEnabled()
        first_x, first_y = work.axes.cellWidget(0, 1), work.axes.cellWidget(0, 2)
        first_x.setCurrentIndex(first_x.findData(1))
        assert not work.add.isEnabled()
        first_y.setCurrentIndex(first_y.findData(0))
        assert work.add.isEnabled()
        fail_safe = QtCore.QTimer(work)
        fail_safe.setSingleShot(True)
        fail_safe.timeout.connect(lambda: app.activeModalWidget().reject())
        fail_safe.start(0)
        click(work.add)
        fail_safe.stop()
        assert "未保存图" in work.feedback.text() and archive.read_bytes() == pristine
        first_x.setCurrentIndex(first_x.findData(0))
        first_y.setCurrentIndex(first_y.findData(1))
        schedule(lambda dialog: approve(dialog, False))
        click(work.add)
        assert "已取消" in work.feedback.text() and archive.read_bytes() == pristine
        schedule(lambda dialog: approve(dialog, True))
        click(work.add)
        assert work.receipt and work.receipt["status"] == "saved", work.feedback.text()
        observed.update(work.receipt)

    try:
        schedule(workbench)
        click(source_workbench)
        assert not errors, errors
        assert editor.figure_id == observed["plot_id"], editor.status.text()
        assert editor.viewer.__class__.__module__ == "veusz.windows.plotwindow"
        assert not editor.viewer.pixmapitem.pixmap().isNull()
    finally:
        editor.close()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    after = project_file_catalog(archive)
    assert _state(archive)[0] == sequence + 1 and after["items"][0]["plot_id"] == untouched["plot_id"]
    assert project_file_summary(archive, untouched["plot_id"])["revision_token"] == sibling_token
    project = after["project_id"]
    offline = archive.rename(tmp_path / "Moved again after save.sciplot")
    pristine = offline.read_bytes()
    figure = observed["plot_id"]
    summary, _ = _run("plot", "open", offline, "--figure", figure, "--scope", "summary")
    token = summary["revision_token"]
    targets = summary["curve_trace_targets"]
    layer, = [key for key, entry in targets.items() if entry["sample"] == "00"]
    token_file = tmp_path / "token.json"
    token_file.write_text(json.dumps(token))
    trace, _ = _run("plot", "open", offline, "--figure", figure, "--scope", "curve_trace", "--target-id", layer,
                    "--project-id", project, "--revision-token", token_file, "--point-start", 0, "--point-end", 13)
    points = trace["points"]
    assert len(points) == 13
    assert points[0]["mapped"] == {"x": 0., "y": 0.}
    assert points[4]["original"]["y"]["row_index"] == 6 and points[4]["mapped"]["y"] is None
    assert points[4]["missing_coordinates"] == ["y"]
    assert points[11]["mapped"]["y"] == pytest.approx(-.003611)
    assert points[4]["mapped"]["x"] == points[5]["mapped"]["x"]

    output = tmp_path / "One selected publication"

    async def daily(params):
        async with Client(stdio_client(params, errlog=sys.__stderr__), read_timeout_seconds=90) as client:
            source = await _call(client, "sciplot_project_file_sources", {"target": str(offline), "query": {
                **selected, "sheet": "Actual measured temperature", "rule_id": "dma_temperature_sweep",
            }})
            assert [block["sample"] for block in source["blocks"]] == ["00", "0"]
            assert [[column["index"] for column in block["columns"]] for block in source["blocks"]] == [[0, 1], [2, 3]]
            exact = await _call(client, "sciplot_project_open", {
                "target": str(offline), "figure_id": figure, "description": {
                    "scope": "curve_trace", "target": layer, "point_start": 0, "point_end": 13,
                    "expected_project_id": project, "expected_revision": token,
                },
            })
            assert exact == trace
            receipt = await _call(client, "sciplot_paper_start", {"paper_dir": str(tmp_path / "paper state"), "request": {
                "version": 1, "title": "Measured DMA", "project_file": str(offline), "expected_project_id": project,
                "out": str(output), "items": [{"plot_id": figure, "label": "DMA", "expected_revision": token,
                                             "formats": ["pdf", "source_data", "editable_vsz"]}],
            }})
            assert receipt["ready_to_use"], receipt
            return receipt

    with socket_directory(prefix="sp-e19-", endpoints=("e.sock",)) as directory:
        socket = Path(directory) / "e.sock"
        monkeypatch.setenv("SCIPLOT_ENGINE_SOCKET", str(socket))
        try:
            receipt = anyio.run(daily, _parameters(cli=True, profile="daily"))
        finally:
            with suppress(OSError, TypeError, KeyError):
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)
    cli_receipt, _ = _run("task", "paper", "inspect", receipt["paper_dir"])
    assert cli_receipt == receipt and offline.read_bytes() == pristine
    assert sorted(path.suffix for path in output.iterdir()) == [".csv", ".pdf", ".vsz"]
    source_csv, = output.glob("*.csv")
    pdf_path, = output.glob("*.pdf")
    csv = source_csv.read_text()
    assert source_sha in csv and sha256(pdf_path.read_bytes()).hexdigest() in csv
    assert str(original) not in csv and "UNSELECTED_DMA_PRIVATE" not in csv
    with pymupdf.open(pdf_path) as pdf:
        [page] = pdf
        assert page.get_drawings() and not page.get_images()
        assert "Temperature (°C)" in page.get_text() and "Storage Modulus (MPa)" in page.get_text()
