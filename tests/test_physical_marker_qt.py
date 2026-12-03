"""Inspect only actual painted physical markers at a given archive occurrence."""

from contextlib import suppress
import os
import signal
import json
from pathlib import Path

import pytest


def test_existing_presentation_draft_stages_physical_and_manual_without_changing_stride():
    from PyQt6 import QtWidgets
    from sciplot_core.plot_editor_presentation import ArchivePresentationDraft
    from sciplot_core.plot_engine.typed_intent import POINT_MARKER_DENSITY, POINT_MARKER_THIN_FACTOR

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    pending = []
    controls = ArchivePresentationDraft(None, {"edit_targets": {"mark:a": {
        "label": "Curve A", "properties": [POINT_MARKER_DENSITY, POINT_MARKER_THIN_FACTOR],
        "style_values": {POINT_MARKER_DENSITY: "manual", POINT_MARKER_THIN_FACTOR: 3}}}},
        lambda edits: (pending.extend(edits) is None, ""))
    controls.show()
    app.processEvents()
    assert controls.density.currentData() == "manual"
    controls.density.setCurrentIndex(controls.density.findData("physical"))
    controls.add_edit.click()
    assert "按画框尺寸布点" in controls.pending.item(0).text()
    controls.prop.setCurrentIndex(controls.prop.findData(POINT_MARKER_THIN_FACTOR))
    assert controls.value.text() == "3"
    controls.review.click()
    assert pending == [{"property": POINT_MARKER_DENSITY, "target_id": "mark:a", "value": "physical"}]


def _qualified_measurements(tmp_path, series):
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.project_file_append import project_file_create_xy
    from sciplot_core.task_semantic_contract import validate_intent
    from sciplot_core.task_semantic_creation import build_managed_request, prepare_plan

    names, shas = [], []
    for i in range(series):
        xs = (10., 10., 10.01, 29., 40., 50., 71., 87., 91., 94.) if not i else (
            12. + i / 3, 16. + i / 2, 21. + i, 27. + i/2, 41. + i/2, 52.,
            69. + i/3, 78. + i/5, 83., 95. - i/4)
        yy = (.3, .3, .3001, .7, .2, None, .4, 1.3, None, 1.2) if not i else (
            .2, .4, .25, .8, .6, None, .26, 1.16, None, 1.23)
        source = tmp_path / f"Instrument series {i}.csv"
        source.write_text(f"Temperature,Heat Flow\nC,W/g\nSeries {i},Series {i}\n"
                          + "".join(f"{x:.8g},{y+3*i if y is not None else ''}\n" for x, y in zip(xs, yy, strict=True)))
        names.append(source)
        shas.append(file_sha256(source))
    path = tmp_path / "Observed series.sciplot"
    intent = validate_intent({"rule_id": "ordinary_xy", "x": {"quantity": "temperature"},
                              "y": {"quantity": "heat_flow"}, "display": {"marker_density": "physical"}})
    plan = prepare_plan(names, intent)
    assert not plan["decisions"], plan
    wire = build_managed_request({"request": {"intent": intent, "project_file": str(path)},
                                  "semantic_plan": plan, "semantic_choices": {},
                                  "task_dir": str(tmp_path / "task"), "intent_revision": 1})
    saved = project_file_create_xy(path, wire, capabilities=COMPATIBILITY_CAPABILITIES)
    plot = saved["plot_id"]
    for label, width in (("Wide", 185.), ("Narrow", 89.)):
        compose({"action": "archive-apply", "project_file": str(path), "page_id": label.lower(),
                  "expected_revision": None, "operations": [
                      {"op": "create_page", "name": label, "rows": 1, "columns": 1, "width_mm": width,
                       "height_mm": 112},
                      {"op": "add_figure", "id": "measured", "row": 0, "column": 0, "plot_id": plot},
                  ]})
    for source in names:
        source.unlink()
    return path, plot, saved["project_id"], shas


