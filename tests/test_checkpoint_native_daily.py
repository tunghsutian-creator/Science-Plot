"""Review, commit and replay eight native checkpoint figures across Qt, Daily and CLI."""

from contextlib import suppress
import json
import os
from pathlib import Path
import signal

import pytest


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples", [2, 8])
def test_native_checkpoint_handoff_to_daily(tmp_path, capsys, monkeypatch, samples):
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
    from test_experiment_checkpoint_paper import make_checkpoint_paper, checkpoint_request

    prepared = make_checkpoint_paper(tmp_path, samples, capsys)
    archive, ids, cli, wire, *_ = prepared
    expected = {ids[k] for k in ("RunsB", "RunsC", "Repeat", "DMA", "IR", "Retest")}
    draft = wire({"operations": checkpoint_request(prepared)["operations"]})
    before = archive.read_bytes()
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(archive, socket_path=None, timeout=80, figure_id=ids["RunsB"])
    window.show()
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *_a, **_k: (str(draft), ""))
    handoffs, errors, evidence, timers = [], [], {}, []

    def schedule(callback):
        def run():
            dialog = app.activeModalWidget()
            try:
                callback(dialog)
            except Exception as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()
        timer = QtCore.QTimer(window)
        timer.setSingleShot(True)
        timer.timeout.connect(run)
        timers.append(timer)
        timer.start(0)

    def review(dialog, *, handoff):
        assert isinstance(dialog, NativePairReview)
        assert dialog.choices.count() == 8
        evidence.clear()
        for i in range(dialog.choices.count()):
            dialog.choices.setCurrentIndex(i)
            row = dialog.choices.currentData()
            evidence[row["plot_id"]] = dialog.detail.toPlainText()
        assert expected < evidence.keys() and dialog.save.isEnabled()
        for i in range(dialog.choices.count()):
            dialog.choices.setCurrentIndex(i)
            row = dialog.choices.currentData()
            if row["action"] == "new_runs":
                assert dialog.before.pixmap().isNull() and not dialog.after.pixmap().isNull()
            else:
                assert not dialog.before.pixmap().isNull()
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
        schedule(lambda modal: review(modal, handoff=False))
        dialog.review_checkpoint.click()
        assert "已取消" in dialog.feedback.text() and archive.read_bytes() == before
        schedule(lambda modal: review(modal, handoff=True))
        dialog.review_checkpoint.click()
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
            assert {row["plot_id"] for row in observed["images"]} == evidence.keys()
            assert len(observed["source_changes"]) == 4
            native = observed["preview_resources"]
            assert {(entry["plot_id"], entry["scope"]) for entry in native} == (
                {(plot_id, "after") for plot_id in evidence} | {(plot_id, "before") for plot_id in expected})
            assert not observed.get("resource_warnings")
            assert {row["page_name"] for row in observed["page_bindings"]} == {"main", "si"}
            assert archive.read_bytes() == before
            receipt = await _call(client, name, {**args, "request": {**args["request"], "mode": "approve"}})
            committed = archive.read_bytes()
            assert committed != before
            return receipt, committed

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
                receipt, committed = anyio.run(approve_through_daily)
            finally:
                with suppress(OSError, TypeError, KeyError):
                    os.kill(read_owner(socket)["pid"], signal.SIGTERM)
        assert receipt["status"] == "saved" and {row["plot_id"] for row in receipt["modified"]} == expected
        replay = cli("plot", "replace-series-source", archive, "--request",
                     wire({**handoffs[0]["request"], "mode": "lookup"}), "--direct")
        assert replay["status"] == "already_saved" and replay["modified"] == receipt["modified"]
        assert replay["created"] == receipt["created"] and len(receipt["created"]) == 2
        assert {row["plot_id"] for row in receipt["created"]} == evidence.keys() - expected
        assert archive.read_bytes() == committed
        window.refresh_on_reopen()
        assert window.summary["revision_token"].to_payload() in receipt["modified"]
    finally:
        for timer in timers:
            timer.stop()
        window.close()
        window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
