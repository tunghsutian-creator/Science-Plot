"""One actual scientific review/receipt, and a moved native editor plus Daily publication."""

from contextlib import suppress
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import sys

import pytest


def _curated(tmp_path: Path) -> Path:
    from openpyxl import Workbook

    root = tmp_path / "curated source"
    root.mkdir()
    for number in (1, 2):
        sample = f"Foam {number:02d}"
        book = Workbook()
        representative = book.active
        representative.title = "Representative_Curve"
        representative.append(["Strain", "Flexural stress"])
        representative.append(["%", "MPa"])
        representative.append([sample, sample])
        for point in range(12):
            representative.append([round(point * 5 / 11, 8), None if point == 4 and number == 1 else point * .5])
        specimens = book.create_sheet("All_Specimens")
        specimens.append(["Specimen", "Yield strength (MPa)", "Flexural strength (MPa)"])
        for index, strength in enumerate((11, 20, 62), 1):
            specimens.append([f"{sample} repeat {index}", strength / 10, None if number == 2 and index == 2 else strength])
        metadata = book.create_sheet("DataStudio_Metadata")
        metadata.append(["label", sample])
        book.create_sheet("Private - not selected").append(["DO_NOT_EXPORT_R16", "Unrelated chemistry"])
        book.save(root / f"{sample}.xlsx")
    return root