@pytest.mark.comprehensive
@pytest.mark.parametrize("series", [2, 8])
def test_physical_marker_qt_chooses_shared_rows_only_on_painted_glyphs_then_daily(tmp_path, monkeypatch, series):
    import base64
    import numpy as np
    import anyio
    from mcp import Client
    from PyQt6 import QtCore, QtTest, QtWidgets

    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.plot_backends.figure_marks import graph_path, scale_name
    from sciplot_core.plot_editor_hit_inspector import HitInspection, HitInspector
    from sciplot_core.plot_editor_pages import PaperPages
    from test_mcp_stdio import _call, _parameters
    from socket_fixture_helpers import socket_directory
    from sciplot_core.plot_protocol.paths import read_owner

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    path, plot, project_id, shas = _qualified_measurements(tmp_path, series)
    signature = file_sha256(path)
    parent = QtWidgets.QWidget()
    editor = PaperPages(parent, path, project_id)
    editor.show()
    app.processEvents()
    native_exec = QtWidgets.QDialog.exec
    results, errors, clicks = {}, [], []
    selected_page = ""
    coordinate = ""

    def drive(exec_dialog):
        def click_or_observe():
            try:
                if isinstance(exec_dialog, HitInspection):
                    fields = [(i, exec_dialog.choice.itemData(i)) for i in range(exec_dialog.choice.count())]
                    if coordinate == "coincident":
                        assert fields[0][1] is None and exec_dialog._receipt is None
                    records = []
                    for i, reference in fields:
                        if not reference or reference["layer_id"] != "layer:response:0":
                            continue
                        exec_dialog.choice.setCurrentIndex(i)
                        receipt = exec_dialog._receipt
                        assert receipt is not None, exec_dialog.details.toPlainText()
                        assert receipt["evidence"]["coordinates"]["y"]["original"]["sha256"] == shas[0]
                        exec_dialog.copy.click()
                        records.append((json.loads(app.clipboard().text()), receipt))
                    results[selected_page, coordinate] = records
                    return
                assert "按画框尺寸布点" in exec_dialog.findChild(QtWidgets.QLabel).text()
                graph = graph_path("view:main")
                viewer = exec_dialog.findChild(QtWidgets.QGraphicsView)
                inspector = viewer.findChild(HitInspector)
                QtTest.QTest.qWait(220)  # Let the physical viewport transform follow the first actual paint.
                native, helper = viewer.document, viewer.painthelper
                box = helper.widgetBounds(native.resolveWidgetPath(None, graph))
                axes = [native.resolveWidgetPath(None, graph + "/" + scale_name("scale:" + name))
                        for name in ("x", "y")]
                measured = [(10, .3, "coincident"), (71, .4, "run-left"), (87, 1.3, "run-right")]
                for x, y, label in measured:
                    raw = [axis.dataToPlotterCoords(box, np.asarray([value]))[0] * helper.cgscale
                           for axis, value in zip(axes, (x, y), strict=True)]
                    pixel = viewer.viewportTransform().map(QtCore.QPointF(*raw)).toPoint()
                    clicks.append((selected_page, label))
                    clicked(label, inspector, pixel)
            except BaseException as error:
                errors.append(error)
            finally:
                exec_dialog.reject()

        QtCore.QTimer.singleShot(0, click_or_observe)
        return native_exec(exec_dialog)

    def clicked(label, inspector, pixel):
        nonlocal coordinate
        coordinate = label
        QtTest.QTest.mouseClick(inspector.overlay, QtCore.Qt.MouseButton.LeftButton, pos=pixel)

    monkeypatch.setattr(QtWidgets.QDialog, "exec", drive)
    for selected_page in ("wide", "narrow"):
        editor.pages.setCurrentIndex(editor.pages.findData(selected_page))
        editor.grid.setCurrentCell(0, 0)
        editor.inspect_panel.click()
        assert "不能读取面板证据" not in editor.status.text(), editor.status.text()
    if errors:
        raise errors[0]
    assert len(clicks) == 6 and len(results) == 6
    for name in ("wide", "narrow"):
        for label, expected in (("coincident", {3, 4}), ("run-left", {9}), ("run-right", {10})):
            records = results[name, label]
            assert {r["evidence"]["point"]["original"]["x"]["row_index"] for _, r in records} == expected
            assert all(locator["panel"]["expected_page"]["page_id"] == name for locator, _ in records)
    assert file_sha256(path) == signature

    async def recheck(parameters):
        async with Client(parameters, read_timeout_seconds=60) as daily:
            for records in results.values():
                for locator, qt in records:
                    observed = await _call(daily, "sciplot_project_open", {
                        "target": str(path), "description": {"scope": "mark_evidence", "mark_locator": locator}})
                    assert observed == qt

    with socket_directory(prefix="sp-r21-qt-", dir="/tmp") as short:
        socket = Path(short) / "engine.sock"
        parameters = _parameters(cli=True, profile="daily")
        parameters.env = {**(parameters.env or {}), "SCIPLOT_ENGINE_SOCKET": str(socket)}
        try:
            anyio.run(recheck, parameters)
        finally:
            with suppress(OSError):
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)
    assert file_sha256(path) == signature
    editor.close()
