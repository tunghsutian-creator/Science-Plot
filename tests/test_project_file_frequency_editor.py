"""Real GUI point/terminal inspection and independent Official Daily delivery."""

from contextlib import contextmanager, suppress
from dataclasses import replace
import csv
from hashlib import sha256
import os
from pathlib import Path
import shutil
import signal
import sys

import pytest


@pytest.mark.comprehensive
def test_moved_frequency_editor_and_official_daily_publish_one_exact_report(tmp_path, monkeypatch):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PyQt6 import QtCore, QtTest, QtWidgets
    import pymupdf
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_editor import _run
    from test_rheology_mean_suite_publication import _mean_input

    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core import plot_editor_frequency
    from sciplot_core.plot_editor_frequency import FrequencyInspector
    from sciplot_core.plot_protocol.paths import read_owner
    from sciplot_core.project_lifecycle import project_file

    input_dir, sources = _mean_input(tmp_path)
    digests = [sha256(source.read_bytes()).hexdigest() for source in sources]
    seeded = tmp_path / "new exact frequency archive.sciplot"
    result, _ = _run("task", "create", input_dir, "--rule", "rheology_frequency_sweep", "--project-file", seeded,
                     "--task-dir", tmp_path / "create")
    assert seeded.is_file(), result
    assert digests == [sha256(source.read_bytes()).hexdigest() for source in sources]
    shutil.rmtree(input_dir)
    destination = tmp_path / "relocated"
    destination.mkdir()
    archive = seeded.rename(destination / "four frequency views.sciplot")
    original_bytes = archive.read_bytes()

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(archive, socket_path=None, timeout=75, figure_id="storage_modulus_vs_frequency")
    window.show()
    errors, selected = [], {}
    held = window.summary["native_export_view"]
    private_root = held.session.store.root
    source_token = window.summary["revision_token"]
    project_id = window.summary["project_id"]
    with pytest.raises(ValueError, match="当前图或项目已更改"):
        held.require_current_observation(archive, project_id, replace(source_token, scientific_hash="0" * 64))
    with pytest.raises(ValueError, match="当前图或项目已更改"):
        held.require_current_observation(archive, "other-project", source_token)
    reader_calls, archive_opens = [], []
    read_page, read_report = plot_editor_frequency.read_frequency_page, plot_editor_frequency.read_frequency_terminal
    real_archive_open = project_file._regular_file

    @contextmanager
    def count_archive_open(*args, **kwargs):
        archive_opens.append(args[0])
        with real_archive_open(*args, **kwargs) as stream:
            yield stream

    def count_actual_page(session, owner, document, **selection):
        assert session is held.session and document is held.document
        reader_calls.append(("page", selection["point_start"], selection["page_size"]))
        return read_page(session, owner, document, **selection)

    def count_actual_report(session, owner, document, selector):
        assert session is held.session and document is held.document
        reader_calls.append(("terminal",))
        return read_report(session, owner, document, selector)
    blocked, gui_delivery = tmp_path / "already exists", tmp_path / "GUI selected paper output"
    blocked.mkdir()
    (blocked / "do not overwrite").write_text("existing")
    next_paths = iter((blocked, gui_delivery))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(next(next_paths)), ""))

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def choose_index(box, contains):
        return next(index for index in range(box.count()) if contains in box.itemText(index))

    def inspect_and_deliver():
        dialog = app.activeModalWidget()
        try:
            assert isinstance(dialog, FrequencyInspector)
            assert dialog.condition.count() == 3
            assert reader_calls == [("page", 0, 20)] and not archive_opens
            next_condition = choose_index(dialog.condition, "150")
            if dialog.condition.currentIndex() != next_condition:
                dialog.condition.setCurrentIndex(next_condition)
                assert reader_calls == [("page", 0, 20)] * 2
            assert not archive_opens
            assert dialog.points.count() == 16, dialog.details.toPlainText()
            assert "n = 1" in dialog.details.toPlainText() and digests[0] in dialog.details.toPlainText()
            before_condition = list(reader_calls)
            dialog.condition.setCurrentIndex(choose_index(dialog.condition, "210"))
            assert reader_calls == [*before_condition, ("page", 0, 20)] and not archive_opens
            before_point = list(reader_calls)
            dialog.points.setCurrentIndex(choose_index(dialog.points, "6.25"))
            assert reader_calls == before_point and not archive_opens
            details = dialog.details.toPlainText()
            assert "565" in details and "n = 2" in details and all(digest in details for digest in digests), details
            assert all(f"原始列 {index}" in details for index in (3, 4)), details
            assert "原始行 25" in details and "rad/s" in details and "Pa" in details
            click(dialog.terminal)
            assert reader_calls == [*before_point, ("terminal",)] and not archive_opens
            report = dialog.endpoint.toPlainText()
            assert "565" in report and "6.25" in report and "不是零频平台" in report, report
            selected["target"] = dialog.condition.currentData()
            selected["point_index"] = dialog.points.currentData()["point_index"]
            # Publication performs its own exact byte/CAS checks; the counters above
            # isolate current-session observations, not the separate export owner.
            click(dialog.export)
            assert "目标文件已存在" in dialog.notice.text() and list(blocked.iterdir()) == [blocked / "do not overwrite"]
            assert archive.read_bytes() == original_bytes
            click(dialog.export)
            assert "已导出修订 0" in dialog.notice.text(), dialog.notice.text()
            assert gui_delivery.is_dir() and len(list(gui_delivery.iterdir())) == 2
            assert archive.read_bytes() == original_bytes
        except Exception as error:
            errors.append(error)
        finally:
            if dialog is not None:
                dialog.reject()

    try:
        QtTest.QTest.qWait(150)
        assert window.viewer.__class__.__module__ == "veusz.windows.plotwindow"
        assert not window.viewer.pixmapitem.pixmap().isNull() and window.summary["figure_count"] == 4
        [menu] = [item.menu() for item in window.menuBar().actions() if item.text() == "频率扫描" and item.isVisible()]
        [action] = menu.actions()
        with monkeypatch.context() as observed:
            observed.setattr(project_file, "_regular_file", count_archive_open)
            observed.setattr(plot_editor_frequency, "read_frequency_page", count_actual_page)
            observed.setattr(plot_editor_frequency, "read_frequency_terminal", count_actual_report)
            QtCore.QTimer.singleShot(0, inspect_and_deliver)
            action.trigger()
        assert not errors, errors
        plot, revision = window.summary["plot_id"], window.summary["revision_token"].to_payload()
        expected = {"expected_project_id": window.summary["project_id"], "expected_revision": revision}
        next_delivery = tmp_path / "Daily selected paper output"

        async def peer(parameters):
            async with Client(stdio_client(parameters, errlog=sys.__stderr__), read_timeout_seconds=90) as client:
                description = {**expected, "target": selected["target"]}
                args = {"target": str(archive), "figure_id": plot}
                point_index = selected["point_index"]
                trace = await _call(client, "sciplot_project_open", {**args, "description": {
                    **description, "scope": "curve_trace", "point_start": point_index, "point_end": point_index + 1,
                }})
                assert trace["current_revision"] == revision
                [point] = trace["points"]
                assert point["mapped"] == {"x": 6.25, "y": 565.0} and point["contributor_count"] == 2
                assert {row["sha256"] for row in point["contributors"] if row["contributes"]} == set(digests)
                report = await _call(client, "sciplot_project_open", {**args, "description": {
                    **description, "scope": "frequency_terminal",
                }})
                assert report["revision_token"] == revision
                assert report["endpoint"]["point_index"] == point_index and report["endpoint"]["n"] == 2
                return await _call(client, "sciplot_plot_export", {"plot": str(archive), "handoff": {
                    **expected, "plot_id": plot, "revision": 0, "output_dir": str(next_delivery),
                    "formats": ["pdf", "source_data"],
                }})

        with socket_directory(prefix="sp-e14-", endpoints=("e.sock",)) as directory:
            socket = Path(directory) / "e.sock"
            monkeypatch.setenv("SCIPLOT_ENGINE_SOCKET", str(socket))
            try:
                receipt = anyio.run(peer, _parameters(cli=True, profile="daily"))
            finally:
                with suppress(OSError, TypeError, KeyError):
                    os.kill(read_owner(socket)["pid"], signal.SIGTERM)
        assert all(receipt[key] == revision[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash"))
        [gui_csv], [daily_csv] = gui_delivery.glob("*.csv"), next_delivery.glob("*.csv")
        assert all(digest in gui_csv.read_text() for digest in digests)
        [gui_pdf], [daily_pdf] = gui_delivery.glob("*.pdf"), next_delivery.glob("*.pdf")

        def contributions(path, pdf):
            with path.open(newline="") as handle:
                rows = list(csv.DictReader(handle))
            expected_pdf = sha256(pdf.read_bytes()).hexdigest()
            assert {row.pop("pdf_sha256") for row in rows} == {expected_pdf}
            return rows

        assert contributions(gui_csv, gui_pdf) == contributions(daily_csv, daily_pdf)
        with pymupdf.open(gui_pdf) as gui, pymupdf.open(daily_pdf) as daily:
            assert gui[0].get_drawings() and not gui[0].get_images()
            assert gui[0].rect == daily[0].rect and gui[0].get_pixmap().samples == daily[0].get_pixmap().samples
        assert archive.read_bytes() == original_bytes

        def after_external_move():
            dialog = app.activeModalWidget()
            try:
                assert isinstance(dialog, FrequencyInspector)
                assert dialog.points.count() > 2
                relocated = archive.rename(archive.with_name("externally moved again.sciplot"))
                with pytest.raises(ValueError, match="当前图或项目已更改"):
                    held.require_current_observation(relocated, project_id, source_token)
                shutil.copyfile(relocated, archive)  # Same project, revision and bytes, different file identity.
                dialog.points.setCurrentIndex(2)
                assert "已更改" in dialog.details.toPlainText() and "515.0" not in dialog.details.toPlainText()
                click(dialog.terminal)
                assert "已更改" in dialog.endpoint.toPlainText()
                change_condition = (dialog.condition.currentIndex() + 1) % dialog.condition.count()
                dialog.condition.setCurrentIndex(change_condition)
                assert dialog.points.count() == 0 and "已更改" in dialog.details.toPlainText()
                assert not archive_opens and archive.read_bytes() == relocated.read_bytes() == original_bytes
            except Exception as error:
                errors.append(error)
            finally:
                if dialog is not None:
                    dialog.reject()

        archive_opens.clear()
        with monkeypatch.context() as observed:
            observed.setattr(project_file, "_regular_file", count_archive_open)
            QtCore.QTimer.singleShot(0, after_external_move)
            action.trigger()
        assert not errors, errors
    finally:
        window.close()
        app.processEvents()
    assert not private_root.exists()
