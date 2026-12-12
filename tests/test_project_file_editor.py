"""Native Qt edits and command clients share the same saved figure revisions."""

from contextlib import closing
import os
from pathlib import Path
import shutil
import signal

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_protocol.paths import read_owner
from sciplot_core.project_lifecycle import project_file
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, create_project_file, open_project_file
from sciplot_core.project_store.repository import FileProjectStore


def test_archive_window_owns_only_its_native_service(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PyQt6 import QtWidgets
    from sciplot_core import plot_editor, plot_editor_presentation

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    calls, closed = [], []

    def service():
        value = SimpleNamespace()
        value.close = lambda: closed.append(value)
        value.intent = lambda path, request: intent(value, path, request)
        return value

    monkeypatch.setattr(plot_editor, "public_plot_service", service)
    monkeypatch.setattr(plot_editor, "ensure_veusz_runtime_path", lambda: None)
    monkeypatch.setattr(plot_editor, "ensure_veusz_qsettings_compat", lambda: None)
    monkeypatch.setattr(plot_editor.PlotEditor, "_refresh", lambda self, **_: None)
    monkeypatch.setattr(plot_editor.PlotEditor, "_load_current", lambda self: None)

    def view(worker, session, figure, *, expected_project_id, include_choices):
        calls.append(("view", worker, session, figure, expected_project_id, include_choices))
        return {}, None, None

    def intent(worker, path, request, *, preview_session=None):
        calls.append((request["mode"], worker, path, request["expected_project_id"],
                      request["expected_revision"], preview_session))
        if request["mode"] == "plan":
            # The window must submit the plan verbatim rather than reconstruct it.
            return {"apply_request": {**request, "mode": "apply", "target_id": "axis:planned"}}
        assert request["target_id"] == "axis:planned"
        return {"saved": True, "idempotency_key": request["idempotency_key"], "revision": 4}

    monkeypatch.setattr(plot_editor, "archive_plot_view", view)
    monkeypatch.setattr(plot_editor_presentation, "project_file_intent", intent)
    monkeypatch.setattr(plot_editor, "approve_edit", lambda *_: True)
    first_path, second_path = tmp_path / "one.sciplot", tmp_path / "two.sciplot"
    first = plot_editor.PlotEditor(first_path, socket_path=None, timeout=1)
    second = plot_editor.PlotEditor(second_path, socket_path=None, timeout=1)
    try:
        one, two = first._archive_service, second._archive_service
        assert one is not two
        session = SimpleNamespace(matches_path=lambda path: path == first_path)
        revision = SimpleNamespace(revision=3, to_payload=lambda: {"revision": 3})
        first._archive_session = session
        first.archive_project_id = "project-one"
        first.summary = {"project_id": "project-one", "figure_count": 1, "revision_token": revision}
        first._show_archive_view(session, "plot-one")
        first._edit_archive({"idempotency_key": "edit-this"})
        assert calls == [("view", one, session, "plot-one", "project-one", False),
                         ("plan", one, first_path, "project-one", revision.to_payload(), session),
                         ("apply", one, first_path, "project-one", revision.to_payload(), None)]
        from sciplot_core import plot_editor_dialogs

        exports = []
        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName",
                            lambda *_a, **_kw: (str(tmp_path / "figure"), ""))
        monkeypatch.setattr(plot_editor_dialogs, "export_archive_figure",
                            lambda worker, path, output, **kw: exports.append((worker, path, output, kw)))
        for action in (first.export_pdf, first.export_tiff):
            action.setEnabled(True)
            action.trigger()
        assert exports == [
            (one, first_path, tmp_path / ("figure." + suffix),
             {"export_format": mode, "project_id": "project-one", "revision": revision})
            for suffix, mode in (("pdf", "pdf"), ("tiff", "tiff_300"))]
        assert not closed

        from sciplot_core.plot_editor_dialogs import update_archive_figure_choices

        choices = [{"figure_id": "plot:04567891", "plot_id": "plot:04567891", "label": "Heat flow vs temperature"},
                   {"figure_id": "plot:14567892", "plot_id": "plot:14567892", "label": "Modulus vs frequency"}]
        proposals = []
        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName",
                            lambda _window, _title, proposed, *_args, **_kwargs:
                            (proposals.append(Path(proposed)) or "", ""))
        for choice in choices:
            first.summary = {"project_id": "project-one", "figure_count": len(choices),
                             "revision_token": SimpleNamespace(plot_id=choice["plot_id"], revision=3)}
            first.export_pdf.trigger()
        assert len(set(proposals)) == 2
        assert all(path.parent == tmp_path and path.name.startswith("one - ") and path.suffix == ".pdf"
                   for path in proposals)

        update_archive_figure_choices(first.figures, choices, None, True)
        assert first.figures.currentData() is None
        assert [(first.figures.itemText(i), first.figures.itemData(i)) for i in range(first.figures.count())] == [
            (choice["label"], choice["plot_id"]) for choice in choices
        ]
        uncertain = {"idempotency_key": "possibly-written"}
        submitted = []

        def lose_confirmation(path, request):
            submitted.append((path, request))
            raise EngineError("project_file_save_unconfirmed", "Receipt not yet confirmed")

        monkeypatch.setattr(one, "intent", lose_confirmation)
        assert first._save_archive(uncertain) is True
        assert first.archive_request is uncertain and not first.retry.isHidden()
        assert submitted == [(first_path, uncertain)]
        assert "不要重新提交" in first.status.text()
        first.close()
        assert one in closed and two not in closed
    finally:
        first.close()
        second.close()
        app.processEvents()


