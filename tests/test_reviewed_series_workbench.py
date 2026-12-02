"""One existing Workbench plot, real native review, and Daily/CLI approval identity."""

import base64
from contextlib import suppress
import json
import os
from pathlib import Path
import sys
import signal

import pytest
from socket_fixture_helpers import audited_socket_directory  # noqa: F401,F811


@pytest.mark.comprehensive
def test_workbench_reviews_ordered_local_curves_once_with_daily_resources_and_offline_receipt(tmp_path, monkeypatch, audited_socket_directory):  # noqa: F811
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from openpyxl import Workbook
    from PyQt6 import QtCore, QtTest, QtWidgets

    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_append_curves import AppendCurveSelection
    from sciplot_core.plot_editor_dialogs import NativePairReview
    from sciplot_core.plot_editor_source_review import verified_source_preview
    from sciplot_core.plot_editor_sources import SourceWorkbench
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.plot_protocol.paths import read_owner
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_editor import _run

    socket = audited_socket_directory / "engine.sock"
    monkeypatch.setenv("SCIPLOT_ENGINE_SOCKET", str(socket))
    monkeypatch.setenv("HOME", str(tmp_path / "h"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "c"))
    raw = tmp_path / "base.csv"
    raw.write_text("Temperature,Heat Flow\nC,W/g\nRun A,Run A\n66,-0.023\n61,0.008\n61,\n53,-0.016\n")
    new = tmp_path / "new complete workbook.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "Measured"
    for row in (("Temperature", "Heat Flow", "Heat Flow"), ("C", "W/g", "W/g"),
                ("Run B", "Run B", "Run B"), (50, 0.04, -0.09), (51, 0.05, 0.02),
                (51, 0.06, None), (56, 0.07, 0.04), (58, None, -.02)):
        sheet.append(row)
    hidden = book.create_sheet("Workbook internal")
    hidden.sheet_state = "veryHidden"
    hidden.append(["UNSELECTED_PRIVATE", 987654])
    book.save(new)
    book.close()
    source_sha = file_sha256(new)
    archive = tmp_path / "Study.sciplot"
    start, _ = _run("task", "create", raw, "--x", "temperature", "--y", "heat_flow", "--line-only",
                    "--project-file", archive, "--task-dir", tmp_path / "task")
    plot_id = start["result"]["plot_id"]
    before = archive.read_bytes(), archive.stat().st_ino

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    editor = PlotEditor(archive, socket_path=None, timeout=75, figure_id=plot_id)
    editor.show()
    r0 = editor.summary["revision_token"].to_payload()
    project_id = editor.summary["project_id"]
    plan_calls, saved, failures = [], [], []
    real = PlotService.add_series_project_file
    controls = QtWidgets.QDialogButtonBox.StandardButton

    def capture(service, target, request, **kwargs):
        result = real(service, target, request, **kwargs)
        if request["mode"] == "plan":
            plan_calls.append((request, result))
        elif request["mode"] == "approve":
            saved.append(result)
        return result

    monkeypatch.setattr(PlotService, "add_series_project_file", capture)
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *_a, **_kw: (str(new), ""))
    monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", lambda *a, **_kw: (
        next(item for item in a[3] if "Measured" in item or "原始行" in item), True))
    [open_workbench] = [item for item in editor.findChildren(QtWidgets.QPushButton) if item.text() == "项目原始数据…"]

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def later(action):
        def invoke():
            dialog = app.activeModalWidget()
            try:
                action(dialog)
            except BaseException as exc:
                failures.append(exc)
                for active in (app.activeModalWidget(), dialog):
                    if active:
                        active.reject()
        QtCore.QTimer.singleShot(0, invoke)

    async def daily_preview(plan):
        async with Client(stdio_client(_parameters(cli=True, profile="daily"), errlog=sys.__stderr__),
                          read_timeout_seconds=75) as peer:
            response = await _call(peer, "sciplot_project_file_add_series", {"target": str(archive),
                "request": {**plan["apply_request"], "mode": "review_preview"}})
            [row] = plan["images"]
            expected = {scope: Path(row[key]["path"]).read_bytes()
                        for scope, key in (("before", "before_preview"), ("after", "preview"))}
            assert len(response["preview_resources"]) == 2
            for link in response["preview_resources"]:
                package = await peer.call_tool("sciplot_read_result", {"uri": link["uri"]})
                [image] = [item for item in package.content if item.type == "image"]
                assert base64.b64decode(image.data) == expected[link["scope"]]

    def preview(dialog, commit):
        assert isinstance(dialog, NativePairReview)
        request, plan = plan_calls[-1]
        assert request["expected_revision"] == r0 and request["source_sha256"] == source_sha
        assert request["sheet"] == "Measured" and [pair["y_column"] for pair in request["curves"]] == [2, 1]
        [row] = plan["images"]
        for key, label in (("before_preview", dialog.before), ("preview", dialog.after)):
            assert label.pixmap().toImage() == verified_source_preview(row[key]).toImage()
        detail = dialog.detail.toPlainText()
        assert all(visible in detail for visible in ("Measured", "Run B", "B0", "B1", "只画线", "隔 2"))
        assert (archive.read_bytes(), archive.stat().st_ino) == before
        if commit:
            anyio.run(daily_preview, plan)
        click(dialog.buttons.button(controls.Save if commit else controls.Cancel))

    def pairs(dialog, commit):
        assert isinstance(dialog, AppendCurveSelection)
        click(dialog.add_pair)
        for row, y in enumerate((2, 1)):
            x_box, y_box, sample, label, style, stride = (dialog.table.cellWidget(row, col) for col in range(6))
            x_box.setCurrentIndex(x_box.findData(0))
            y_box.setCurrentIndex(y_box.findData(y))
            sample.setText("Run B")
            label.setText(f"B{row}")
            style.setCurrentIndex(style.findData("line_only" if row == 0 else "marker_every"))
            stride.setValue(2)
        click(dialog.buttons.button(controls.Ok))
        # This schedules against the actual next review modal, not another synthetic approval.
        later(lambda active: preview(active, commit))

    def workbench(dialog, commit):
        assert isinstance(dialog, SourceWorkbench) and dialog.add_curves.isEnabled()
        later(lambda active: pairs(active, commit))
        click(dialog.add_curves)
        if not saved:
            assert not commit or failures or "未追加" in dialog.feedback.text(), dialog.feedback.text()
            dialog.reject()

    def payload(name, data):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(data))
        return path

    try:
        for commit in (False, True):
            later(lambda active, choice=commit: workbench(active, choice))
            click(open_workbench)
            assert not failures, failures
            if not commit:
                assert not saved and (archive.read_bytes(), archive.stat().st_ino) == before
        [receipt] = saved
        assert receipt["revision"] == r0["revision"] + 1
        assert editor.summary["plot_id"] == plot_id and editor.summary["revision"] == receipt["revision"]
        assert receipt["scientific_hash"] != r0["scientific_hash"]
        r1 = editor.summary["revision_token"].to_payload()
        approval = plan_calls[-1][1]["apply_request"]
        saved_bytes = archive.read_bytes(), archive.stat().st_ino
        raw.unlink()
        new.unlink()
        archived = archive.rename(tmp_path / "Relocated.sciplot")
        lookup = {**approval, "mode": "lookup"}
        recovered, _ = _run("plot", "add-series", archived, "--request", payload("lookup", lookup), "--direct")
        assert recovered["status"] == "already_saved"
        assert recovered["revision_token"] == r1

        async def offline_daily():
            async with Client(stdio_client(_parameters(cli=True, profile="daily"), errlog=sys.__stderr__),
                              read_timeout_seconds=75) as peer:
                result = await _call(peer, "sciplot_project_file_add_series", {"target": str(archived), "request": lookup})
                assert result["revision_token"] == recovered["revision_token"]

        anyio.run(offline_daily)
        current, _ = _run("plot", "open", archived, "--figure", plot_id, "--direct")
        layers = {target["label"]: (key, target) for key, target in current["edit_targets"].items()
                  if target["kind"] == "layer" and target["label"] in {"Run A", "B0", "B1"}}
        assert layers.keys() == {"Run A", "B0", "B1"}
        assert "style.point.marker" not in layers["Run A"][1]["properties"]
        assert "style.point.marker" not in layers["B0"][1]["properties"]
        assert layers["B1"][1]["style_values"]["style.point.marker_thin_factor"] == 2
        current_token = payload("r1", r1)
        trace, _ = _run("plot", "open", archived, "--figure", plot_id, "--direct", "--scope", "curve_trace",
                        "--target-id", layers["B0"][0], "--project-id", project_id, "--revision-token", current_token,
                        "--point-start", 0, "--point-end", 5)
        assert trace["sample"] == "Run B"
        assert [cell["original"]["y"]["value"] for cell in trace["points"]] == [-.09, .02, None, .04, -.02]
        assert [cell["original"]["x"]["value"] for cell in trace["points"]] == [50., 51., 51., 56., 58.]
        historical, _ = _run("plot", "open", archived, "--figure", plot_id, "--direct", "--scope", "summary",
                             "--project-id", project_id, "--revision-token", payload("r0", r0))
        assert set(historical["curve_trace_targets"]) == {layers["Run A"][0]}
        handoff, _ = _run("plot", "export", archived, "--plot-id", plot_id, "--revision", r1["revision"], "--direct",
                          "--project-id", project_id, "--revision-token", current_token,
                          "--source-data", "--output-dir", tmp_path / "selected")
        assert {item["format"] for item in handoff["exports"]} == {"pdf", "source_data"}
        assert (archived.read_bytes(), archived.stat().st_ino) == saved_bytes
    finally:
        with suppress(OSError, TypeError, KeyError):
            os.kill(read_owner(socket)["pid"], signal.SIGTERM)
        editor.close()
        editor.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
