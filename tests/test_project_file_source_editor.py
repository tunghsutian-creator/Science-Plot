"""Actual native archived originals → exact chosen named figure → selective physical delivery."""

import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from time import monotonic

import pytest

from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, ProjectFileSession
from sciplot_core.project_lifecycle.project_file_catalog import project_file_catalog
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure, project_file_read_session


def _original_workbook(path):
    from openpyxl import Workbook

    book = Workbook()
    measured = book.active
    measured.title = "FTIR original"
    order = ("E0", "E3", "E2")
    measured.append(["Wavenumber", "Absorbance"] * 3)
    measured.append(["cm^-1", "a.u."] * 3)
    measured.append([v for sample in order for v in (sample, sample)])
    points = {}
    for index, coordinate in enumerate((3800, 2800, 3100, 1500, 1100)):
        cells = [v for k in range(3) for v in (coordinate, (k + 1) * .1 + index * .025)]
        measured.append(cells)
        for column, value in enumerate(cells):
            points[(index + 3, column)] = value
    dsc = book.create_sheet("DSC original")
    dsc.append(["Temperature", "Heat Flow", "Temperature", "Heat Flow"])
    dsc.append(["C", "W/g", "C", "W/g"])
    dsc.append(["E2", "E2", "E3", "E3"])
    for row in ((66, -.15, 66, -.08), (55, .28, 55, None), (55, None, 55, .19), (42, -.1, 42, .07)):
        dsc.append(row)
    hidden = book.create_sheet("Workbook internal")
    hidden.sheet_state = "veryHidden"
    hidden.append(["UNSELECTED_PRIVATE_PAGE_DATA_47", 93162889.0])
    book.save(path)
    return points


def _run(*arguments):
    executable = Path(__file__).resolve().parents[1] / "skill/scripts/sciplot"
    started = monotonic()
    result = subprocess.run([str(executable), *map(str, arguments), "--json"], capture_output=True, text=True, timeout=100)
    assert result.returncode == 0, (result.stdout, result.stderr)
    return json.loads(result.stdout), monotonic() - started


def _state(archive):
    with project_file_read_session(archive) as session:
        snapshot = session.store.snapshot()
        return snapshot["sequence"], session.opened_generation, snapshot["sources"]


def _assert_pdf(path, caption):
    import pymupdf

    with pymupdf.open(path) as pdf:
        [page] = pdf
        assert caption in page.get_text() and not page.get_images()
        assert tuple(page.rect)[2:] == pytest.approx((170, 156), abs=1)
        assert len(page.get_drawings()) > 10


