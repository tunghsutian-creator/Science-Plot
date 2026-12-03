"""Share one real five-head correction review between native Qt and Daily."""

from contextlib import suppress
import json
import os
from pathlib import Path
import signal

import pytest


@pytest.mark.comprehensive
def test_native_workbook_review_is_same_five_head_daily_transaction(tmp_path, capsys, monkeypatch):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PyQt6 import QtCore, QtWidgets

    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_dialogs import NativePairReview
    from sciplot_core.plot_editor_sources import SourceWorkbench
    from sciplot_core.plot_protocol.paths import read_owner
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _call, _parameters
    from test_workbook_correction_fixture import make_archive, write_workbook

    archive, _, old, ids, cli = make_archive(tmp_path, 2, capsys)
    fixed = write_workbook(tmp_path / "corrected.xlsx", 2, corrected=True)
    expected = {ids[k] for k in ("RunsB", "RunsC", "Repeat", "DMA", "IR")}
    for name, key in (("main", "RunsB"), ("si", "Repeat"), ("control", "Control")):
        cli("compose","archive-apply",archive,"--page",name,"--operations",json.dumps([
            {"op":"create_page","name":name,"rows":1,"columns":1,"width_mm":110,"height_mm":95},
            {"op":"add_figure","id":"a","plot_id":ids[key],"row":0,"column":0}]))
    before = archive.read_bytes()
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(archive, socket_path=None, timeout=80, figure_id=ids["RunsB"])
    window.show()
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *_a, **_k: (str(fixed), ""))
    handoffs, errors, evidence = [], [], {}

    def schedule(callback):
        def run():
            dialog = app.activeModalWidget()
            try:
                callback(dialog)
            except Exception as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()
        QtCore.QTimer.singleShot(0, run)

    def review(dialog, *, handoff):
        assert isinstance(dialog, NativePairReview)
        assert dialog.choices.count() == 5
        for i in range(dialog.choices.count()):
            dialog.choices.setCurrentIndex(i)
            row = dialog.choices.currentData()
            evidence[row["plot_id"]] = dialog.detail.toPlainText()
        assert set(evidence) == expected and dialog.save.isEnabled()
        for key, sheet in (("RunsB", "Runs"), ("RunsC", "Runs"), ("Repeat", "Repeat"), ("DMA", "DMA"), ("IR", "IR")):
            assert sheet in evidence[ids[key]]
        assert archive.read_bytes() == before
        if handoff:
            [button] = [item for item in dialog.buttons.buttons() if "AI" in item.text()]
        else:
            button = dialog.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        button.click()

    def workbench(dialog):
        assert isinstance(dialog, SourceWorkbench)
        dialog.tabs.setCurrentIndex(2)
        dialog.sources.setCurrentIndex(next(i for i in range(dialog.sources.count())
            if (row := dialog.sources.itemData(i)) and row["sha256"] == old["sha256"]))
        schedule(lambda modal: review(modal, handoff=False))
        dialog.review_host.click()
        assert "已取消" in dialog.feedback.text() and archive.read_bytes() == before
        schedule(lambda modal: review(modal, handoff=True))
        dialog.review_host.click()
        handoffs.append(json.loads(dialog.feedback.text().splitlines()[-1]))
        dialog.reject()

    async def approve_through_daily():
        params = _parameters()
        params.args[:] = ["-m", "sciplot_core.cli", "mcp", "--profile", "daily"]
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def transport():
            with (tmp_path / "daily-stderr.log").open("w") as stderr:
                async with stdio_client(params, errlog=stderr) as streams:
                    yield streams

        async with Client(transport(), read_timeout_seconds=100) as client:
            [args] = handoffs
            name = "sciplot_project_file_replace_series_source"
            observed = await _call(client, name, args)
            assert observed["review_id"] == args["request"]["review_id"]
            assert {row["plot_id"] for row in observed["images"]} == expected
            assert {row["page_name"] for row in observed["page_bindings"]} == {"main", "si"}
            assert archive.read_bytes() == before
            receipt = await _call(client, name, {**args, "request": {**args["request"], "mode": "approve"}})
            committed = archive.read_bytes()
            replay = await _call(client, name, {**args, "request": {**args["request"], "mode": "lookup"}})
            assert replay["status"] == "already_saved" and replay["modified"] == receipt["modified"]
            assert archive.read_bytes() == committed != before
            return receipt

    try:
        [button] = [item for item in window.findChildren(QtWidgets.QPushButton)
                    if item.text() == "项目原始数据…"]
        schedule(workbench)
        button.click()
        assert not errors, errors
        with socket_directory(prefix="sp-r02q-", endpoints=("e.sock",)) as directory:
            socket = Path(directory) / "e.sock"
            monkeypatch.setenv("SCIPLOT_ENGINE_SOCKET", str(socket))
            try:
                receipt = anyio.run(approve_through_daily)
            finally:
                with suppress(OSError, TypeError, KeyError):
                    os.kill(read_owner(socket)["pid"], signal.SIGTERM)
        assert receipt["status"] == "saved" and {row["plot_id"] for row in receipt["modified"]} == expected
        window.refresh_on_reopen()
        assert window.summary["revision_token"].to_payload() in receipt["modified"]
    finally:
        window.close()
        window.deleteLater()