@pytest.mark.comprehensive
def test_project_file_editor_and_daily_mcp_share_one_archive(tmp_path, monkeypatch):
    import anyio
    import pymupdf
    from mcp import Client
    from PyQt6 import QtCore, QtTest, QtWidgets
    from socket_fixture_helpers import socket_directory
    from test_figure_document import request_for_figure
    from test_mcp_stdio import _parameters

    from sciplot_core.plot_editor import PlotEditor

    root = tmp_path.resolve()
    original = root / "origin"
    project = original / "project"
    project.mkdir(parents=True)
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    request = request_for_figure(original)
    source = (original / "figure.csv").read_bytes()
    with closing(PlotService()) as service:
        created = service.create(request, project=project)
        assert created["ready_to_use"], created
    archive = original / "原图.sciplot"
    created_file = create_project_file(archive, store, expected_generation=store.snapshot()["generation"])
    destination = root / "独立项目"
    destination.mkdir()
    moved = archive.rename(destination / "频率数据.sciplot")
    shutil.rmtree(original)

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    native_views = []
    actual_view = PlotEditor._view

    def record_view(window, path, seal, **kwargs):
        native_views.append(path)
        actual_view(window, path, seal, **kwargs)

    monkeypatch.setattr(PlotEditor, "_view", record_view)
    first = PlotEditor(moved, socket_path=None, timeout=90)
    stale = PlotEditor(moved, socket_path=None, timeout=90)
    first.show()
    stale.show()

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def draw(window):
        QtTest.QTest.qWait(180)
        assert window.viewer.__class__.__module__ == "veusz.windows.plotwindow"
        assert window.viewer.painthelper is not None
        pixmap = window.viewer.pixmapitem.pixmap()
        assert not pixmap.isNull() and pixmap.width() > 1
        pixels = QtCore.QBuffer()
        assert pixels.open(QtCore.QIODeviceBase.OpenModeFlag.WriteOnly)
        assert pixmap.save(pixels, "PNG")
        return bytes(pixels.data())

    def edit(window, value, *, save=True, expect_prompt=True):
        axis = window.axes.findData("axis:xb")
        assert axis > 0
        window.axes.setCurrentIndex(axis)
        window.label.setText(value)
        original_hash = file_sha256(moved)
        prompts = []

        def decide():
            dialog = app.activeModalWidget()
            if dialog is None:
                return
            texts = [label.text() for label in dialog.findChildren(QtWidgets.QLabel)]
            prompts.append((texts, file_sha256(moved)))
            buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
            button = buttons.StandardButton.Save if save else buttons.StandardButton.Cancel
            click(buttons.button(button))

        if expect_prompt:
            QtCore.QTimer.singleShot(0, decide)
        click(window.review)
        if expect_prompt:
            [(texts, still_original)] = prompts
            assert any(value in text and "Hz" in text for text in texts)
            assert still_original == original_hash

    with socket_directory(prefix="sp-file-editor-", dir="/tmp") as directory:
        socket = Path(directory) / "engine.sock"
        parameters = _parameters(cli=True, profile="daily")
        parameters.env = {**(parameters.env or {}), "SCIPLOT_ENGINE_SOCKET": str(socket)}

        async def mcp_edit(observed_revision, next_label):
            async with Client(parameters, read_timeout_seconds=90) as client:
                found = await client.call_tool("sciplot_project_open", {"target": str(moved)})
                assert not found.is_error, found.content
                current = found.structured_content
                assert (current["project_file"], current["project_id"], current["plot_id"],
                        current["revision"], current["scientific_hash"]) == (
                            str(moved), created_file.project_id, created["plot_id"],
                            observed_revision, created["scientific_hash"])
                target, axis = next((target, axis) for target, axis in current["edit_targets"].items()
                                    if axis["label"] == "GUI next")
                saved = await client.call_tool("sciplot_plot_intent", {"plot": current["project_file"], "request": {
                    "mode": "apply", "plot_id": current["plot_id"], "base_revision": current["revision"],
                    "idempotency_key": f"mcp-axis-{observed_revision}", "property": axis["properties"][0],
                    "target_id": target, "value": next_label}})
                if saved.is_error:
                    pytest.fail(str(saved.structured_content))
                assert saved.structured_content["saved"] and saved.structured_content["revision"] == observed_revision + 1

            # Start a new stdio connection; export the revision another client
            # reads from the archived file, not the original response.
            published = file_sha256(moved)
            delivery = root / "paper-pdf"
            async with Client(parameters, read_timeout_seconds=90) as reader:
                reopened = await reader.call_tool("sciplot_project_open", {"target": str(moved)})
                assert not reopened.is_error, reopened.content
                artifact = reopened.structured_content
                assert artifact["plot_id"] == created["plot_id"] and artifact["revision"] == observed_revision + 1
                assert artifact["scientific_hash"] == created["scientific_hash"]
                assert artifact["edit_targets"][target]["label"] == next_label
                exported = await reader.call_tool("sciplot_plot_export", {"plot": str(moved), "handoff": {
                    "plot_id": artifact["plot_id"], "revision": artifact["revision"],
                    "output_dir": str(delivery), "formats": ["pdf"]}})
                assert not exported.is_error, exported.content
            [pdf] = delivery.iterdir()
            assert pdf.suffix == ".pdf"
            with pymupdf.open(pdf) as publication:
                labels = publication[0].get_text().splitlines()
            assert next_label in labels and "GUI next" not in labels
            assert file_sha256(moved) == published

        try:
            initial, stale_native = native_views
            before = draw(first)
            assert initial.is_file() and stale_native.is_file() and file_sha256(moved) == created_file.sha256
            edit(first, "GUI first", save=False)
            assert file_sha256(moved) == created_file.sha256
            edit(first, "GUI next")
            assert first.summary["revision"] == 1 and first.summary["edit_targets"]["axis:xb"]["label"] == "GUI next"
            assert draw(first) != before and not initial.exists() and stale_native.exists()
            anyio.run(mcp_edit, 1, "MCP second")
            after_mcp = file_sha256(moved)
            edit(stale, "Stale must not save", expect_prompt=False)
            conflict = stale.status.text()
            assert "未保存" in conflict and stale.refresh.text() in conflict
            assert "草稿起点：Frequency (Hz)" in conflict and "磁盘版本：MCP second" in conflict
            assert "草稿要求：Stale must not save" in conflict
            assert stale.review.isEnabled() and stale.label.text() == "Stale must not save"
            assert stale.archive_request is None and stale.summary["revision"] == 0
            assert file_sha256(moved) == after_mcp
            click(stale.refresh)
            assert stale.summary["revision"] == 2 and stale.summary["edit_targets"]["axis:xb"]["label"] == "MCP second"
            assert draw(stale) != before and not stale_native.exists()

            old_file = moved.read_bytes()
            with open_project_file(moved) as session:
                old_generation = session.opened_generation
            original_publish = project_file._publish

            def lose_ack(path, stage, candidate, baseline, *, before_replace):
                original_publish(path, stage, candidate, baseline, before_replace=before_replace)
                raise ProjectFileSaveUnconfirmed(candidate.receipt)

            with monkeypatch.context() as fault:
                fault.setattr(project_file, "_publish", lose_ack)
                edit(stale, "Unconfirmed third")
            pending = stale.archive_request
            assert pending is not None
            command = dict(pending)
            assert command.pop("expected_project_id") == stale.summary["project_id"]
            assert command.pop("expected_revision")["revision"] == 2
            assert command["value"] == "Unconfirmed third" and not stale.review.isEnabled()
            assert "未确认" in stale.status.text()
            confirmed_file = moved.read_bytes()
            restored = root / "restored.sciplot"
            restored.write_bytes(old_file)
            os.replace(restored, moved)
            click(stale.retry)
            assert "没有记录这笔保存，未重新提交" in stale.status.text()
            assert stale.archive_request == pending and not stale.review.isEnabled()
            assert moved.read_bytes() == old_file
            with open_project_file(moved) as session:
                assert session.opened_generation == old_generation

            other = root / "other"
            other.mkdir()
            other_request = request_for_figure(other)
            assert (other / "figure.csv").read_bytes() == source
            other_store = FileProjectStore(other)
            assert "figure.csv" in other_store.snapshot(import_legacy=True)["files"]
            with closing(PlotService()) as service:
                other_figure = service.create(other_request, project=other)
                assert other_figure["ready_to_use"]
            other_file = root / "other.sciplot"
            other_receipt = create_project_file(
                other_file, other_store, expected_generation=other_store.snapshot()["generation"])
            assert other_receipt.project_id != pending["expected_project_id"]
            os.replace(other_file, moved)
            click(stale.retry)
            assert "不是原项目，未重新提交" in stale.status.text()
            assert stale.archive_request == pending and file_sha256(moved) == other_receipt.sha256
            with open_project_file(moved) as session:
                assert session.opened_generation == other_receipt.generation

            restored.write_bytes(confirmed_file)
            os.replace(restored, moved)
            # Advance the archive through a separate owner while this window
            # still holds the original unresolved request.
            with closing(PlotService()) as service:
                next_saved = service.intent(moved, {**command, "base_revision": 3,
                    "idempotency_key": "unrelated-edit", "value": "Frequency / Hz"})
            assert next_saved["saved"] and next_saved["revision"] == 4
            latest = file_sha256(moved)
            with open_project_file(moved) as session:
                latest_generation = session.opened_generation
            click(stale.refresh)
            assert stale.summary["revision"] == 4 and stale.archive_request == pending
            assert not stale.review.isEnabled()
            click(stale.retry)
            assert stale.archive_request is None and not stale.retry.isVisible() and file_sha256(moved) == latest
            with open_project_file(moved) as session:
                assert session.opened_generation == latest_generation
            assert stale.summary["edit_targets"]["axis:xb"]["label"] == "Frequency / Hz"
        finally:
            first.close()
            stale.close()
            QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
            if socket.exists():
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)

    assert all(not native.exists() for native in native_views)
    with open_project_file(moved) as session:
        [(source_id, versions)] = session.store.snapshot()["sources"].items()
        assert session.store.resolve_source(source_id, next(iter(versions))).read_bytes() == source
    assert not original.exists() and list(destination.iterdir()) == [moved]