@pytest.mark.comprehensive
def test_native_original_workbench_capture_offline_named_save_and_publication(tmp_path, monkeypatch):
    import anyio
    from mcp import Client
    from PIL import Image
    from PyQt6 import QtCore, QtTest, QtWidgets
    from test_mcp_stdio import _call as peer_call, _parameters

    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_sources import SourceWorkbench

    archive = tmp_path / "Paper originals.sciplot"
    seed = tmp_path / "anchor.csv"
    seed.write_text("Time,Mass\ns,%\nAnchor,Anchor\n1,35\n3,38\n5,40\n")
    initial, prepare_seconds = _run("task", "create", seed, "--x", "time", "--y", "mass", "--project-file", archive,
                                    "--task-dir", tmp_path / "seed-task")
    initial = initial["result"]
    workbook = tmp_path / "Sealed laboratory originals.xlsx"
    points = _original_workbook(workbook)
    workbook_bytes = workbook.read_bytes()
    book_sha = sha256(workbook_bytes).hexdigest()
    other_original = tmp_path / "Unused original.csv"
    other_original.write_text("Time,Mass\ns,%\nOther,Other\n2,96\n4,84\n6,70\n")
    other_sha = sha256(other_original.read_bytes()).hexdigest()
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w = PlotEditor(archive, socket_path=None, timeout=75)
    w.show()
    files = [str(workbook), str(other_original)]
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileNames", lambda *_a, **_k: (files, ""))
    errors, seen, saved_writes = [], {}, []
    mouse = QtCore.Qt.MouseButton.LeftButton
    keys = QtCore.Qt.KeyboardModifier
    buttons = QtWidgets.QDialogButtonBox.StandardButton

    def click(widget, *, at=None, modifier=keys.NoModifier):
        QtTest.QTest.mouseClick(widget, mouse, modifier, at or QtCore.QPoint())

    def schedule(action):
        def handle():
            dialog = app.activeModalWidget()
            try:
                action(dialog)
            except Exception as err:
                errors.append(err)
                active = app.activeModalWidget()
                if active:
                    active.reject()
                if dialog and dialog is not active:
                    dialog.reject()
        QtCore.QTimer.singleShot(0, handle)

    def do_confirm(dialog, accepted, *must_show):
        text = "\n".join(label.text() for label in dialog.findChildren(QtWidgets.QLabel))
        assert all(fragment in text for fragment in must_show), text
        click(dialog.findChild(QtWidgets.QDialogButtonBox).button(buttons.Save if accepted else buttons.Cancel))

    def workbench():
        [button] = [item for item in w.findChildren(QtWidgets.QPushButton) if item.text() == "项目原始数据…"]
        return button

    read_writes = ProjectFileSession.save

    def lose_once(session, **kwargs):
        result = read_writes(session, **kwargs)
        saved_writes.append(result.generation)
        raise ProjectFileSaveUnconfirmed(result)

    try:
        original = archive.read_bytes()
        w.label.setText("A temporary unsaved axis title")
        w.label.setModified(True)
        click(workbench())
        assert w.label.isModified() and w.label.text() == "A temporary unsaved axis title"
        assert "草稿" in w.status.text() and archive.read_bytes() == original
        w.label.setModified(False)

        def capture_flow(work):
            assert isinstance(work, SourceWorkbench)
            clues = ("完整页签", "Workbook internal（隐藏）", book_sha, other_sha, "只导出该图用到的原始行")
            schedule(lambda dialog: do_confirm(dialog, False, *clues))
            click(work.capture)
            assert "已取消" in work.feedback.text() and archive.read_bytes() == original
            schedule(lambda dialog: do_confirm(dialog, True, *clues))
            with monkeypatch.context() as fault:
                fault.setattr(ProjectFileSession, "save", lose_once)
                click(work.capture)

        started = monotonic()
        schedule(capture_flow)
        click(workbench())
        assert not errors, errors
        assert w.archive_request is not None and w.retry.isVisible() and len(saved_writes) == 1
        captured_bytes = archive.read_bytes()
        seed.unlink()
        workbook.unlink()
        other_original.unlink()
        click(w.retry)
        assert w.archive_request is None and "已完整封存" in w.status.text() and archive.read_bytes() == captured_bytes
        assert w.figure_id == initial["plot_id"] and len(saved_writes) == 1
        capture_seconds = monotonic() - started
        start_state = _state(archive)
        with project_file_read_session(archive) as session:
            book_id, = [identity for identity, versions in start_state[2].items() if book_sha in versions]
            assert session.store.resolve_source(book_id, book_sha).read_bytes() == workbook_bytes
        w.close()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

        # Reopen the archive at another location; an unrelated same-name input
        # cannot replace the captured workbook or influence new science.
        archive = archive.rename(tmp_path / "Relocated archive.sciplot")
        workbook.write_text("UNRELATED_REPLACEMENT_SENTINEL")
        w = PlotEditor(archive, socket_path=None, timeout=75)
        w.show()

        def make_selection(work):
            for number in range(work.sources.count()):
                source = work.sources.itemData(number)
                if source and source["sha256"] == book_sha:
                    work.sources.setCurrentIndex(number)
                    break
            assert book_sha in work.identity.text()
            chosen = [n for n in range(work.sheets.count()) if (sheet := work.sheets.itemData(n))
                      and sheet["sheet"] == "FTIR original"]
            assert len(chosen) == 1
            work.sheets.setCurrentIndex(chosen[0])
            work.windows_input.setText("0:2,3:5,5:8")
            work.columns_input.setText("2:6")
            click(work.read)
            assert "3 个原始窗口" in work.feedback.text() and work.windows_box.count() == 3
            work.windows_box.setCurrentIndex(1)
            assert work.cells.verticalHeaderItem(0).text() == "3"
            assert work.cells.horizontalHeaderItem(0).text() == "2" and work.cells.columnCount() == 4
            assert float(work.cells.item(0, 0).text()) == points[(3, 2)]
            assert float(work.cells.item(1, 3).text()) == pytest.approx(points[(4, 5)])
            assert "Wavenumber" not in work.cells.item(0, 0).text()
            work.tabs.setCurrentIndex(1)
            selected = [i for i in range(work.blocks.count()) if work.blocks.item(i).text().startswith(("E2", "E3"))]
            assert len(selected) == 2
            for number, index in enumerate(selected):
                item = work.blocks.item(index)
                click(work.blocks.viewport(), modifier=keys.ControlModifier if number else keys.NoModifier,
                      at=work.blocks.visualItemRect(item).center())
            work.rule.setCurrentIndex(work.rule.findData("ftir_spectrum"))
            work.spectrum.setCurrentIndex(work.spectrum.findData("absorbance"))
            assert not work.add.isEnabled() and work.axes.rowCount() == 2
            for row, (x, y) in enumerate(((2, 3), (4, 5))):
                for column, value in ((1, x), (2, y)):
                    choices = work.axes.cellWidget(row, column)
                    choices.setCurrentIndex(choices.findData(value))
            assert work.add.isEnabled()

        def draw_flow(work):
            assert isinstance(work, SourceWorkbench)
            make_selection(work)
            complete = archive.read_bytes()
            facts = ("波数", "E2", "E3", "X 从高到低", "[3, 8)", "列 2", "列 5")
            schedule(lambda dialog: do_confirm(dialog, False, *facts))
            click(work.add)
            assert "已取消" in work.feedback.text() and archive.read_bytes() == complete

            def competing(dialog):
                catalogue = project_file_catalog(archive)
                [row] = catalogue["items"]
                renamed = {"expected_project_id": catalogue["project_id"], "expected_generation": catalogue["generation"],
                           "idempotency_key": "competing-rename", "items": [{"plot_id": row["plot_id"], "name": "Retitled anchor"}]}
                assert project_file_catalog(archive, renamed)["status"] == "saved"
                seen["competing"] = archive.read_bytes()
                do_confirm(dialog, True, *facts)

            schedule(competing)
            click(work.add)
            assert "未保存图" in work.feedback.text() and archive.read_bytes() == seen["competing"]
            assert work.axes.rowCount() == 2 and work.add.isEnabled()  # Stale refusal does not erase the selection.
            click(work.reload)
            make_selection(work)
            schedule(lambda dialog: do_confirm(dialog, True, *facts))
            with monkeypatch.context() as fault:
                fault.setattr(ProjectFileSession, "save", lose_once)
                click(work.add)

        started = monotonic()
        schedule(draw_flow)
        click(workbench())
        assert not errors, errors
        assert w.archive_request is not None and len(saved_writes) == 2
        parked = archive.read_bytes()
        click(workbench())
        assert w.archive_request is not None and archive.read_bytes() == parked
        click(w.retry)
        assert w.archive_request is None and archive.read_bytes() == parked
        assert w.viewer is not None and w.figure_id != initial["plot_id"] and w.figure_id is not None, w.status.text()
        assert _state(archive)[0] == start_state[0] + 2  # Competing rename plus one new figure.
        append_seconds = monotonic() - started
        with project_file_figure(archive, w.figure_id) as (session, _owner, figure):
            assert set(mapping["sample"] for mapping in figure["scientific"]["mappings"].values()) == {"E2", "E3"}
            rule, = [item for item in figure_spec(figure)["scales"] if item["dimension"] == "x"]
            assert rule["direction"] == "descending"
            assert figure["scientific"]["provenance"]["managed"]["rule_id"] == "ftir_spectrum"
            assert session.store.resolve_source(book_id, book_sha).read_bytes() == workbook_bytes
        assert project_file_catalog(archive)["items"][0]["name"] == "Retitled anchor"
        manual, cli_seconds = _run("plot", "open", archive, "--figure", w.figure_id, "--scope", "summary", "--direct")
        assert manual["revision_token"] == w.summary["revision_token"].to_payload()

        async def peer():
            async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=80) as client:
                generation = _state(archive)[1]
                source = await peer_call(client, "sciplot_project_file_sources", {"target": str(archive), "query": {
                    "expected_project_id": manual["project_id"], "expected_generation": generation,
                    "source_id": book_id, "sha256": book_sha, "sheet": "FTIR original", "windows": [
                        {"row_start": 3, "row_end": 5}, {"row_start": 6, "row_end": 8}]}})
                assert source["windows"][0]["rows"][0]["row_index"] == 3
                assert float(source["windows"][0]["rows"][0]["cells"][2]) == points[(3, 2)]
                used = await peer_call(client, "sciplot_project_file_sources", {"target": str(archive), "query": {
                    "source_id": book_id, "sha256": book_sha, "usage": True}})
                [use] = used["uses"]
                assert use["revision_token"] == manual["revision_token"] and use["rule_id"] == "ftir_spectrum"

                dsc = await peer_call(client, "sciplot_project_file_sources", {"target": str(archive), "query": {
                    "expected_project_id": manual["project_id"], "expected_generation": generation,
                    "source_id": book_id, "sha256": book_sha, "sheet": "DSC original",
                    "windows": [{"row_start": 3, "row_end": 7}]}})
                blocks = [{"table_id": block["candidate_id"], "block_id": block["block_id"],
                           "x_column_index": block["columns"][0]["index"], "y_column_index": block["columns"][1]["index"]}
                          for block in dsc["blocks"]]
                assert len(blocks) == 2
                options = {"target": str(archive), "expected_generation": generation}
                command = {"mode": "plan", "expected_project_id": manual["project_id"], "idempotency_key": "peer-dsc-owned",
                           "rule_id": "dsc_curve", "archived_source": {"source_id": book_id, "sha256": book_sha},
                           "blocks": blocks, "x": {"quantity": "temperature"}, "y": {"quantity": "heat_flow"}}
                plan = await peer_call(client, "sciplot_project_file_append", {**options, "request": command})
                assert plan["status"] == "needs_review" and [row["sample"] for row in plan["blocks"]] == ["E2", "E3"]
                return await peer_call(client, "sciplot_project_file_append", {**options, "request": plan["apply_request"]})

        started = monotonic()
        dsc = anyio.run(peer)
        assert dsc["status"] == "saved" and dsc["plot_id"] != w.figure_id
        with project_file_figure(archive, dsc["plot_id"]) as (_session, _owner, document):
            assert document["scientific"]["provenance"]["managed"]["rule_id"] == "dsc_curve"
        peer_seconds = monotonic() - started
        click(w.refresh)
        assert w.summary["revision_token"].to_payload() == manual["revision_token"]
        bytes_after = archive.read_bytes()
        [file_menu] = [item.menu() for item in w.menuBar().actions() if item.text() == "文件"]
        [source_delivery] = [item for item in file_menu.actions() if "本图原始行" in item.text()]
        [native_delivery] = [item for item in file_menu.actions() if "PDF + 300 dpi TIFF" in item.text()]
        delivery = tmp_path / "Release only selected rows"
        native = tmp_path / "Native 300 dpi"
        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(delivery), ""))
        source_delivery.trigger()
        assert delivery.is_dir(), w.status.text()
        assert {path.name for path in delivery.iterdir()} == {"document.pdf", "Source Data.csv"}
        _assert_pdf(delivery / "document.pdf", "Wavenumber")
        artifact = delivery / "Source Data.csv"
        with artifact.open() as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows) == 20 and {row["sample"] for row in rows} == {"E2", "E3"}
        assert {row["column_0"] for row in rows} == {"2", "3", "4", "5"}
        assert all(not any(key in row for key in ("page_id", "panel_id")) for row in rows)
        for row in rows:
            assert row["source_sha256"] == book_sha and row["sheet"] == "FTIR original"
            assert float(row["raw_value"]) == pytest.approx(points[(int(row["row_0"]), int(row["column_0"]))])
            assert row["pdf_sha256"] == sha256((delivery / "document.pdf").read_bytes()).hexdigest()
        text = artifact.read_text()
        assert not any(marker in text for marker in ("Workbook internal", "UNSELECTED_PRIVATE_PAGE_DATA_47",
                                                     "UNRELATED_REPLACEMENT_SENTINEL", str(tmp_path), "DSC original"))
        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(native), ""))
        native_delivery.trigger()
        _assert_pdf(native / "document.pdf", "Wavenumber")
        [tiff] = native.glob("*.tiff")
        with Image.open(tiff) as image:
            assert image.info["dpi"] == (300, 300)
            assert image.size == pytest.approx((170 * 300 / 72, 156 * 300 / 72), abs=2)
        assert archive.read_bytes() == bytes_after and workbook.read_text() == "UNRELATED_REPLACEMENT_SENTINEL"
        print(f"native capture incl cancellation/recovery {capture_seconds:.3f}s; native chosen append incl conflict "
              f"{append_seconds:.3f}s; seed cold CLI {prepare_seconds:.3f}s; offline cold CLI {cli_seconds:.3f}s; "
              f"independent archived-window/usage MCP {peer_seconds:.3f}s")
    finally:
        w.close()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)


