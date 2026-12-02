"""A native welcome search must continue the measured archive, not create another project."""

import sys
from pathlib import Path

import pytest


@pytest.mark.comprehensive
def test_welcome_resumes_exact_current_or_read_only_historical_native_view(tmp_path, monkeypatch):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PyQt6 import QtCore, QtTest, QtWidgets

    from sciplot_core import plot_editor_resume
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_history import ArchiveHistoryObservation
    from sciplot_core.plot_editor_resume import resume_from_data, same_current_view
    from test_archive_historical_page_publication import _dsc
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_editor import _run

    # This is the actual no-document action's local helper. Only its platform
    # path choosers are scripted; selection, native viewer and history are real.
    monkeypatch.setenv("HOME", str(tmp_path / "synthetic home"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "synthetic cache"))
    originals, projects = (tmp_path / "Original tables"), (tmp_path / "Chosen project folder")
    originals.mkdir()
    projects.mkdir()
    old = _dsc(originals / "original.csv", .31)
    new = _dsc(originals / "corrected.csv", .76)
    archive = projects / "created.sciplot"
    created, _ = _run("task", "create", old, "--rule", "ordinary_xy", "--task-dir", tmp_path / "draft",
                      "--x", "temperature", "--y", "heat_flow", "--project-file", archive)
    figure = created["result"]
    plot = figure["plot_id"]
    compose({"action": "archive-apply", "project_file": str(archive), "page_id": "submitted",
             "expected_revision": None, "operations": [
                 {"op": "create_page", "name": "Submitted exact figure", "rows": 1, "columns": 1,
                  "width_mm": 150, "height_mm": 110},
                 {"op": "add_figure", "id": "old", "plot_id": plot, "row": 0, "column": 0}]})
    opened, _ = _run("plot", "open", archive, "--figure", plot, "--direct")
    layer, = (key for key, value in opened["edit_targets"].items() if value["kind"] == "layer")
    rec = ["plot", "replace-series-source", archive, new, "--plot-id", plot, "--revision", 0,
           "--expected-generation", opened["generation"], "--x-column", 0, "--y-column", 1,
           "--layer-id", layer, "--direct"]
    planned, _ = _run(*rec)
    approval = planned["apply_request"]
    replaced, _ = _run(*rec, "--apply", "--plan-id", approval["plan_id"], "--source-sha256", approval["source_sha256"])
    assert replaced["revision"] == 1
    old.unlink()
    archive = archive.rename(projects / "Moved project.sciplot")
    before = archive.read_bytes(), archive.stat().st_ino

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    parent = QtWidgets.QWidget()
    parent.show()
    candidate, accepts_source, choose_folder = new, True, False
    selected: list[tuple[dict, str]] = []
    windows, scanned = [], []
    find = plot_editor_resume.find_saved_work

    def capture(*args, **kwargs):
        scanned.append(tuple(kwargs["search_roots"]))
        return find(*args, **kwargs)

    monkeypatch.setattr(plot_editor_resume, "find_saved_work", capture)

    def current(observed, note):
        editor = PlotEditor(Path(observed["project_file"]), socket_path=None, timeout=60, figure_id=observed["plot_id"])
        assert same_current_view(editor, observed)
        assert not same_current_view(editor, observed | {"generation": "changed"})
        editor.show()
        windows.append(editor)
        selected.append((observed, note))

    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", lambda *_a, **_kw: (str(candidate), accepts_source))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory",
                        lambda *_a, **_kw: str(projects) if choose_folder else "")
    try:
        resume_from_data(parent, current)
        assert not selected and not scanned
        choose_folder = True
        accepts_source = False
        resume_from_data(parent, current)
        assert not selected and not scanned
        accepts_source = True

        second = projects / "Second independent filename.sciplot"
        second.write_bytes(before[0])
        choices = []

        def cancel_ambiguity(_parent, title, _label, rows, **_options):
            assert "匹配的项目" in title and len(rows) == 2
            assert all("已核实" in row for row in rows)
            choices.extend(rows)
            return "", False

        monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", cancel_ambiguity)
        resume_from_data(parent, current)
        assert len(choices) == 2 and not selected and scanned == [(projects,)]
        second.unlink()
        resume_from_data(parent, current)
        [current_view] = selected
        assert current_view[0]["revision"] == 1 and current_view[0]["plot_id"] == plot

        # Historical routing displays the exact original rows and an actual
        # retained native drawing, never opening a current editor/restore path.
        errors, accepted = [], []
        candidate = old

        def observe_history():
            dialog = app.activeModalWidget()
            try:
                assert isinstance(dialog, ArchiveHistoryObservation)
                assert "历史只读" in dialog.windowTitle() and "r0" in dialog.windowTitle()
                assert "原件不在原位置" in dialog.windowTitle()
                assert not dialog.restore.isEnabled()
                assert dialog.native.pixmap() is not None and not dialog.native.pixmap().isNull()
                QtTest.QTest.mouseClick(dialog.read, QtCore.Qt.MouseButton.LeftButton)
                text = dialog.rows.toPlainText()
                assert "严格对应历史 r0" in text
                assert "0.31" in text and "0.76" not in text
                accepted.append(text)
            except Exception as exc:
                errors.append(exc)
            finally:
                if dialog:
                    dialog.reject()

        QtCore.QTimer.singleShot(0, observe_history)
        resume_from_data(parent, current)
        assert not errors and accepted and len(selected) == 1, errors
        assert windows[0].summary["revision"] == 1

        cli, _ = _run("task", "continue", old, "--search-root", projects, "--target", archive)
        assert cli["status"] == "historical" and cli["read_only"]
        assert cli["next_step"]["arguments"]["description"]["expected_revision"]["revision"] == 0

        async def independent():
            async with Client(stdio_client(_parameters(cli=True, profile="daily"), errlog=sys.__stderr__),
                              read_timeout_seconds=75) as client:
                return await _call(client, "sciplot_task_continue",
                                   {"source": str(old), "search_roots": [str(projects)], "target": str(archive)})

        official = anyio.run(independent)
        assert official["status"] == "historical" and official["read_only"]
        assert official["next_step"]["arguments"] == cli["next_step"]["arguments"]
        assert (archive.read_bytes(), archive.stat().st_ino) == before
        assert [path.name for path in projects.iterdir()] == [archive.name]
    finally:
        for window in windows:
            window.close()
            window.deleteLater()
        parent.close()
        app.processEvents()