@pytest.mark.comprehensive
def test_managed_editor_and_cli_share_axis_ticks_on_same_native_figure(tmp_path, monkeypatch):
    import json
    import subprocess

    from PyQt6 import QtCore, QtTest, QtWidgets
    from socket_fixture_helpers import socket_directory
    from test_current_view import current
    from test_figure_document import request_for_figure

    from sciplot_core.plot_editor import PlotEditor

    project = tmp_path.resolve() / "project"
    project.mkdir()
    FileProjectStore(project).snapshot(import_legacy=True)
    request = request_for_figure(project)
    request["template_definition"]["figure_spec"] = current()[0]
    source_bytes = (project / "figure.csv").read_bytes()
    create_request = project.parent / "create.json"
    create_request.write_text(json.dumps(request))
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    cli = Path(__file__).resolve().parents[1] / "skill/scripts/sciplot"
    target = "axis:xb"

    with socket_directory(prefix="sp-edit-ticks-") as directory:
        socket = Path(directory) / "engine.sock"

        def command(action, *parameters):
            result = subprocess.run([cli, "plot", action, "--socket", socket, "--json", *parameters],
                                    capture_output=True, text=True, timeout=75)
            assert result.returncode == 0, result.stdout + result.stderr
            return json.loads(result.stdout)

        def describe():
            return command("describe", plot, "--scope", "edit", "--target-id", target, "--property", "axis.ticks")

        def click(widget):
            QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

        def choose_ticks(window):
            window.axes.setCurrentIndex(window.axes.findData(target))
            window.edit_property.setCurrentIndex(window.edit_property.findData("axis.ticks"))
            assert window.review.isEnabled()

        def press_save(window, *, save=True):
            prompts = []

            def decide():
                dialog = app.activeModalWidget()
                if dialog is None:
                    return
                labels = dialog.findChildren(QtWidgets.QLabel)
                if not prompts:
                    assert dialog.windowTitle() == "核对主刻度"
                    assert any("Hz" in label.text() for label in labels)
                prompts.append(dialog.windowTitle())
                buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
                click(buttons.button(buttons.StandardButton.Save if save else buttons.StandardButton.Cancel))

            QtCore.QTimer.singleShot(0, decide)
            click(window.review)
            return prompts

        window = None
        try:
            created = command("create", "--request", create_request, "--project", project)
            assert created["ready_to_use"], created
            plot = Path(created["plot"])
            assert describe()["export_current"]["publication"]["ready_to_use"]
            window = PlotEditor(plot, socket_path=socket, timeout=75)
            window.show()
            choose_ticks(window)
            assert window.label.text() == "" and "自动" in window.label.placeholderText()
            window.label.setText("nan")
            click(window.review)
            assert "有限数字" in window.status.text() and describe()["revision"] == 0
            window.label.setText("2，6，9")
            assert press_save(window, save=False) == ["核对主刻度"]
            assert describe()["current_value"] == {"mode": "automatic"}
            assert press_save(window)[0] == "核对主刻度"
            manual = describe()
            assert manual["revision"] == 1 and manual["current_value"] == [2, 6, 9]
            assert manual["scientific_hash"] == created["scientific_hash"]
            assert "Set('MajorTicks/manualTicks', [2.0, 6.0, 9.0])" in Path(manual["artifact"]).read_text()
            choose_ticks(window)

            # The AI command changes the exact same target via the public CLI.
            patch = project.parent / "agent-change.json"
            patch.write_text(json.dumps({"plot_id": manual["plot_id"], "base_revision": 1,
                "idempotency_key": "foreign-tick-step", "intent_class": "presentation",
                "changes": [{"op": "set", "target": [target], "property": "axis.ticks", "value": [1, 3, 7]}]}))
            agent = command("patch", plot, "--request", patch)
            assert agent["ready_to_use"] and agent["revision"] == 2
            window.label.setText("4, 8")
            click(window.review)
            assert "无法确认保存" in window.status.text() and not window.review.isEnabled()
            assert describe()["current_value"] == [1, 3, 7]
            click(window.refresh)
            choose_ticks(window)
            assert [float(number) for number in window.label.text().split(",")] == [1, 3, 7]
            assert window.viewer.__class__.__module__ == "veusz.windows.plotwindow"
            window.label.clear()
            def fail_refresh(*_args):
                raise subprocess.CalledProcessError(1, "render")

            with monkeypatch.context() as refresh_test:
                refresh_test.setattr(window, "_load_current", fail_refresh)
                assert press_save(window)[0] == "核对主刻度"
            assert "修订 3 已保存" in window.status.text() and not window.review.isEnabled()
            click(window.refresh)
            assert window.review.isEnabled()
            final = describe()
            assert final["revision"] == 3 and final["current_value"] == {"mode": "automatic"}
            assert final["plot_id"] == created["plot_id"] and final["scientific_hash"] == created["scientific_hash"]
            assert final["target_context"]["domain"] == manual["target_context"]["domain"]
            assert (project / "figure.csv").read_bytes() == source_bytes
        finally:
            if window is not None:
                window.close()
                QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
            if socket.exists():
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)