@pytest.mark.comprehensive
def test_existing_editor_reviews_exact_old_source_and_daily_approves_same_ticket(tmp_path, monkeypatch):
    from contextlib import closing, suppress
    import os
    import signal

    import anyio
    from mcp import Client
    from PyQt6 import QtCore, QtTest, QtWidgets

    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_dialogs import NativePairReview
    from sciplot_core.plot_editor_history import ArchiveHistoryObservation
    from sciplot_core.plot_editor_sources import SourceWorkbench
    from sciplot_core.plot_engine.service import public_plot_service
    from sciplot_core.plot_protocol.paths import read_owner
    from sciplot_core.project_lifecycle.project_file import create_project_file
    from sciplot_core.project_lifecycle.project_file_sources import inspect_project_file_sources
    from sciplot_core.project_store.repository import FileProjectStore
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _call as call, _parameters
    from test_project_file_source_correction import _request, _workbook

    original, replacement = tmp_path / "original.xlsx", tmp_path / "corrected.xlsx"
    _workbook(original)
    _workbook(replacement, modulus=13)
    old_sha, new_sha = (sha256(path.read_bytes()).hexdigest() for path in (original, replacement))
    root = tmp_path / "private-seed"
    root.mkdir()
    store = FileProjectStore(root)
    store.snapshot(import_legacy=True)
    archive = tmp_path / "same measurements.sciplot"
    ids = []
    with closing(public_plot_service()) as service:
        for name in ("A", "B"):
            folder = tmp_path / name
            folder.mkdir()
            ids.append(service.create(_request(folder, original, name), project=root)["plot_id"])
        create_project_file(archive, store, expected_generation=store.snapshot()["generation"])
        catalog = inspect_project_file_sources(archive, {})
        [old] = [row for row in catalog["sources"] if row["sha256"] == old_sha]
        plan = service.add_series_project_file(archive, {
            "mode": "plan", "expected_project_id": catalog["project_id"], "expected_generation": catalog["generation"],
            "idempotency_key": "existing-phase", "source": str(replacement),
            "shared_source": {key: old[key] for key in ("source_id", "sha256")},
        }, replace=True)
        assert service.add_series_project_file(archive, plan["apply_request"], replace=True)["status"] == "saved"
    original.unlink()
    replacement.unlink()

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(archive, socket_path=None, timeout=75, figure_id=ids[0])
    window.show()
    errors, tickets = [], []
    original_version = archive.read_bytes()
    buttons = QtWidgets.QDialogButtonBox.StandardButton

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def schedule(action):
        def handle():
            dialog = app.activeModalWidget()
            try:
                action(dialog)
            except Exception as error:
                errors.append(error)
                if (active := app.activeModalWidget()) is not None:
                    active.reject()
                if dialog is not None and dialog is not active:
                    dialog.reject()
        QtCore.QTimer.singleShot(0, handle)

    def historical(dialog):
        assert isinstance(dialog, ArchiveHistoryObservation)
        assert dialog.native.pixmap() is not None and not dialog.native.pixmap().isNull(), dialog.native.text()
        assert not dialog.restore.isEnabled()  # Different science isn't a style rollback.
        click(dialog.read)
        contents = dialog.rows.toPlainText()
        assert old_sha in contents and "Y 行 2：11" in contents and "Y 行 4：缺测" in contents, contents
        click(dialog.findChild(QtWidgets.QDialogButtonBox).button(buttons.Close))

    def choose_history(dialog):
        assert isinstance(dialog, QtWidgets.QInputDialog)
        schedule(historical)
        click(dialog.findChild(QtWidgets.QDialogButtonBox).button(buttons.Ok))

    def on_review(dialog, *, delegate):
        assert isinstance(dialog, NativePairReview)
        assert dialog.choices.count() == 2 and not dialog.save.isEnabled()
        assert "13" in dialog.detail.toPlainText() and "11" in dialog.detail.toPlainText()
        assert not dialog.before.pixmap().isNull() and not dialog.after.pixmap().isNull()
        assert dialog.before.pixmap().toImage() != dialog.after.pixmap().toImage()
        dialog.choices.setCurrentIndex(1)
        assert dialog.save.isEnabled() and archive.read_bytes() == original_version
        if delegate:
            [button] = [button for button in dialog.buttons.buttons() if "AI" in button.text()]
        else:
            button = dialog.buttons.button(buttons.Cancel)
        click(button)

    def choose_current(workbench, digest):
        assert isinstance(workbench, SourceWorkbench)
        workbench.tabs.setCurrentIndex(2)
        for n in range(workbench.sources.count()):
            source = workbench.sources.itemData(n)
            if source and source["sha256"] == digest:
                workbench.sources.setCurrentIndex(n)
                return
        pytest.fail("The exact current source is not listed.")

    def choose_sources(workbench):
        choose_current(workbench, new_sha)
        for n in range(workbench.correction_source.count()):
            source = workbench.correction_source.itemData(n)
            if source and source["sha256"] == old_sha:
                workbench.correction_source.setCurrentIndex(n)
                break
        schedule(lambda dialog: on_review(dialog, delegate=False))
        click(workbench.review_sealed)
        assert "未提交" in workbench.feedback.text() and archive.read_bytes() == original_version
        schedule(lambda dialog: on_review(dialog, delegate=True))
        click(workbench.review_sealed)
        assert "尚未保存" in workbench.feedback.text() and archive.read_bytes() == original_version
        handoff = json.loads(workbench.feedback.text().splitlines()[-1])
        assert handoff["target"] == str(archive)
        tickets.append(handoff["request"])
        workbench.reject()

    async def approved_by_daily():
        # Exercise the official Daily CLI entry in the same packaged Python
        # launch as Qt. A shell wrapper on macOS strips DYLD_* from pytest.
        parameters = _parameters()
        parameters.args[:] = ["-m", "sciplot_core.cli", "mcp", "--profile", "daily"]
        async with Client(parameters, read_timeout_seconds=80) as client:
            request = tickets[0]
            args = {"target": str(archive), "request": request}
            name = "sciplot_project_file_replace_series_source"
            review = await call(client, name, args)
            assert review["review_id"] == request["review_id"] and {row["plot_id"] for row in review["images"]} == set(ids)
            assert archive.read_bytes() == original_version
            return await call(client, name, {**args, "request": {**request, "mode": "approve"}})

    try:
        [action] = [item for menu in window.menuBar().actions() if menu.text() == "历史"
                    for item in menu.menu().actions() if "恢复样式" in item.text()]
        [source_button] = [button for button in window.findChildren(QtWidgets.QPushButton)
                           if button.text() == "项目原始数据…"]
        window.label.setModified(True)
        action.trigger()
        assert "草稿" in window.status.text() and archive.read_bytes() == original_version
        window.label.setModified(False)
        schedule(choose_history)
        action.trigger()
        assert not errors, errors
        schedule(choose_sources)
        click(source_button)
        assert not errors, errors
        with socket_directory(prefix="sp-e12-", endpoints=("e.sock",)) as socket_dir:
            socket = Path(socket_dir) / "e.sock"
            monkeypatch.setenv("SCIPLOT_ENGINE_SOCKET", str(socket))
            try:
                result = anyio.run(approved_by_daily)
            finally:
                with suppress(OSError, TypeError, KeyError):
                    os.kill(read_owner(socket)["pid"], signal.SIGTERM)
        assert result["status"] == "saved" and {token["plot_id"] for token in result["modified"]} == set(ids)
        corrected_bytes = archive.read_bytes()
        assert corrected_bytes != original_version
        window.refresh_on_reopen()
        assert window.summary["revision_token"].to_payload() in result["modified"]
        replay = tmp_path / "lookup.json"
        replay.write_text(json.dumps({**tickets[0], "mode": "lookup"}))
        receipt, _ = _run("plot", "replace-series-source", archive, "--request", replay, "--direct")
        assert receipt["status"] == "already_saved" and receipt["modified"] == result["modified"]
        assert all(token["revision"] == 2 for token in result["modified"]) and archive.read_bytes() == corrected_bytes

        # Follow with the existing desktop's own approval of a newly chosen file.
        new_host = tmp_path / "third exact original.xlsx"
        _workbook(new_host, modulus=15)
        monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *_a, **_k: (str(new_host), ""))

        def local_review(dialog):
            assert isinstance(dialog, NativePairReview)
            assert "11" in dialog.detail.toPlainText() and "15" in dialog.detail.toPlainText()
            assert not dialog.save.isEnabled()
            dialog.choices.setCurrentIndex(1)
            assert dialog.save.isEnabled() and archive.read_bytes() == corrected_bytes
            click(dialog.save)

        def choose_host(workbench):
            choose_current(workbench, old_sha)
            schedule(local_review)
            click(workbench.review_host)
            assert workbench.receipt["status"] == "saved", workbench.feedback.text()

        sequence = _state(archive)[0]
        schedule(choose_host)
        click(source_button)
        assert not errors, errors
        assert "已确认一次保存 2 张图" in window.status.text()
        assert window.summary["revision"] == 3
        assert _state(archive)[0] == sequence + 1
    finally:
        window.close()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)


