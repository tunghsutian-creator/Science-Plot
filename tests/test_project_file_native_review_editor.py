"""A native preview is the exact reviewed edit, and a receipt survives its temporary evidence."""
from base64 import b64decode
from contextlib import suppress
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

import pytest


@pytest.mark.comprehensive
def test_native_typed_review_dismiss_expiry_and_restore_with_official_lookup(tmp_path, monkeypatch):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PyQt6 import QtCore, QtGui, QtTest, QtWidgets
    from socket_fixture_helpers import socket_directory
    from test_ftir_stack_archive_review import _approve, _source
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_editor import _run, _state

    from sciplot_core import plot_editor_presentation
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_history import ArchiveHistoryObservation
    from sciplot_core.plot_editor_presentation import ArchivePresentationDraft
    from sciplot_core.plot_engine.contracts import archive_intent_lookup_request
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.plot_protocol.paths import read_owner
    from sciplot_core.project_lifecycle.archive_native_review import discard_native_review

    original, archive = _source(tmp_path / "FTIR.csv"), tmp_path / "initial.sciplot"
    task = tmp_path / "reviewed source"
    proposed, _ = _run("task", "create", original, "--rule", "ftir_spectrum", "--curve-display", "stacked_offset",
                       "--project-file", archive, "--task-dir", task, "--full")
    source_approval = tmp_path / "source approval.json"
    source_approval.write_text(json.dumps(_approve(proposed)))
    _run("task", "resume", task, "--response", source_approval, "--full")
    original.rename(tmp_path / "offline original.csv")
    archive = archive.rename(tmp_path / "relocated.sciplot")
    original_bytes, sequence = archive.read_bytes(), _state(archive)[0]
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    editor = PlotEditor(archive, socket_path=None, timeout=75)
    editor.show()
    r0 = editor.summary["revision_token"].to_payload()
    layer, = [key for key, item in editor.summary["edit_targets"].items() if item["label"] == "E00"]
    state, errors = {}, []
    buttons = QtWidgets.QDialogButtonBox.StandardButton
    plans = {"typed": [], "rollback": []}

    # Observe real transport results only; the operation and native rendering are not mocked.
    method = plot_editor_presentation.project_file_intent

    def capture(*args, **kwargs):
        result = method(*args, **kwargs)
        if result["status"] == "needs_review":
            plans["typed"].append(result)
        return result

    rollback = PlotService.rollback

    def capture_restore(service, target, request):
        result = rollback(service, target, request)
        if request.get("mode") == "plan" and result["status"] == "needs_review":
            plans["rollback"].append(result)
        return result

    monkeypatch.setattr(plot_editor_presentation, "project_file_intent", capture)
    monkeypatch.setattr(PlotService, "rollback", capture_restore)

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def schedule(callback):
        def guarded():
            dialog = app.activeModalWidget()
            try:
                callback(dialog)
            except Exception as exc:
                errors.append(exc)
                active = app.activeModalWidget()
                if active:
                    active.reject()
                if dialog and active is not dialog:
                    dialog.reject()
        QtCore.QTimer.singleShot(0, guarded)

    def exact_review(dialog, operation, action):
        plan = plans[operation][-1]
        approval = plan["apply_request"]
        ticket = approval["review"]["review_id"]
        assert len(ticket) == 64
        png = b64decode(plan["preview"]["base64"])
        assert sha256(png).hexdigest() == plan["preview"]["sha256"]
        images = [image for label in dialog.findChildren(QtWidgets.QLabel)
                  if (image := label.pixmap()) is not None and not image.isNull()]
        assert len(images) == 1
        expected = QtGui.QPixmap()
        assert expected.loadFromData(png, "PNG")
        assert images[0].toImage() == expected.scaled(
            600, 500, QtCore.Qt.AspectRatioMode.KeepAspectRatio
        ).toImage()
        assert editor.archive_request is None
        if action == "expire":
            # Real exact local discard simulates evidence unavailable at approval time.
            discard_native_review(ticket)
        control = dialog.findChild(QtWidgets.QDialogButtonBox)
        click(control.button(buttons.Cancel if action == "dismiss" else buttons.Save))

    def typed(draft):
        assert isinstance(draft, ArchivePresentationDraft)
        draft.target.setCurrentIndex(draft.target.findData(layer))
        draft.prop.setCurrentIndex(draft.prop.findData("style.line.color"))
        draft.value.setText("#187b59")
        click(draft.add_edit)
        for action in ("dismiss", "expire", "save"):
            schedule(lambda modal, selection=action: exact_review(modal, "typed", selection))
            click(draft.review)
            assert not errors, errors
            if action != "save":
                assert archive.read_bytes() == original_bytes and _state(archive)[0] == sequence
                assert draft.pending.count() == 1 and draft.review.isEnabled()
                assert editor.archive_request is None
            if action == "dismiss":
                refuse_discarded(plans["typed"][-1]["apply_request"], "intent", original_bytes)
            if action == "expire":
                assert "预览已失效" in draft.message.text() and "重新核对" in draft.message.text()
            if action == "save":
                assert not draft.isVisible(), draft.message.text()

    def restore_history(dialog):
        assert isinstance(dialog, QtWidgets.QInputDialog)
        schedule(restore_native)
        click(dialog.findChild(QtWidgets.QDialogButtonBox).button(buttons.Ok))

    def restore_native(dialog):
        assert isinstance(dialog, ArchiveHistoryObservation) and dialog.restore.isEnabled()
        schedule(lambda modal: exact_review(modal, "rollback", state["restore_action"]))
        click(dialog.restore)

    def refuse_discarded(request, command, archive_bytes):
        file = tmp_path / "discarded request.json"
        file.write_text(json.dumps(request))
        executable = Path(__file__).resolve().parents[1] / "skill/scripts/sciplot"
        process = subprocess.run([str(executable), "plot", command, str(archive), "--request", str(file),
                                  "--direct", "--json"], text=True, capture_output=True, timeout=75, check=False)
        result = json.loads(process.stdout)
        assert process.returncode == 1 and result["reason_code"] == "project_file_native_review_unavailable", result
        assert archive.read_bytes() == archive_bytes

    try:
        schedule(typed)
        click(editor.presentation)
        assert not errors, errors
        r1 = editor.summary["revision_token"].to_payload()
        assert r1["revision"] == 1 and r1["scientific_hash"] == r0["scientific_hash"]
        approvals = [plan["apply_request"] for plan in plans["typed"]]
        assert len(approvals) == 3 and len({request["review"]["review_id"] for request in approvals}) == 3
        # Rollback re-review is performed before its approved save, not by replaying a retired ticket.
        [history] = [action for menu in editor.menuBar().actions() if menu.text() == "历史"
                     for action in menu.menu().actions()]
        current = archive.read_bytes()
        state["restore_action"] = "dismiss"
        schedule(restore_history)
        history.trigger()
        assert not errors and archive.read_bytes() == current
        canceled = plans["rollback"][0]["apply_request"]
        refuse_discarded(canceled, "rollback", current)
        state["restore_action"] = "save"
        schedule(restore_history)
        history.trigger()
        assert not errors, errors
        r2 = editor.summary["revision_token"].to_payload()
        assert r2["revision"] == 2 and r2["scientific_hash"] == r0["scientific_hash"]
        assert _state(archive)[0] == sequence + 2 and r2["presentation_hash"] == r0["presentation_hash"]
    finally:
        editor.close()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

    current = archive.read_bytes()
    requests = [plans[name][-1]["apply_request"] for name in ("typed", "rollback")]
    for request in requests:
        discard_native_review(request["review"]["review_id"])
    selectors = [archive_intent_lookup_request(request) for request in requests]
    receipts = []
    for index, selector in enumerate(selectors):
        file = tmp_path / f"receipt {index}.json"
        file.write_text(json.dumps(selector))
        receipt, _ = _run("plot", "resume", archive, "--request", file, "--direct")
        assert receipt["status"] == "already_saved" and receipt["revision_token"] == (r1, r2)[index]
        receipts.append(receipt)

    async def daily(params):
        async with Client(stdio_client(params, errlog=sys.__stderr__), read_timeout_seconds=90) as client:
            for selector, expected in zip(selectors, receipts, strict=True):
                assert await _call(client, "sciplot_plot_resume", {"plot": str(archive), "request": selector}) == expected

    with socket_directory(prefix="sp-e21-", endpoints=("e.sock",)) as runtime:
        socket = Path(runtime) / "e.sock"
        monkeypatch.setenv("SCIPLOT_ENGINE_SOCKET", str(socket))
        try:
            anyio.run(daily, _parameters(cli=True, profile="daily"))
        finally:
            with suppress(OSError, TypeError, KeyError):
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)
    assert archive.read_bytes() == current and _state(archive)[0] == sequence + 2