@pytest.mark.comprehensive
def test_standalone_editor_and_cli_save_major_ticks_in_the_same_relocated_archive(tmp_path, monkeypatch):
    import json
    import subprocess

    from PyQt6 import QtCore, QtTest, QtWidgets
    from test_current_view import current
    from test_figure_document import request_for_figure

    from sciplot_core.plot_editor import PlotEditor

    root = tmp_path.resolve()
    origin = root / "origin"
    project = origin / "project"
    project.mkdir(parents=True)
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    request = request_for_figure(origin)
    request["template_definition"]["figure_spec"] = current()[0]
    source = (origin / "figure.csv").read_bytes()
    with closing(PlotService()) as service:
        created = service.create(request, project=project)
        assert created["ready_to_use"], created
    archive = origin / "Original.sciplot"
    initial = create_project_file(archive, store, expected_generation=store.snapshot()["generation"])
    destination = root / "Moved"
    destination.mkdir()
    moved = archive.rename(destination / "Frequency.sciplot")
    shutil.rmtree(origin)

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    cli = Path(__file__).resolve().parents[1] / "skill/scripts/sciplot"
    target = "axis:xb"
    views = []
    original_view = PlotEditor._view

    def record_view(window, path, seal, **kwargs):
        views.append(path)
        original_view(window, path, seal, **kwargs)

    monkeypatch.setattr(PlotEditor, "_view", record_view)
    literal = {"idempotency_key": "cli-ticks", "plot_id": created["plot_id"], "base_revision": 1,
               "property": "axis.ticks", "target_id": target, "value": [1, 3, 7]}

    def cli_edit(mode):
        req = root / "edit.json"
        req.write_text(json.dumps({**literal, "mode": mode}))
        result = subprocess.run([cli, "plot", "intent", moved, "--request", req, "--json", "--direct"],
                                capture_output=True, text=True, timeout=75)
        assert result.returncode == 0, result.stdout + result.stderr
        return json.loads(result.stdout)

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def choose_ticks():
        window.axes.setCurrentIndex(window.axes.findData(target))
        window.edit_property.setCurrentIndex(window.edit_property.findData("axis.ticks"))
        assert window.review.isEnabled()

    def edit(ticks, *, save=True):
        prompts = []
        unchanged = file_sha256(moved)
        window.label.setText(ticks)

        def confirm():
            dialog = app.activeModalWidget()
            assert dialog.windowTitle() == "核对主刻度"
            assert any("Hz" in label.text() for label in dialog.findChildren(QtWidgets.QLabel))
            prompts.append(file_sha256(moved))
            buttons = dialog.findChild(QtWidgets.QDialogButtonBox)
            click(buttons.button(buttons.StandardButton.Save if save else buttons.StandardButton.Cancel))

        QtCore.QTimer.singleShot(0, confirm)
        click(window.review)
        assert prompts == [unchanged]

    window = PlotEditor(moved, socket_path=None, timeout=75)
    window.show()
    try:
        assert window.figures.isHidden()
        choose_ticks()
        assert window.label.text() == "" and "自动" in window.label.placeholderText()
        edit("2，6，9", save=False)
        assert file_sha256(moved) == initial.sha256 and window.summary["revision"] == 0
        edit("2，6，9")
        assert window.summary["revision"] == 1 and window.summary["axis_ticks"][target] == [2, 6, 9]
        assert "Set('MajorTicks/manualTicks', [2.0, 6.0, 9.0])" in views[-1].read_text()
        assert window.viewer.__class__.__module__ == "veusz.windows.plotwindow"

        after_manual = file_sha256(moved)
        planned = cli_edit("plan")
        assert not planned["saved"] and planned["before"] == [2, 6, 9] and planned["target_context"]["unit"] == "Hz"
        assert file_sha256(moved) == after_manual
        assert cli_edit("apply")["revision"] == 2

        choose_ticks()
        window.label.setText("4, 8")
        after_cli = file_sha256(moved)
        click(window.review)
        conflict = window.status.text()
        assert "未保存" in conflict and window.refresh.text() in conflict
        assert "草稿起点：2.0, 6.0, 9.0" in conflict and "磁盘版本：1, 3, 7" in conflict
        assert "草稿要求：4.0, 8.0" in conflict
        assert window.review.isEnabled() and window.label.text() == "4, 8"
        assert window.archive_request is None and window.summary["revision"] == 1
        assert file_sha256(moved) == after_cli
        click(window.refresh)
        choose_ticks()
        assert [float(number) for number in window.label.text().split(",")] == [1, 3, 7]
        edit("")
        assert window.summary["revision"] == 3 and window.summary["axis_ticks"][target] == {"mode": "automatic"}
        assert window.summary["scientific_hash"] == created["scientific_hash"]
        newest = file_sha256(moved)
        confirmed = cli_edit("apply")
        assert (confirmed["status"], confirmed["revision"], confirmed["current_revision"]) == ("already_saved", 2, 3)
        assert file_sha256(moved) == newest and list(destination.iterdir()) == [moved]

        # The other client adds a figure while Finder still shows the first.
        incoming = root / "incoming.csv"
        incoming.write_text("Temperature,Heat Flow\nC,W/g\nSample B,Sample B\n40,0.4\n46,-0.1\n55,0.2\n")
        with open_project_file(moved) as session:
            current_generation = session.opened_generation
        result = subprocess.run([cli, "task", "create", incoming, "--x", "temperature", "--y", "heat_flow",
                                "--append-to", moved, "--expected-generation", current_generation, "--json"],
                                capture_output=True, text=True, timeout=75)
        assert result.returncode == 0, result.stdout + result.stderr
        added = json.loads(result.stdout)["result"]
        appended_hash = file_sha256(moved)
        click(window.refresh)
        assert window.figures.isVisible()
        assert window.figures.currentData() == created["plot_id"]
        assert "vs Frequency (Hz)" in window.figures.currentText()
        assert "Sample B" in window.figures.itemText(window.figures.findData(added["plot_id"]))
        assert (window.summary["plot_id"], window.summary["revision"]) == (created["plot_id"], 3)
        assert window.summary["scientific_hash"] == created["scientific_hash"]
        window.figures.setCurrentIndex(window.figures.findData(added["plot_id"]))
        assert (window.summary["plot_id"], window.summary["revision"]) == (added["plot_id"], 0)
        assert window.summary["scientific_hash"] == added["scientific_hash"]
        assert file_sha256(moved) == appended_hash and list(destination.iterdir()) == [moved]
    finally:
        window.close()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

    with open_project_file(moved) as session:
        saved_sources = [session.store.resolve_source(source_id, version).read_bytes()
                         for source_id, versions in session.store.snapshot()["sources"].items() for version in versions]
        assert len(saved_sources) == 2 and source in saved_sources and incoming.read_bytes() in saved_sources
    assert all(not path.exists() for path in views)