def test_shared_workbook_review_distinguishes_identical_cell_coordinates_on_different_sheets():
    from sciplot_core.plot_editor_source_review import _correction_detail

    ticket = {"source": {"sha256": "original"}, "replacement_sha256": "corrected",
              "page_bindings": [{"page_name": "Main", "panel_id": "a",
                                 "binding": {"plot_id": "p1", "revision": 4}}]}
    row = {"figure_id": "measurement", "plot_id": "p1", "revision_token": {"revision": 4},
           "changed_columns": [{"sheet": sheet, "column_index": 2, "changed_cells": 1,
                                "examples": [{"row_index": 5, "before": 0, "after": value}]}
                               for sheet, value in (("Runs", 12), ("Aux", -3))]}
    detail = _correction_detail(ticket, row)
    assert "工作表 Runs · 物理列 2：改变 1 个值。\n  行 5：0 → 12" in detail
    assert "工作表 Aux · 物理列 2：改变 1 个值。\n  行 5：0 → -3" in detail
    assert "Main / a 保留 r4" in detail


def test_native_correction_detail_displays_physical_alternative_and_server_owned_page_dispositions():
    from sciplot_core.plot_editor_source_review import _correction_detail

    def column(index, value):
        return {"column_index": index, "header": "Mass", "observed_unit": "%", "sample": "A",
                "measured_rows": [{"row": 5, "value": value}], "finite_rows": 6,
                "non_numeric_rows": [6], "non_numeric_count": 1}

    def token(plot_id, revision):
        return {"plot_id": plot_id, "revision": revision}

    ticket = {"selection_witnesses": [
        {"plot_id": "balance", "source": {"path": "/source/physical.xlsx", "sha256": "exact-source"},
         "region": {"sheet": "Runs", "header_rows": [0, 1, 2], "data_start_row": 3, "data_end_row": 10},
         "roles": {"y": {**column(1, "87"), "unit_relation": {"factor": 0.01, "offset": 0}}},
         "alternatives": {"y": [column(2, "890")]},
         "condition": {"status": "match", "authority": {"gauge_mm": "observed"},
                       "baseline": {"gauge_mm": 17}, "observed": {"gauge_mm": 17}, "declared": {}}}],
        "page_impact": [
            {"page_name": "Main", "panel_id": "a", "binding": token("balance", 0),
             "current_binding": token("balance", 1), "prospective_binding": token("balance", 0),
             "status": "historical", "action": "retain_historical_pin"},
            {"page_name": "SI", "panel_id": "b", "binding": token("control", 0),
             "current_binding": token("control", 0), "prospective_binding": token("control", 0),
             "status": "unaffected", "action": "unchanged"},
        ]}
    detail = _correction_detail(ticket, {"plot_id": "balance", "revision_token": token("balance", 1),
                                         "scientific_changed": True, "presentation_changed": False})
    assert "原始行 [3, 10)" in detail and "物理列 1 · Mass" in detail and "物理列 2 · Mass" in detail
    assert "行 5 = 87" in detail and "行 5 = 890" in detail and "同名候选（未选择）" in detail
    assert "gauge_mm=17" in detail and "factor=0.01" in detail and "offset=0" in detail
    assert "测量/科学：改变" in detail and "样式/呈现：未改变" in detail
    assert "Main / a · 历史绑定：原绑定 r0，当前图 r1，图更正后 r0；保留原绑定" in detail
    assert "SI / b · 未受影响" in detail
