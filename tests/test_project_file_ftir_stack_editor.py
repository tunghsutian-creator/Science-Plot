"""Actual native FTIR Workbench, reviewed line edits and exact offline publication."""
from contextlib import suppress
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import sys

import pytest


def _original(path: Path) -> None:
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Wavenumber", "Transmittance"] * 3)
        writer.writerow(["cm^-1", "%"] * 3)
        writer.writerow(["E0", "E0", "E2", "E2", "Unselected", "Unselected"])
        for index in range(31):
            cells = []
            for series in range(3):
                x = 400 + 100 * index + .25 * series
                y = 62 + 2 * series + 15 * abs((index / 31 - .48) * 2) - 6 * (index % (7 + series)) / (7 + series)
                cells.extend(("", "") if series == 0 and index == 15 else (x, y))
            writer.writerow(cells)


@pytest.mark.comprehensive
def test_native_ftir_stack_workbench_review_style_history_and_publish(tmp_path, monkeypatch):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    import pymupdf
    from PIL import Image
    from PyQt6 import QtCore, QtTest, QtWidgets
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_editor import _run, _state

    from sciplot_core.plot_backends.figure_marks import mark_path
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_catalog import CatalogDialog
    from sciplot_core.plot_editor_history import ArchiveHistoryObservation
    from sciplot_core.plot_editor_paper import CataloguePublication
    from sciplot_core.plot_editor_presentation import ArchivePresentationDraft
    from sciplot_core.plot_editor_sources import SourceWorkbench
    from sciplot_core.plot_ir.figure_document import figure_spec
    from sciplot_core.plot_protocol.paths import read_owner
    from sciplot_core.project_lifecycle.project_file_catalog import project_file_catalog
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure, project_file_summary
    from sciplot_core.veusz_worker.document_edit import loaded_native_document

    original, archive = tmp_path / "Measured FTIR.csv", tmp_path / "FTIR original.sciplot"
    _original(original)
    sha = sha256(original.read_bytes()).hexdigest()
    anchor = tmp_path / "anchor.csv"
    anchor.write_text("Time,Mass\ns,%\nBaseline,Baseline\n1,35\n3,38\n5,40\n")
    _run("task", "create", anchor, "--x", "time", "--y", "mass", "--project-file", archive,
         "--task-dir", tmp_path / "baseline")
    catalogue = project_file_catalog(archive)
    old_sibling = project_file_summary(archive, catalogue["items"][0]["plot_id"])["revision_token"]
    wire = tmp_path / "capture.json"
    wire.write_text(json.dumps({"mode": "plan", "expected_project_id": catalogue["project_id"],
        "expected_generation": catalogue["generation"], "idempotency_key": "verified-ftir-original", "paths": [str(original)]}))
    plan, _ = _run("project", "source-capture", archive, "--request", wire)
    wire.write_text(json.dumps(plan["apply_request"]))
    _run("project", "source-capture", archive, "--request", wire)
    original.rename(tmp_path / "Unplugged original.csv")
    archive = archive.rename(tmp_path / "Moved before plotting.sciplot")
    pristine, sequence = archive.read_bytes(), _state(archive)[0]
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    editor = PlotEditor(archive, socket_path=None, timeout=75)
    editor.show()
    errors, observed = [], {}
    buttons = QtWidgets.QDialogButtonBox.StandardButton
    mouse = QtCore.Qt.MouseButton.LeftButton

    def click(widget):
        QtTest.QTest.mouseClick(widget, mouse)

    def schedule(callback):
        def guarded():
            dialog = app.activeModalWidget()
            try:
                callback(dialog)
            except Exception as error:
                errors.append(error)
                active = app.activeModalWidget()
                if active:
                    active.reject()
                if dialog and dialog is not active:
                    dialog.reject()
        QtCore.QTimer.singleShot(0, guarded)

    def confirm(dialog, heading, accepted, *required):
        assert dialog.windowTitle() == heading
        labels = dialog.findChildren(QtWidgets.QLabel)
        report = "\n".join(label.text() for label in labels)
        assert all(part in report for part in required), report
        if heading == "核对当前图的修改":
            pictures = [image for label in labels if (image := label.pixmap()) is not None and not image.isNull()]
            assert len(pictures) == 1 and pictures[0].width() > 200
            assert archive.read_bytes() == observed["before_style"]
        click(dialog.findChild(QtWidgets.QDialogButtonBox).button(buttons.Save if accepted else buttons.Cancel))

    def choose_sources(work):
        assert isinstance(work, SourceWorkbench)
        work.sources.setCurrentIndex(next(i for i in range(1, work.sources.count()) if work.sources.itemData(i)["sha256"] == sha))
        work.sheets.setCurrentIndex(1)
        work.windows_input.setText("0:6,17:20")
        click(work.read)
        assert work.blocks.count() == 3, work.feedback.text()
        work.tabs.setCurrentIndex(1)
        work.blocks.item(0).setSelected(True)
        work.blocks.item(1).setSelected(True)
        assert not work.add.isEnabled()
        work.rule.setCurrentIndex(work.rule.findData("ftir_stacked_offset"))
        assert work.spectrum.isEnabled() and work.spectrum.currentData() is None
        work.spectrum.setCurrentIndex(work.spectrum.findData("transmittance"))
        for row, pair in enumerate(((0, 1), (2, 3))):
            for column, physical in enumerate(pair, 1):
                choice = work.axes.cellWidget(row, column)
                choice.setCurrentIndex(choice.findData(physical))
        assert work.add.isEnabled()
        required = ("错位堆叠", "原始响应及单位不变", "X 从高到低", "%",
                    "有效测点 30 · 缺测 1", "有效测点 31 · 缺测 0", sha)
        for answer in (False, True):
            schedule(lambda _dialog, decision=answer: confirm(_dialog, "核对原始选区并保存新图", decision, *required))
            click(work.add)
            if not answer:
                assert archive.read_bytes() == pristine and "已取消" in work.feedback.text()
        assert work.receipt and work.receipt["status"] == "saved", work.feedback.text()
        observed.update(work.receipt)

    def edit_stack(draft):
        assert isinstance(draft, ArchivePresentationDraft) and not draft.review.isEnabled()
        draft.target.setCurrentIndex(draft.target.findData(observed["layer"]))
        for prop, value in (("style.line.color", "#187b59"), ("style.line.width_pt", "2.1")):
            index = draft.prop.findData(prop)
            assert index >= 0
            draft.prop.setCurrentIndex(index)
            draft.value.setText(value)
            click(draft.add_edit)
        for answer in (False, True):
            schedule(lambda modal, decision=answer: confirm(modal, "核对当前图的修改", decision, "#187b59", "2.1"))
            click(draft.review)
            assert not errors and (not answer or not draft.isVisible()), (errors, draft.message.text())
            if not answer:
                assert archive.read_bytes() == observed["before_style"] and draft.pending.count() == 2

    def history(observation):
        assert isinstance(observation, ArchiveHistoryObservation)
        assert not observation.native.pixmap().isNull()
        observation.curves.setCurrentIndex(observation.curves.findData(observed["layer"]))
        click(observation.read)
        result = observation.rows.toPlainText()
        assert all(value in result for value in ("76.4", "原始 Y范围", "图上 Y范围", "图上断点", sha)), result
        click(observation.findChild(QtWidgets.QDialogButtonBox).button(buttons.Close))

    def choose_history(dialog):
        assert isinstance(dialog, QtWidgets.QInputDialog)
        schedule(history)
        click(dialog.findChild(QtWidgets.QDialogButtonBox).button(buttons.Ok))

    def toolbar(label):
        [button] = [widget for widget in editor.findChildren(QtWidgets.QPushButton) if widget.text() == label]
        return button

    try:
        schedule(choose_sources)
        click(toolbar("项目原始数据…"))
        assert not errors, errors
        figure = observed["plot_id"]
        assert _state(archive)[0] == sequence + 1
        assert project_file_summary(archive, old_sibling["plot_id"])["revision_token"] == old_sibling
        assert editor.figure_id == figure and not editor.viewer.pixmapitem.pixmap().isNull()
        r0 = editor.summary["revision_token"].to_payload()
        with project_file_figure(archive, figure) as (_session, _owner, document):
            [view] = figure_spec(document)["views"]
            first, sibling = view["layers"]
            assert view["display_stack"] == "spectral_stack_v1"
            observed["layer"] = first["id"]
            [first_mark] = first["marks"]
            [other_mark] = sibling["marks"]
            mark, other = (mark_path(view["id"], layer["id"], entry["id"])
                           for layer, entry in ((first, first_mark), (sibling, other_mark)))
            original_other = editor.viewer.document.resolveSettingPath(None, other + "/PlotLine/color").get()
        observed["before_style"] = archive.read_bytes()
        schedule(edit_stack)
        click(editor.presentation)
        assert not errors, errors
        r1 = editor.summary["revision_token"].to_payload()
        assert r1["revision"] == 1 and r1["scientific_hash"] == r0["scientific_hash"]
        native = editor.viewer.document
        assert native.resolveSettingPath(None, mark + "/PlotLine/color").get() == "#187b59"
        assert native.resolveSettingPath(None, mark + "/PlotLine/width").get() == "2.1pt"
        assert native.resolveSettingPath(None, other + "/PlotLine/color").get() == original_other
        pristine = archive.read_bytes()
        [history_action] = [action for menu in editor.menuBar().actions() if menu.text() == "历史"
                            for action in menu.menu().actions()]
        schedule(choose_history)
        history_action.trigger()
        assert not errors and archive.read_bytes() == pristine, errors
    finally:
        editor.close()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

    archive = archive.rename(tmp_path / "Moved after styling.sciplot")
    output = tmp_path / "Exact selected FTIR delivery"
    monkeypatch.setattr("platformdirs.user_state_path", lambda _name: tmp_path / "authorized paper checkpoints")
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(output), ""))
    editor = PlotEditor(archive, socket_path=None, timeout=75)
    editor.show()

    def approve_paper(modal):
        assert isinstance(modal, CataloguePublication) and modal.options.rowCount() == 1
        for format in ("pdf", "tiff_300", "source_data", "editable_vsz", "plotted_csv"):
            checkbox = modal.checks[0][format]
            assert checkbox.isEnabled() and not checkbox.isChecked()
            checkbox.setFocus()
            QtTest.QTest.keyClick(checkbox, QtCore.Qt.Key.Key_Space)
        click(modal.choose)
        assert modal.publish.isEnabled() and not output.exists()
        click(modal.publish)
        assert "已出版 1 张图" in modal.status.text(), modal.status.text()
        observed["receipt"] = modal.manifest.toPlainText().split("共同回执：", 1)[1]
        click(modal.cancel)

    def select_for_paper(dialog):
        assert isinstance(dialog, CatalogDialog)
        chosen = next(dialog.figures.item(i) for i in range(dialog.figures.count())
                      if dialog.figures.item(i).data(QtCore.Qt.ItemDataRole.UserRole)["plot_id"] == figure)
        chosen.setSelected(True)
        schedule(approve_paper)
        click(dialog.publish)
        dialog.reject()

    try:
        schedule(select_for_paper)
        click(toolbar("管理项目图目录…"))
        assert not errors and archive.read_bytes() == pristine, errors
    finally:
        editor.close()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

    token = tmp_path / "r1.json"
    token.write_text(json.dumps(r1))
    project = catalogue["project_id"]
    trace_args = ("plot", "open", archive, "--figure", figure, "--scope", "curve_trace", "--target-id", observed["layer"],
                  "--project-id", project, "--revision-token", token, "--point-start", 0, "--point-end", 31)
    trace, _ = _run(*trace_args)
    point = trace["points"][0]
    assert point["original"]["x"]["value"] == point["mapped"]["x"] == point["displayed"]["x"] == 400
    assert point["original"]["y"]["value"] == point["mapped"]["y"] == pytest.approx(76.4)
    assert point["displayed"]["y"] != pytest.approx(76.4)
    assert trace["points"][15]["displayed"] == {"x": None, "y": None}
    cli, _ = _run("task", "paper", "inspect", observed["receipt"])

    async def daily(params):
        async with Client(stdio_client(params, errlog=sys.__stderr__), read_timeout_seconds=90) as client:
            assert await _call(client, "sciplot_paper_inspect", {"paper": observed["receipt"]}) == cli
            report = await _call(client, "sciplot_project_open", {
                "target": str(archive), "figure_id": figure, "description": {
                    "scope": "curve_trace", "target": observed["layer"], "point_start": 0, "point_end": 31,
                    "expected_project_id": project, "expected_revision": r1,
                },
            })
            assert report == trace
            historical = await _call(client, "sciplot_plot_export", {"plot": str(archive), "handoff": {
                "plot_id": figure, "revision": 0, "expected_project_id": project, "expected_revision": r0,
                "saved_revision": True, "formats": ["pdf", "source_data"], "output_dir": str(tmp_path / "Historical"),
            }})
            assert historical["ready_to_use"] and historical["revision"] == 0
            return historical

    with socket_directory(prefix="sp-e20-", endpoints=("e.sock",)) as runtime:
        socket = Path(runtime) / "e.sock"
        monkeypatch.setenv("SCIPLOT_ENGINE_SOCKET", str(socket))
        try:
            historical = anyio.run(daily, _parameters(cli=True, profile="daily"))
        finally:
            with suppress(OSError, TypeError, KeyError):
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)

    def evidence(records):
        ascii_file = next(Path(item["path"]) for item in records if item["format"] == "source_data")
        pdf = next(Path(item["path"]) for item in records if item["format"] == "pdf")
        assert "Unselected" not in ascii_file.read_text() and str(original) not in ascii_file.read_text()
        with ascii_file.open() as stream:
            rows = list(csv.DictReader(stream))
        assert len(rows) == 2 * 2 * 31
        assert {row["source_sha256"] for row in rows} == {sha}
        assert {row["pdf_sha256"] for row in rows} == {sha256(pdf.read_bytes()).hexdigest()}
        return rows, pdf

    assert cli["ready_to_use"] and archive.read_bytes() == pristine
    [entry] = cli["result"]["items"]
    assert entry["revision_token"] == r1
    current_rows, selected_pdf = evidence(entry["exports"])
    [tiff] = output.glob("*.tiff")
    with Image.open(tiff) as image, pymupdf.open(selected_pdf) as current_pdf:
        assert image.info["dpi"] == (300, 300)
        assert image.size == pytest.approx(tuple(value * 300 / 72 for value in current_pdf[0].rect)[2:], abs=2)
    isolated = tmp_path / "Only native VSZ"
    isolated.mkdir()
    [vsz] = output.glob("*.vsz")
    moved = isolated / vsz.name
    moved.write_bytes(vsz.read_bytes())
    with loaded_native_document(moved) as document:
        assert document.resolveSettingPath(None, mark + "/PlotLine/color").get() == "#187b59"
        assert document.resolveSettingPath(None, mark + "/PlotLine/width").get() == "2.1pt"
    historical_rows, historical_pdf = evidence(historical["exports"])
    assert [tuple(row[key] for key in ("raw_value", "mapped_value", "plotted_value")) for row in current_rows] == [
        tuple(row[key] for key in ("raw_value", "mapped_value", "plotted_value")) for row in historical_rows]
    def vector_style(path, rgb):
        with pymupdf.open(path) as doc:
            [page] = doc
            assert not page.get_images() and page.get_drawings()
            color = tuple(channel / 255 for channel in rgb)
            # Qt can encode a line as a filled vector outline, not a PDF stroke.
            segments = {len(row["items"]): row["rect"].height for row in page.get_drawings()
                        if (row["color"] or row["fill"]) == pytest.approx(color, abs=.005) and len(row["items"]) > 10}
            labels = {span["text"]: span["color"] for block in page.get_text("dict")["blocks"]
                      for line in block.get("lines", ()) for span in line["spans"] if span["text"] in {"E0", "E2"}}
            assert labels["E0"] == int.from_bytes(bytes(rgb), "big")
            return segments, labels["E2"]

    after_vectors, after_sibling = vector_style(selected_pdf, (24, 123, 89))
    before_vectors, before_sibling = vector_style(historical_pdf, (34, 34, 34))
    assert len(after_vectors) == 2 and after_vectors.keys() == before_vectors.keys()
    assert all(after_vectors[key] > old + .5 for key, old in before_vectors.items())
    assert after_sibling == before_sibling