@pytest.mark.comprehensive
def test_multi_figure_editor_opens_only_the_explicitly_selected_saved_plot(tmp_path, monkeypatch):
    from copy import deepcopy
    import subprocess
    import sys

    import pymupdf
    from PIL import Image
    from PyQt6 import QtCore, QtTest, QtWidgets
    from test_figure_document import request_for_figure

    from sciplot_core import archive_plot_view
    from sciplot_core.plot_backends.figure_marks import mark_path
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.project_lifecycle.project_file_summary import project_file_summary

    root = tmp_path.resolve()
    original = root / "original"
    project = original / "project"
    project.mkdir(parents=True)
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    plots = {}
    two_series_raw = b"Frequency,Modulus,Reference\nHz,Pa,Pa\n0,1,9\n5,5,12\n10,15,4\n"
    selected_curve, other_curve = "layer:modulus", "layer:reference"
    old_colors = ("#204060", "#506070")
    with closing(PlotService()) as service:
        for figure in ("A", "B"):
            folder = original / figure
            folder.mkdir()
            request = request_for_figure(folder)
            request["idempotency_key"] = figure
            spec = request["template_definition"]["figure_spec"]
            view = spec["views"][0]
            view["axes"][0]["label"] = f"Frequency {figure} (Hz)"
            if figure == "B":
                request["rule_id"] = "ordinary_xy"
                source = folder / "figure.csv"
                source.write_bytes(two_series_raw)
                binding = request["data_binding"]
                binding["data_sources"][0]["sha256"] = file_sha256(source)
                reference = deepcopy(binding["slots"]["modulus"])
                reference.update(series_id=other_curve, sample="Reference")
                reference["y"].update(column="Reference", column_index=2)
                binding["slots"]["reference"] = reference
                first = view["layers"][0]
                first["marks"][0]["style"]["line_color"] = old_colors[0]
                second = deepcopy(first)
                second.update(id=other_curve, label="Reference", legend={"visible": True, "label": "Reference"},
                              z_order=1, marks=[{"id": "mark:reference", "type": "line",
                                                "style": {"line_color": old_colors[1]}}])
                second["mappings"]["y"] = "column:2"
                view["layers"].append(second)
                spec["guides"][0]["layer_ids"].append(other_curve)
                spec["guides"][0]["order"].append(other_curve)
            saved = service.create(request, project=project)
            assert saved["ready_to_use"], saved
            plots[figure] = saved["plot_id"]
    archive = original / "Original.sciplot"
    initial = create_project_file(archive, store, expected_generation=store.snapshot()["generation"])
    delivery = root / "Delivery"
    delivery.mkdir()
    moved = archive.rename(delivery / "Moved.sciplot")
    shutil.rmtree(original)

    def figure_a():
        summary = project_file_summary(moved, plots["A"])
        # Saving B advances the shared archive generation.
        del summary["generation"]
        return summary

    before_a = figure_a()

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def native_curve_state(window):
        native = window.viewer.document
        colors = tuple(native.resolveSettingPath(None, mark_path("view:A", layer, mark) + "/PlotLine/color").get()
                       for layer, mark in ((selected_curve, "mark:line"), (other_curve, "mark:reference")))
        return colors, {name: item.data.tolist() for name, item in native.data.items()}

    def edit_current(window, edits, button=QtWidgets.QDialogButtonBox.StandardButton.Save, *,
                     expect_review=True, check_draft=None):
        reviewed = []

        def review():
            dialog = app.activeModalWidget()
            reviewed.append((dialog.windowTitle(), file_sha256(moved), [
                label.text() for label in dialog.findChildren(QtWidgets.QLabel)]))
            click(dialog.findChild(QtWidgets.QDialogButtonBox).button(button))

        def compose():
            draft = app.activeModalWidget()
            assert draft is window._presentation_draft
            for target, prop, value in edits:
                draft.target.setCurrentIndex(draft.target.findData(target))
                draft.prop.setCurrentIndex(draft.prop.findData(prop))
                draft.value.setText(value)
                click(draft.add_edit)
            if check_draft:
                check_draft(draft)
            if expect_review:
                QtCore.QTimer.singleShot(0, review)
            click(draft.review)
            if app.activeModalWidget() is draft:
                click(draft.close_draft)

        assert window.presentation.isVisible() and window.presentation.isEnabled()
        QtCore.QTimer.singleShot(0, compose)
        click(window.presentation)
        assert len(reviewed) == int(expect_review)
        return reviewed

    windows = []
    try:
        # Finder dispatches this exact constructor without a figure argument.
        window = PlotEditor(moved, socket_path=None, timeout=75)
        windows.append(window)
        window.show()
        assert window.figures.isVisible() and window.figures.currentData() is None
        assert not window.axes.isEnabled() and not window.review.isEnabled()
        assert not window.summary and window.viewer is None
        assert not window.export_pdf.isEnabled() and not window.export_tiff.isEnabled()
        file_menu = next(action for action in window.menuBar().actions() if action.text() == "文件")
        actions = file_menu.menu().actions()
        assert actions[:2] == [window.export_pdf, window.export_tiff]
        assert [action.text() for action in actions] == [
            "导出当前图 PDF…", "导出当前图 300 dpi TIFF…", "导出当前图 PDF + 300 dpi TIFF 到新文件夹…"]
        assert not actions[2].isEnabled()
        assert not window.presentation.isVisible()
        assert {window.figures.itemData(i) for i in range(window.figures.count())} == set(plots.values())
        assert "Frequency A (Hz)" in window.figures.itemText(window.figures.findData(plots["A"]))
        assert "Frequency B (Hz)" in window.figures.itemText(window.figures.findData(plots["B"]))
        assert file_sha256(moved) == initial.sha256

        def failed_worker(*args, **kwargs):
            subprocess.run([sys.executable, "-c", "raise SystemExit(7)"], check=True)

        # The real QComboBox signal owns this failure. PyQt would otherwise
        # terminate the process when the native-view operation fails.
        with monkeypatch.context() as render_test:
            render_test.setattr(PlotEditor, "_view", failed_worker)
            window.figures.setCurrentIndex(window.figures.findData(plots["B"]))
            assert window.figures.currentData() is None
            assert "原生绘图未完成" in window.status.text()
            assert window.viewer is None and file_sha256(moved) == initial.sha256

        from sciplot_core.plot_engine import managed_source_append

        with monkeypatch.context() as open_test:
            def unexpected_append_scan(*_a, **_kw):
                pytest.fail("Archive views must not compute source append capabilities.")

            open_test.setattr(managed_source_append, "append_targets", unexpected_append_scan)
            window.figures.setCurrentIndex(window.figures.findData(plots["B"]))
        assert window.summary["plot_id"] == plots["B"] and window.summary["revision"] == 0
        assert window.viewer.__class__.__module__ == "veusz.windows.plotwindow"
        assert window.presentation.isVisible() and window.presentation.isEnabled()
        assert not window.axes.isVisible() and not window.review.isVisible()
        before_colors, before_data = native_curve_state(window)
        assert before_colors == old_colors
        before_b_science = window.summary["scientific_hash"]
        heading, before_save, reviewed = edit_current(window, [("axis:xb", "axis.label", "Edited B (Hz)")])[0]
        assert heading == "核对坐标轴标题" and before_save == initial.sha256
        assert any("Frequency B (Hz)" in text and "Edited B (Hz)" in text for text in reviewed)
        assert window.summary["plot_id"] == plots["B"] and window.summary["revision"] == 1
        assert window.summary["edit_targets"]["axis:xb"]["label"] == "Edited B (Hz)"
        after_b = file_sha256(moved)
        assert after_b != initial.sha256
        assert figure_a() == before_a

        tiff = delivery / "Selected B.tiff"
        tiff_names = iter(("", str(tiff.with_suffix("")), str(tiff)))
        actual_handoff = archive_plot_view.project_file_handoff
        tiff_receipts = []

        def choose_tiff(_window, title, proposed, file_filter, **_options):
            from hashlib import sha256

            figure_key = sha256(plots["B"].encode()).hexdigest()[:10]
            assert title == "导出当前图 300 dpi TIFF" and Path(proposed) == moved.with_name(
                f"{moved.stem} - {figure_key}.tiff")
            assert file_filter == "TIFF (*.tiff *.tif)"
            return next(tiff_names), file_filter

        def record_tiff_handoff(service, archive, request, **kwargs):
            assert service is window._archive_service
            assert request["formats"] == ["tiff_300"]
            result = actual_handoff(service, archive, request, **kwargs)
            [selected_tiff] = result["exports"]
            assert selected_tiff["format"] == "tiff_300"
            tiff_receipts.append((result["plot_id"], result["revision"], selected_tiff["sha256"]))
            return result

        with monkeypatch.context() as tiff_test:
            tiff_test.setattr(QtWidgets.QFileDialog, "getSaveFileName", choose_tiff)
            tiff_test.setattr(archive_plot_view, "project_file_handoff", record_tiff_handoff)
            assert window.export_tiff.isEnabled()
            window.export_tiff.trigger()
            assert set(delivery.iterdir()) == {moved} and not tiff_receipts
            window.export_tiff.trigger()
            assert "已导出修订 1" in window.status.text()
            assert set(delivery.iterdir()) == {moved, tiff}
            tiff_bytes = tiff.read_bytes()
            window.export_tiff.trigger()
            assert "目标文件已存在" in window.status.text() and tiff.read_bytes() == tiff_bytes
        assert tiff_receipts == [(plots["B"], 1, file_sha256(tiff))]
        with Image.open(tiff) as raster:
            assert raster.format == "TIFF" and raster.n_frames == 1
            assert raster.tag_v2[282] == raster.tag_v2[283] == 300 and raster.tag_v2[296] == 2
        assert file_sha256(moved) == after_b

        target = delivery / "Selected B.pdf"
        with monkeypatch.context() as export_test:
            export_test.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(target), ""))
            export_test.setattr(ManagedVeuszCompiler, "_run", failed_worker)
            window.export_pdf.trigger()
            assert "原生绘图未完成" in window.status.text()
            assert window.export_pdf.isEnabled() and not target.exists() and file_sha256(moved) == after_b
        names = iter(("", str(target.with_suffix("")), str(target), str(delivery / "stale.pdf")))
        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_kw: (next(names), "PDF (*.pdf)"))
        assert window.export_pdf.isEnabled()
        window.export_pdf.trigger()
        assert set(delivery.iterdir()) == {moved, tiff}
        window.export_pdf.trigger()
        assert "已导出修订 1" in window.status.text()
        with pymupdf.open(target) as pdf:
            assert "Edited B (Hz)" in pdf[0].get_text()
            assert "Frequency A (Hz)" not in pdf[0].get_text()
        selected_bytes = target.read_bytes()
        window.export_pdf.trigger()
        assert "目标文件已存在" in window.status.text() and target.read_bytes() == selected_bytes
        assert file_sha256(moved) == after_b

        window.figures.setCurrentIndex(window.figures.findData(plots["A"]))
        assert window.summary["plot_id"] == plots["A"] and window.summary["revision"] == 0
        assert window.axes.currentData() is None and not window.review.isEnabled()
        assert not window.presentation.isVisible()
        window.axes.setCurrentIndex(window.axes.findData("axis:xb"))
        assert window.label.text() == "Frequency A (Hz)"

        # The editor entry used by --figure bypasses the chooser entirely.
        direct = PlotEditor(moved, socket_path=None, timeout=75, figure_id=plots["B"])
        windows.append(direct)
        direct.show()
        assert direct.figures.isHidden() and direct.summary["plot_id"] == plots["B"]
        assert direct.summary["revision"] == 1 and direct.viewer is not None
        # Switching in Finder and opening one figure via CLI both skip building
        # sibling labels; the suggested export path must still identify the figure.
        proposals = []
        with monkeypatch.context() as selection_test:
            def cancel_export(_window, _title, proposed, file_filter, **_options):
                proposals.append(Path(proposed).name)
                return "", file_filter

            selection_test.setattr(QtWidgets.QFileDialog, "getSaveFileName", cancel_export)
            window.export_pdf.trigger()
            direct.export_pdf.trigger()
        from hashlib import sha256

        assert proposals == [f"{moved.stem} - {sha256(plots[k].encode()).hexdigest()[:10]}.pdf"
                             for k in ("A", "B")]
        assert direct.summary["edit_targets"]["axis:xb"]["label"] == "Edited B (Hz)"
        assert file_sha256(moved) == after_b and set(delivery.iterdir()) == {moved, target, tiff}

        window.figures.setCurrentIndex(window.figures.findData(plots["B"]))

        def reopen_during_draft(draft):
            with closing(PlotService()) as service:
                changed = service.intent(moved, {"mode": "apply", "property": "axis.label", "target_id": "axis:xb",
                    "plot_id": plots["B"], "base_revision": 1, "idempotency_key": "new-b", "value": "Newest B (Hz)"})
                assert changed["revision"] == 2
            latest_during = file_sha256(moved)
            window.refresh_on_reopen()
            assert "已保留你的草稿" in draft.message.text()
            assert window.summary["revision"] == 1 and draft.pending.count() == 1
            assert file_sha256(moved) == latest_during

        edit_current(window, [("axis:xb", "axis.label", "Uncommitted B (Hz)")],
                     expect_review=False, check_draft=reopen_during_draft)
        latest = file_sha256(moved)
        assert "未保存" in window.status.text()
        window.refresh_on_reopen()
        assert window.figures.currentData() == plots["B"] and window.summary["revision"] == 2
        assert window.summary["edit_targets"]["axis:xb"]["label"] == "Newest B (Hz)"
        assert file_sha256(moved) == latest
        window.figures.setCurrentIndex(window.figures.findData(plots["A"]))
        direct.export_pdf.trigger()
        assert "项目或图已更新" in direct.status.text()
        assert not direct.export_pdf.isEnabled() and not direct.export_tiff.isEnabled()
        assert file_sha256(moved) == latest and set(delivery.iterdir()) == {moved, target, tiff}

        heading, before_save, recovery = edit_current(direct, [(selected_curve, "style.line.color", "#ab147c")],
            QtWidgets.QDialogButtonBox.StandardButton.Cancel)[0]
        assert heading == "核对当前图的修改" and before_save == latest
        assert any("草稿基于修订 1" in text and "磁盘已保存修订 2" in text and "#ab147c" in text
                   for text in recovery)
        assert direct.summary["revision"] == 1 and file_sha256(moved) == latest

        click(direct.refresh)
        assert direct.summary["plot_id"] == plots["B"] and direct.summary["revision"] == 2
        assert direct.summary["edit_targets"]["axis:xb"]["label"] == "Newest B (Hz)"
        assert direct.presentation.isEnabled() and direct.export_pdf.isEnabled() and direct.export_tiff.isEnabled()
        assert figure_a() == before_a and file_sha256(moved) == latest

        new_color = "#ab147c"
        edits = [(selected_curve, "style.line.color", new_color),
                 (selected_curve, "style.line.width_pt", "1.7"),
                 (selected_curve, "series.display_label", "Selected native"),
                 ("axis:xb", "axis.label", "Final B (Hz)")]

        def check_draft(draft):
            assert draft.pending.count() == 4
            draft.target.setCurrentIndex(draft.target.findData(other_curve))
            draft.prop.setCurrentIndex(draft.prop.findData("style.line.color"))
            draft.value.setText("#ab14")
            click(draft.add_edit)
            assert draft.pending.count() == 4 and "格式不正确" in draft.message.text()
            draft.value.setText("#ed147d")
            click(draft.add_edit)
            assert draft.pending.count() == 5
            click(draft.remove_edit)
            assert draft.pending.count() == 4

        for answer in (QtWidgets.QDialogButtonBox.StandardButton.Cancel, QtWidgets.QDialogButtonBox.StandardButton.Save):
            heading, before_save, review = edit_current(direct, edits, answer, check_draft=check_draft)[0]
            assert heading == "核对当前图的修改" and before_save == latest
            assert any(old_colors[0] in line and new_color in line and "Final B (Hz)" in line
                       and "Selected native" in line and "1.7" in line for line in review)
            if answer == QtWidgets.QDialogButtonBox.StandardButton.Cancel:
                assert direct.summary["revision"] == 2 and file_sha256(moved) == latest
        assert direct.summary["revision"] == 3 and direct.summary["scientific_hash"] == before_b_science
        assert direct.summary["edit_targets"][selected_curve]["label"] == "Selected native"
        assert native_curve_state(direct) == ((new_color, old_colors[1]), before_data)
        assert file_sha256(moved) != latest and figure_a() == before_a
        window.figures.setCurrentIndex(window.figures.findData(plots["B"]))
        assert window.summary["revision"] == 3 and native_curve_state(window) == native_curve_state(direct)
        with open_project_file(moved) as session:
            assert two_series_raw in [session.store.resolve_source(source_id, version).read_bytes()
                                      for source_id, versions in session.store.snapshot()["sources"].items()
                                      for version in versions]
    finally:
        for window in windows:
            window.close()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)