@pytest.mark.comprehensive
def test_reviewed_flexural_archive_uses_one_native_chooser_and_exact_daily_delivery(tmp_path, monkeypatch):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PyQt6 import QtCore, QtTest, QtWidgets
    import pymupdf
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_editor import _run

    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_flexural import FlexuralFigureEvidence
    from sciplot_core.plot_protocol.paths import read_owner

    raw = _curated(tmp_path)
    digests = {path.name: sha256(path.read_bytes()).hexdigest() for path in raw.iterdir()}
    target = tmp_path / "reviewed flexural.sciplot"

    def review(task):
        result, _ = _run("task", "create", raw, "--rule", "flexural_curve", "--project-file", target,
                         "--task-dir", task, "--full")
        assert result["status"] == "needs_input" and result["question"]["field"] == "flexural_source_review"
        assert not target.exists()
        evidence = result["question"]["evidence"]
        assert {item["file_name"]: item["sha256"] for item in evidence["workbooks"]} == digests
        assert [item["specimens"]["valid_n"] for item in evidence["workbooks"]] == [3, 2]
        assert [item["representative"]["sheet"] for item in evidence["workbooks"]] == ["Representative_Curve"] * 2
        first, second = evidence["workbooks"]
        assert first["representative"]["omitted_rows"] == [7]
        assert second["specimens"]["omitted_rows"] == [2]
        assert all(item["specimens"]["strength"]["column_index"] == 2 for item in (first, second))
        assert "DO_NOT_EXPORT_R16" not in json.dumps(evidence) and "Yield strength" not in json.dumps(evidence)
        return result["question"]

    cancelled_task = tmp_path / "cancelled review"
    cancelled = review(cancelled_task)
    answer = tmp_path / "cancel response.json"
    answer.write_text(json.dumps({"expected_question_id": cancelled["question_id"], "confirm_plan": False}))
    rejected, _ = _run("task", "resume", cancelled_task, "--response", answer, "--full")
    assert rejected["status"] == "cancelled" and not target.exists()

    task = tmp_path / "accepted review"
    approval = review(task)
    selected_delivery = tmp_path / "gui publication"
    peer_delivery = tmp_path / "daily publication"
    archive = tmp_path / "offline" / "moved flexural.sciplot"
    publish_stale = tmp_path / "not written after stale selection"
    chooser_paths = []

    def choose_destination(*_args, **_kwargs):
        chooser_paths.append(selected_delivery)
        return str(selected_delivery if len(chooser_paths) == 1 else publish_stale), ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", choose_destination)

    async def accepted(parameters):
        async with Client(stdio_client(parameters, errlog=sys.__stderr__), read_timeout_seconds=90) as client:
            stale = await client.call_tool("sciplot_task_resume", {"task": str(task), "response": {
                "expected_question_id": "0" * 64, "confirm_plan": True,
            }})
            assert stale.is_error and not target.exists() and not selected_delivery.exists()
            return await _call(client, "sciplot_task_resume", {"task": str(task), "response": {
                "expected_question_id": approval["question_id"], "confirm_plan": True,
            }})

    def run_daily(call):
        with socket_directory(prefix="sp-e16-", endpoints=("e.sock",)) as directory:
            socket = Path(directory) / "e.sock"
            monkeypatch.setenv("SCIPLOT_ENGINE_SOCKET", str(socket))
            try:
                return anyio.run(call, _parameters(cli=True, profile="daily"))
            finally:
                with suppress(OSError, TypeError, KeyError):
                    os.kill(read_owner(socket)["pid"], signal.SIGTERM)

    done = run_daily(accepted)
    assert done["status"] == "complete" and target.is_file(), done
    result = done["result"]
    assert not result["export_performed"] and not selected_delivery.exists() and not peer_delivery.exists()
    rows = result["figures"]
    assert [row["figure_id"] for row in rows] == [row["figure_id"] for row in approval["evidence"]["figures"]]
    assert len(rows) == 2 and len({row["plot_id"] for row in rows}) == 2
    raw.rename(tmp_path / "unmounted equivalent of input")
    archive.parent.mkdir()
    target.rename(archive)
    original = archive.read_bytes()

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(archive, socket_path=None, timeout=75)
    window.show()
    errors = []

    def show_details(expected, *, publish=False, stale=False):
        ran = []

        def interact():
            ran.append(True)
            dialog = app.activeModalWidget()
            try:
                assert isinstance(dialog, FlexuralFigureEvidence)
                text = dialog.details.toPlainText()
                assert all(word in text for word in expected), text
                assert all(digest in text for digest in digests.values())
                assert "DO_NOT_EXPORT_R16" not in text and "Yield strength" not in text
                if stale:
                    moved = archive.rename(archive.with_name("second placement.sciplot"))
                    archive.write_bytes(moved.read_bytes())
                if publish:
                    QtTest.QTest.mouseClick(dialog.export, QtCore.Qt.MouseButton.LeftButton)
                    message = "已更改" if stale else "已导出修订 0"
                    assert message in dialog.notice.text(), dialog.notice.text()
            except Exception as exc:
                errors.append(exc)
            finally:
                if dialog is not None:
                    dialog.reject()

        [menu] = [entry.menu() for entry in window.menuBar().actions() if entry.text() == "弯曲试验" and entry.isVisible()]
        [action] = menu.actions()
        QtCore.QTimer.singleShot(0, interact)
        action.trigger()
        assert ran and not errors, errors or window.status.text()

    def native_selection(index):
        window.figures.setCurrentIndex(index)
        QtTest.QTest.qWait(130)
        assert window.figure_id == rows[index]["plot_id"] and window.summary["revision"] == 0
        assert window.viewer.__class__.__module__ == "veusz.windows.plotwindow"
        assert not window.viewer.pixmapitem.pixmap().isNull()

    try:
        assert window.figures.count() == 2 and window.viewer is None
        assert [window.figures.itemData(i) for i in range(2)] == [row["plot_id"] for row in rows]
        native_selection(0)
        show_details(("Representative_Curve", "代表性曲线", "缺测行：7", "Strain", "Flexural stress"))
        assert not selected_delivery.exists() and not chooser_paths and archive.read_bytes() == original
        native_selection(1)
        show_details(("All_Specimens", "有效 n=2", "总数 3", "MPa", "缺测（未计入）"), publish=True)
        assert len(list(selected_delivery.iterdir())) == 2 and archive.read_bytes() == original

        revision = window.summary["revision_token"].to_payload()
        pins = {"expected_project_id": window.summary["project_id"], "expected_revision": revision}

        async def peer(parameters):
            async with Client(stdio_client(parameters, errlog=sys.__stderr__), read_timeout_seconds=90) as client:
                summary = await _call(client, "sciplot_project_open", {
                    "target": str(archive), "figure_id": revision["plot_id"], "description": {"scope": "summary", **pins},
                })
                assert summary["revision_token"] == revision
                return await _call(client, "sciplot_plot_export", {"plot": str(archive), "handoff": {
                    **pins, "plot_id": revision["plot_id"], "revision": 0, "output_dir": str(peer_delivery),
                    "formats": ["pdf", "source_data"],
                }})

        receipt = run_daily(peer)
        assert all(receipt[key] == revision[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash"))

        def artifacts(path):
            [record], [pdf] = path.glob("*.csv"), path.glob("*.pdf")
            assert "DO_NOT_EXPORT_R16" not in record.read_text() and "Yield strength" not in record.read_text()
            with record.open(newline="") as handle:
                evidence = list(csv.DictReader(handle))
            assert {row.pop("pdf_sha256") for row in evidence} == {sha256(pdf.read_bytes()).hexdigest()}
            assert all(row["plot_id"] == revision["plot_id"] for row in evidence)
            with pymupdf.open(pdf) as paper:
                page = paper[0]
                assert page.get_drawings() and not page.get_images()
                return evidence, page.rect, page.get_pixmap().samples

        assert artifacts(selected_delivery) == artifacts(peer_delivery)
        show_details(("All_Specimens", "有效 n=2"), publish=True, stale=True)
        assert len(chooser_paths) == 1 and not publish_stale.exists() and archive.read_bytes() == original
    finally:
        window.close()
        app.processEvents()
