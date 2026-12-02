"""One coherent native readability edit with preserved measured observations."""

import base64
from contextlib import suppress
import json
import os
import signal
import sys

import pytest
from socket_fixture_helpers import audited_socket_directory  # noqa: F401


@pytest.mark.comprehensive
def test_native_readability_editor_and_official_daily_same_saved_figure(tmp_path, monkeypatch, audited_socket_directory):  # noqa: F811
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PyQt6 import QtCore, QtTest, QtWidgets
    from sciplot_core import plot_editor_presentation as presentation
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_dialogs import NativePairReview, archive_review_image
    from sciplot_core.plot_protocol.paths import read_owner
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_editor import _run

    socket = audited_socket_directory / "engine.sock"
    monkeypatch.setenv("SCIPLOT_ENGINE_SOCKET", str(socket))
    monkeypatch.setenv("HOME", str(tmp_path / "h"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "c"))
    raw = tmp_path / "raw"
    raw.mkdir()
    for label, peak in (("Run A", 5), ("Run B", 7), ("Extreme", 31)):
        (raw / (label + ".csv")).write_text(f"Time,Stress\ns,Pa\n{label},{label}\n0,1\n1,2\n1,\n3,{peak}\n5,4\n")
    archive = tmp_path / "Study.sciplot"

    def wire(name, value):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(value))
        return path

    created, _ = _run("task", "start", "--request", wire("create", {"version": 1, "action": "create",
        "sources": [str(p) for p in sorted(raw.glob("*.csv"))], "project_file": str(archive),
        "intent": {"x": {"quantity": "time"}, "y": {"quantity": "stress"}}}), "--task-dir", tmp_path / "task")
    plot = created["result"]["plot_id"]
    for source in raw.iterdir():
        source.unlink()
    archive = archive.rename(tmp_path / "Moved.sciplot")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    editor = PlotEditor(archive, socket_path=None, timeout=75, figure_id=plot)
    editor.show()
    token = editor.summary["revision_token"].to_payload()
    project = editor.summary["project_id"]
    targets = editor.summary["edit_targets"]
    guide, = [key for key, row in targets.items() if "legend.columns" in row["properties"]]
    layer, = [key for key, row in targets.items() if row["label"] == "Extreme" and "series.visible" in row["properties"]]
    before = archive.read_bytes(), archive.stat().st_ino
    plans, errors = [], []
    actual = presentation.project_file_intent

    def capture(*args, **kwargs):
        plan = actual(*args, **kwargs)
        if plan["status"] == "needs_review":
            plans.append((args[2], plan))
        return plan

    monkeypatch.setattr(presentation, "project_file_intent", capture)

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def later(check):
        def guarded():
            dialog = app.activeModalWidget()
            try:
                check(dialog)
            except BaseException as exc:
                errors.append(exc)
                for active in (app.activeModalWidget(), dialog):
                    if active:
                        active.reject()
        QtCore.QTimer.singleShot(0, guarded)

    async def daily_pair(request):
        async with Client(stdio_client(_parameters(cli=True, profile="daily"), errlog=sys.__stderr__),
                          read_timeout_seconds=75) as peer:
            plan = await _call(peer, "sciplot_plot_intent", {"plot": str(archive), "request": request})
            assert plan["status"] == "needs_review"
            for scope, key in (("before", "before_preview"), ("after", "preview")):
                reply = await peer.call_tool("sciplot_read_result", {"uri": plan["preview_resources"][scope]})
                [image] = [item for item in reply.content if item.type == "image"]
                assert base64.b64decode(image.data) == base64.b64decode(plans[-1][1][key]["base64"])

    def verify(dialog, save):
        assert isinstance(dialog, NativePairReview), getattr(getattr(dialog, "message", None), "text", lambda: "")()
        request, plan = plans[-1]
        for key, pane in (("before_preview", dialog.before), ("preview", dialog.after)):
            wanted = archive_review_image(plan[key]).scaled(440, 325, QtCore.Qt.AspectRatioMode.KeepAspectRatio)
            assert pane.pixmap().toImage() == wanted.toImage()
        assert "Extreme" in dialog.detail.toPlainText() and "保留原始观测" in dialog.detail.toPlainText()
        assert plan["appearance"]["after"]["axes"]["y"]["domain"][1] < plan["appearance"]["before"]["axes"]["y"]["domain"][1]
        assert (archive.read_bytes(), archive.stat().st_ino) == before
        if save:
            anyio.run(daily_pair, request)
        buttons = QtWidgets.QDialogButtonBox.StandardButton
        click(dialog.buttons.button(buttons.Save if save else buttons.Cancel))

    def stage(draft, save):
        assert isinstance(draft, presentation.ArchivePresentationDraft)
        for target, prop in ((guide, "legend.columns"), (guide, "legend.location"), (layer, "series.visible")):
            draft.target.setCurrentIndex(draft.target.findData(target))
            draft.prop.setCurrentIndex(draft.prop.findData(prop))
            controls = draft.legibility
            if prop == "legend.columns":
                controls.columns.setValue(2)
            elif prop == "legend.location":
                controls.location.setCurrentIndex(controls.location.findData("top-right"))
            else:
                controls.visibility.setCurrentIndex(controls.visibility.findData(False))
            click(draft.add_edit)
        assert draft.pending.count() == 3
        later(lambda dialog: verify(dialog, save))
        click(draft.review)
        assert plans, draft.message.text()
        if not save or errors:
            click(draft.close_draft)

    try:
        for save in (False, True):
            later(lambda dialog, choice=save: stage(dialog, choice))
            click(editor.presentation)
            assert not errors, errors
            if not save:
                assert (archive.read_bytes(), archive.stat().st_ino) == before
        current = editor.summary["revision_token"].to_payload()
        assert current["revision"] == token["revision"] + 1
        assert current["scientific_hash"] == token["scientific_hash"]
        assert editor.summary["edit_targets"][layer]["series_visibility"]["visible"] is False
        trace, _ = _run("plot", "open", archive, "--figure", plot, "--scope", "curve_trace", "--target-id", layer,
            "--project-id", project, "--revision-token", wire("current", current), "--point-start", 0, "--point-end", 5, "--direct")
        assert [cell["original"]["y"]["value"] for cell in trace["points"]] == [1, 2, None, 31, 4]
        exported, _ = _run("plot", "export", archive, "--plot-id", plot, "--revision", current["revision"],
            "--project-id", project, "--revision-token", wire("export", current), "--source-data",
            "--output-dir", tmp_path / "output", "--direct")
        assert {item["format"] for item in exported["exports"]} == {"pdf", "source_data"}
    finally:
        with suppress(OSError, TypeError, KeyError):
            os.kill(read_owner(socket)["pid"], signal.SIGTERM)
        editor.close()
        editor.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