@pytest.mark.comprehensive
def test_native_saved_figure_batches_marker_line_and_axis_without_changing_science(tmp_path):
    import json
    import subprocess

    from PyQt6 import QtCore, QtTest, QtWidgets

    from sciplot_core.plot_backends.figure_marks import mark_path
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_ir.figure_document import figure_spec
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure

    original = tmp_path / "ordinary.csv"
    raw = b"Temperature,Heat Flow\nC,W/g\nSample,Sample\n66,-0.023\n61,0.008\n61,\n53,-0.016\n"
    original.write_bytes(raw)
    archive = tmp_path / "figure.sciplot"
    run = subprocess.run([str(Path(__file__).resolve().parents[1] / "skill/scripts/sciplot"),
                          "task", "create", str(original), "--x", "temperature", "--y", "heat_flow",
                          "--project-file", str(archive), "--task-dir", str(tmp_path / "draft"), "--json"],
                         capture_output=True, text=True, timeout=75, check=False)
    assert run.returncode == 0, run.stdout + run.stderr
    created = json.loads(run.stdout)["result"]
    initial = archive.read_bytes()
    original.unlink()

    with project_file_figure(archive, created["plot_id"]) as (_session, _owner, before):
        initial_spec = figure_spec(before)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(archive, socket_path=None, timeout=75)
    window.show()
    choose = QtWidgets.QDialogButtonBox.StandardButton
    pending_count = []
    prompts = []

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def review(answer):
        confirmation = app.activeModalWidget()
        labels = [label.text() for label in confirmation.findChildren(QtWidgets.QLabel)]
        labels.extend(detail.toPlainText() for detail in confirmation.findChildren(QtWidgets.QPlainTextEdit))
        prompts.append((confirmation.windowTitle(), "\n".join(labels), archive.read_bytes()))
        click(confirmation.findChild(QtWidgets.QDialogButtonBox).button(answer))

    def compose():
        draft = app.activeModalWidget()
        [layer] = [target for target, item in window.summary["edit_targets"].items()
                   if "style.point.marker" in item["properties"]]

        def add(target, prop, value):
            draft.target.setCurrentIndex(draft.target.findData(target))
            index = draft.prop.findData(prop)
            assert index >= 0
            draft.prop.setCurrentIndex(index)
            if prop == "style.point.marker":
                draft.markers.setCurrentText(value)
            else:
                draft.value.setText(value)
            click(draft.add_edit)

        assert not draft.review.isEnabled()
        add(layer, "style.line.width_pt", "-1")
        click(draft.review)
        assert "未保存" in draft.message.text() and archive.read_bytes() == initial
        # Updating the same field replaces the draft row rather than adding
        # another auth or an invalid duplicate target.
        add(layer, "style.line.width_pt", "2.1")
        add(layer, "style.point.marker", "diamond")
        add(layer, "style.point.marker_thin_factor", "3")
        add("axis:x", "axis.label", "Acquisition temperature (C)")
        add(layer, "series.display_label", "Run 1")
        assert draft.pending.count() == 5
        QtCore.QTimer.singleShot(0, lambda: review(choose.Cancel))
        click(draft.review)
        pending_count.append(draft.pending.count())
        assert archive.read_bytes() == initial
        QtCore.QTimer.singleShot(0, lambda: review(choose.Save))
        click(draft.review)

    try:
        assert window.presentation.isVisible() and not window.review.isVisible()
        QtCore.QTimer.singleShot(0, compose)
        click(window.presentation)
        assert pending_count == [5]
        assert len(prompts) == 2
        for heading, text, published in prompts:
            assert heading == "核对当前图的修改" and published == initial
            assert all(value in text for value in ("diamond", "数据点间隔", "2.1", "Run 1", "Acquisition temperature"))
        assert window.summary["revision"] == created["revision"] + 1
        assert window.summary["scientific_hash"] == created["scientific_hash"]
        with project_file_figure(archive, created["plot_id"]) as (session, _owner, after):
            final_spec = figure_spec(after)
            assert before["scientific"] == after["scientific"]
            assert initial_spec["layout"] == final_spec["layout"]
            [view] = final_spec["views"]
            [trace] = view["layers"]
            line = next(mark for mark in trace["marks"] if mark["type"] == "line")
            point = next(mark for mark in trace["marks"] if mark["type"] == "point")
            native = window.viewer.document
            line_path = mark_path(view["id"], trace["id"], line["id"])
            point_path = mark_path(view["id"], trace["id"], point["id"])
            assert native.resolveSettingPath(None, line_path + "/PlotLine/width").get() == "2.1pt"
            assert native.resolveSettingPath(None, point_path + "/marker").get() == "diamond"
            assert native.resolveSettingPath(None, point_path + "/thinfactor").get() == 3
            assert [session.store.resolve_source(source, version).read_bytes()
                    for source, versions in session.store.snapshot()["sources"].items()
                    for version in versions] == [raw]

        # A second client can modify the same figure while the confirmed plan
        # is on screen. A definitive apply rejection must not erase the draft.
        race_observation = []
        external_bytes = []
        previous = window.summary["revision"]

        def stale_apply():
            draft = app.activeModalWidget()
            draft.target.setCurrentIndex(draft.target.findData("axis:x"))
            draft.prop.setCurrentIndex(draft.prop.findData("axis.label"))
            draft.value.setText("Do not overwrite")
            click(draft.add_edit)

            def other_client_then_confirm():
                with closing(PlotService()) as service:
                    saved = service.intent(archive, {
                        "mode": "apply", "plot_id": created["plot_id"], "base_revision": previous,
                        "idempotency_key": "second-client-won", "property": "axis.label",
                        "target_id": "axis:x", "value": "Second client's axis",
                    })
                    assert saved["revision"] == previous + 1
                external_bytes.append(archive.read_bytes())
                confirmation = app.activeModalWidget()
                click(confirmation.findChild(QtWidgets.QDialogButtonBox).button(choose.Save))

            QtCore.QTimer.singleShot(0, other_client_then_confirm)
            click(draft.review)
            race_observation.append((draft.isVisible(), draft.pending.count(), draft.message.text()))
            if draft.isVisible():
                click(draft.close_draft)

        QtCore.QTimer.singleShot(0, stale_apply)
        click(window.presentation)
        [(visible, count, detail)] = race_observation
        assert visible and count == 1 and "未保存" in detail, race_observation
        assert not window.presentation.isEnabled()
        assert archive.read_bytes() == external_bytes[0]
    finally:
        window.close()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)


@pytest.mark.comprehensive
def test_editor_leaves_pending_only_after_explicit_current_absence(tmp_path, monkeypatch, capfd):
    from PyQt6 import QtCore, QtTest, QtWidgets
    from sciplot_core import plot_editor
    from sciplot_core.cli import main
    import json

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")
    source = tmp_path / "sample.csv"
    source.write_text("Time,Stress\ns,Pa\n0,0.1\n1,0.2\n")
    archive, other = tmp_path / "Selected.sciplot", tmp_path / "Other.sciplot"
    for path in (archive, other):
        assert main(["task", "create", str(source), "--x", "time", "--y", "stress",
                     "--project-file", str(path), "--json"]) == 0
        assert json.loads(capfd.readouterr().out)["result"]["status"] == "saved"

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = plot_editor.PlotEditor(archive, socket_path=None, timeout=2)

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def axis_edit(label):
        return {**plot_editor.editor_intent_address(window.summary), "property": "axis.label",
                "target_id": "axis:x", "value": label}

    def pending(label):
        plan = window._archive_service.intent(archive, {**axis_edit(label), "mode": "plan"})
        window._show_archive_unconfirmed(plan["apply_request"])
        return plan["apply_request"]

    def no_writer(*_a, **_k):
        pytest.fail("Checking or leaving a pending save re-submitted the operation.")

    try:
        window.show()
        assert window.summary["revision"] == 0 and window.leave_pending.isHidden()
        baseline = archive.read_bytes()
        absent = pending("Must not be saved")
        with monkeypatch.context() as check:
            check.setattr(window._archive_service, "intent", no_writer)
            click(window.retry)
            assert window.leave_pending.isVisible() and window.archive_request == absent
            assert "现在没有记录" in window.status.text()
            assert not window.presentation.isEnabled()
            window.refresh_on_reopen()
            assert window.leave_pending.isVisible() and window.archive_request == absent
            click(window.leave_pending)
            assert archive.read_bytes() == baseline and window.summary["revision"] == 0
            assert window.archive_request is None and window.presentation.isEnabled()
            assert window.retry.isHidden() and window.leave_pending.isHidden()
            assert not window.export_saved.isEnabled()

        monkeypatch.setattr(plot_editor, "approve_edit", lambda *_a, **_k: True)
        assert window._edit_archive(axis_edit("New explicit edit"))
        assert window.summary["revision"] == 1
        assert window.summary["edit_targets"]["axis:x"]["label"] == "New explicit edit"

        # A definitive absence check is not permission to dismiss a save that arrives later.
        late = pending("Committed after the first lookup")
        click(window.retry)
        assert window.leave_pending.isVisible()
        with closing(PlotService()) as other_window:
            published = other_window.intent(archive, late)
        latest = archive.read_bytes()
        with monkeypatch.context() as check:
            check.setattr(window._archive_service, "intent", no_writer)
            click(window.leave_pending)
            assert "已确认保存修订 2" in window.status.text() and window.export_saved.isEnabled()
            assert window.export_saved.data()["revision_token"] == published["revision_token"]
            assert window.archive_request is None and window.leave_pending.isHidden()
            assert archive.read_bytes() == latest

        unknowable = pending("Not allowed to clear")
        click(window.retry)
        assert window.leave_pending.isVisible()
        original = tmp_path / "Original.sciplot"
        archive.replace(original)
        with monkeypatch.context() as check:
            check.setattr(window._archive_service, "intent", no_writer)
            click(window.leave_pending)
            assert "未能确认" in window.status.text() and window.leave_pending.isHidden()
            assert window.archive_request == unknowable and not window.presentation.isEnabled()
            assert not archive.exists() and original.read_bytes() == latest

            original.replace(archive)
            click(window.retry)
            assert window.leave_pending.isVisible()
            other_bytes = other.read_bytes()
            other.replace(archive)
            click(window.leave_pending)
            assert "不是原项目" in window.status.text() and window.leave_pending.isHidden()
            assert window.archive_request == unknowable and not window.presentation.isEnabled()
            assert archive.read_bytes() == other_bytes
    finally:
        window.close()
        app.processEvents()


@pytest.mark.comprehensive
def test_open_native_view_only_reuses_exact_audited_archive_for_physical_export(tmp_path, monkeypatch):
    import pymupdf
    from PIL import Image
    from PyQt6 import QtWidgets

    from sciplot_core import archive_plot_view
    from sciplot_core.cli import main
    from sciplot_core.plot_backends import managed
    from sciplot_core.plot_editor import PlotEditor

    raw = b"Temperature (C),Force (N)\n53,2\n58,3\n60,4\n62,9\n"
    source, archive = tmp_path / "raw.csv", tmp_path / "study.sciplot"
    source.write_bytes(raw)
    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")
    assert main(["task", "create", str(source), "--x", "temperature", "--y", "force",
                 "--project-file", str(archive), "--task-dir", str(tmp_path / "task")]) == 0
    untouched = archive.read_bytes()
    calls = []
    worker = managed.run_worker

    def count_worker(argv, **kwargs):
        calls.append((argv[3], "--preview" in argv))
        return worker(argv, **kwargs)

    monkeypatch.setattr(managed, "run_worker", count_worker)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w = PlotEditor(archive, socket_path=None, timeout=75)
    w.show()
    view = w.summary["native_export_view"]
    handoffs = []
    actual_handoff = archive_plot_view.project_file_handoff

    def select(*args, **kwargs):
        handoffs.append((args[2]["formats"], kwargs.get("selection")))
        return actual_handoff(*args, **kwargs)

    monkeypatch.setattr(archive_plot_view, "project_file_handoff", select)
    out = tmp_path / "pair"
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(out), ""))
    try:
        [pair] = [item for menu in w.menuBar().actions() if menu.text() == "文件" for item in menu.menu().actions()
                  if "PDF + 300 dpi TIFF" in item.text()]
        assert pair.isEnabled() and calls == [("compile-plot-ir", False)]
        assert not list(view.session.store.root.rglob("preview*.png"))
        pair.trigger()
        assert {p.suffix for p in out.iterdir()} == {".pdf", ".tiff"}, w.status.text()
        assert len(handoffs) == 1 and handoffs[0][0] == ["pdf", "tiff_300"]
        assert handoffs[0][1][0] is view.session
        assert calls == [("compile-plot-ir", False), ("inspect-plot-ir", False)]
        [pdf_path] = out.glob("*.pdf")
        with pymupdf.open(pdf_path) as pdf:
            page = pdf[0]
            assert "Temperature" in page.get_text() and page.get_drawings() and not page.get_images()
            points = tuple(page.rect)[2:]
        [tiff] = out.glob("*.tiff")
        with Image.open(tiff) as image:
            assert image.tag_v2[282] == image.tag_v2[283] == 300 and image.tag_v2[296] == 2
            assert image.size == pytest.approx(tuple(p * 300 / 72 for p in points), abs=2)
        stable_bytes = pdf_path.read_bytes()
        out = tmp_path / "repeat.pdf"
        w.export_pdf.trigger()
        assert out.read_bytes() == stable_bytes and len(calls) == 2
        exact = view.native.read_bytes()
        view.native.write_bytes(exact + b"# externally changed private workspace\n")
        out = tmp_path / "modified-prohibited.pdf"
        w.export_pdf.trigger()
        assert not out.exists() and "artifact changed" in w.status.text() and len(handoffs) == 2
        assert view.native.read_bytes() != exact
        view.native.write_bytes(exact)
        staged = []

        def concurrent_update(*args, **kwargs):
            result = actual_handoff(*args, **kwargs)
            with closing(PlotService()) as service:
                saved = service.intent(archive, {
                    "mode": "apply", "plot_id": w.summary["plot_id"], "base_revision": w.summary["revision"],
                    "idempotency_key": "other-client", "property": "axis.label",
                    "target_id": "axis:x", "value": "Concurrent axis",
                })
            assert saved["revision"] == w.summary["revision"] + 1
            staged.append(archive.read_bytes())
            return result

        assert archive.read_bytes() == untouched and source.read_bytes() == raw
        monkeypatch.setattr(archive_plot_view, "project_file_handoff", concurrent_update)
        out = tmp_path / "stale-prohibited.pdf"
        w.export_pdf.trigger()
        assert not out.exists() and "图已更新" in w.status.text()
        assert archive.read_bytes() == staged[0] and source.read_bytes() == raw
        assert w.summary["revision_token"].revision == 0
    finally:
        w.close()
        app.processEvents()
