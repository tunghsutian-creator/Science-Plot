"""Actual offscreen Qt -> painted native mark -> offline scientific evidence."""
import json
from statistics import mean, stdev
import time

import pytest

from test_reviewed_paper_intake_native import _cli, intake_request, measured_fixture, staged_review, wire


@pytest.mark.comprehensive
@pytest.mark.parametrize("scale", [2, 8])
def test_native_click_mark_receipts(scale, tmp_path, monkeypatch):
    from PyQt6 import QtCore, QtTest, QtWidgets
    import numpy as np
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.panel_assembly.archive_selection import PageFigureReader
    from sciplot_core.plot_backends.figure_marks import coordinates, graph_path, mark_nodes, scale_name
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_hit_inspector import HitInspection
    from sciplot_core.project_lifecycle.contracts import RevisionToken

    f = measured_fixture(tmp_path, scale)
    # A known interior, native measured peak, not a synthetic overlay point.
    dsc = f["originals"][1]
    lines = dsc.read_text().splitlines()
    lines[7] = "39\t3.25"
    dsc.write_text("\n".join(lines)+"\n")
    archive = tmp_path / "Original.sciplot"
    intake = tmp_path / "intake"
    review, *_ = staged_review(f, intake_request(f, archive), intake)
    approved = _cli("task", "group", "resume", intake, "--review",
                    wire(tmp_path, "review", {"review_id": review["review_id"], "action": "approve"}))
    assert approved["status"] == "complete"
    archive = archive.rename(tmp_path / "Moved offline.sciplot")
    for source in f["originals"]:
        source.unlink()

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    before = file_sha256(archive), archive.stat().st_ino
    captures, errors = [], []
    native_exec = QtWidgets.QDialog.exec

    def execute(dialog):
        if isinstance(dialog, HitInspection):
            def read():
                try:
                    combo = dialog.choice
                    target = desired
                    choices = [combo.itemData(i) for i in range(combo.count())]
                    assert target in choices, (target, choices)
                    index = choices.index(target)
                    combo.setCurrentIndex(index)
                    assert dialog.copy.isEnabled(), dialog.details.toPlainText()
                    QtTest.QTest.mouseClick(dialog.copy, QtCore.Qt.MouseButton.LeftButton)
                    exact = json.loads(app.clipboard().text())
                    assert exact["policy"] == "current" and exact["reference"] == target
                    captures.append((exact, dialog._receipt))
                except BaseException as exc:
                    errors.append(exc)
                finally:
                    dialog.reject()
            QtCore.QTimer.singleShot(0, read)
        return native_exec(dialog)

    monkeypatch.setattr(QtWidgets.QDialog, "exec", execute)
    start = time.monotonic()
    for item, layer_index, kind, position in (
            ("modulus", 0, "line", {"index": 11 if scale == 2 else 143}),
            ("spectrum", scale-1, "line", {"index": 10 if scale == 2 else 137}),
            ("strength", 0, "bar", {}),
            ("field", 0, "scalar_grid", {"row": 1, "column": 1})):
        editor = PlotEditor(archive, socket_path=None, timeout=60, figure_id=item)
        try:
            editor.show()
            editor.resize(1120, 840)
            editor.inspect_marks.setChecked(True)
            QtTest.QTest.qWait(260)
            viewer = editor.viewer
            current = editor.summary
            session = editor._archive_session
            reader = PageFigureReader(session)
            token = RevisionToken.of(current["native_export_view"].document)
            head = reader.selected_figure(token, "current")
            ir = reader.retained_witness(head.owner, head.envelope, token).ir
            view = ir["views"][0]
            layer = view["layers"][layer_index]
            marks = [m for m in layer["marks"] if m["type"] in ({"line", "point"} if kind == "line" else {kind})]
            mark = next((m for m in marks if m["type"] == "point"), marks[0])
            desired = {"family":{"line":"curve", "bar":"replicate", "scalar_grid":"scalar"}[kind],
                       "view_id":view["id"], "layer_id":layer["id"], "mark_id":mark["id"], **position}
            data = coordinates(ir, layer) if kind != "scalar_grid" else None
            if kind == "bar":
                [polygon] = [n for n in mark_nodes(ir, view, layer, mark) if n["type"] == "polygon"]
                x, y = (mean(polygon["settings"][axis+"Pos"]) for axis in ("x", "y"))
            elif kind == "scalar_grid":
                grid = ir["scalar_grids"][mark["id"]]
                x, y = grid["x_values"][position["column"]], grid["y_values"][position["row"]]
            else:
                data = ir.get("display_curves", {}).get(mark["id"], {}).get("curve", data)
                x, y = (data[axis][position["index"]] for axis in ("x", "y"))
            helper = viewer.painthelper
            graph = graph_path(view["id"])
            bounds = helper.widgetBounds(viewer.document.resolveWidgetPath(None, graph))
            native = []
            for axis, value in zip(("x", "y"), (x, y), strict=True):
                widget = viewer.document.resolveWidgetPath(None, graph+"/"+scale_name(layer[axis+"_scale"]))
                native.append(widget.dataToPlotterCoords(bounds, np.asarray([value]))[0]*helper.cgscale)
            pixel = viewer.viewportTransform().map(QtCore.QPointF(*native)).toPoint()
            overlay = editor._hit_inspector.overlay
            assert editor.childAt(overlay.mapTo(editor, pixel)) is overlay
            QtTest.QTest.mouseClick(overlay, QtCore.Qt.MouseButton.LeftButton, pos=pixel)
            if errors:
                raise errors[0]
            assert captures[-1][0]["reference"] == desired
        finally:
            editor.close()
            app.processEvents()
    assert (file_sha256(archive), archive.stat().st_ino) == before
    assert len(captures) == 4
    (_, dma), (_, spectrum), (_, replicate), (_, scalar) = captures
    assert dma["evidence"]["coordinates"]["y"]["original"]["unit"] == "kPa"
    assert dma["evidence"]["coordinates"]["y"]["mapped"]["unit"] == "MPa"
    assert dma["evidence"]["point"]["original"]["y"]["row_index"] == (12 if scale == 2 else 144)
    assert spectrum["evidence"]["point"]["mapped"]["y"] != spectrum["evidence"]["point"]["displayed"]["y"]
    grouped = replicate["evidence"]
    samples = [p["value"] for p in grouped["points"] if p["status"] == "measured"]
    group = grouped["group"]
    assert len(grouped["points"]) == f["n"] and group["n"] == f["n"]-1
    assert (group["mean"], group["sample_sd"]) == pytest.approx((mean(samples), stdev(samples)))
    assert scalar["evidence"]["cell"]["status"] == "blank_z"
    assert scalar["evidence"]["cell"]["source_row_index"] is not None
    assert scalar["evidence"]["columns"]["z"]["unit"] == "Pa"
    receipt_file = tmp_path / "qt-mark-locators.json"
    receipt_file.write_text(json.dumps({"project_file": str(archive), "captures": captures}))
    print("Real Qt evidence total seconds:", time.monotonic()-start, "wire:", receipt_file)


@pytest.mark.comprehensive
def test_native_observed_peak_review_cancels_then_saves_exact_anchor(tmp_path, monkeypatch):
    from contextlib import closing

    from PyQt6 import QtCore, QtTest, QtWidgets
    import numpy as np
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.panel_assembly.archive_selection import PageFigureReader
    from sciplot_core.plot_backends.figure_marks import graph_path, scale_name
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_dialogs import NativePairReview
    from sciplot_core.plot_editor_history import ArchiveHistoryObservation
    from sciplot_core.plot_editor_hit_inspector import HitInspection
    from sciplot_core.plot_editor_peaks import ArchivePeakEditor
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_lifecycle.project_file_mark_evidence import mark_evidence
    from test_project_file_observed_peaks import _named

    source = tmp_path / "measured calorimetry.csv"
    source.write_text("Temperature,Heat Flow\nC,W/g\nCooling,Cooling\n100,0\n112.5,-0.06\n125,0.30\n"
                      "137.5,-0.08\n150,-0.05\n162.5,0.25\n175,-0.03\n187.5,-0.10\n200,0.07\n")
    archive = tmp_path / "Exact anchor.sciplot"
    identity = _named(archive, source, "dsc_curve")
    source_hash = file_sha256(source)
    source.unlink()
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    editor = PlotEditor(archive, socket_path=None, timeout=60, figure_id=identity["plot_id"])
    native_exec = QtWidgets.QDialog.exec
    errors, events, selected, history_locators = [], [], [], []
    observing_history = False
    before = file_sha256(archive), archive.stat().st_ino

    def execute(dialog):
        def action():
            try:
                if isinstance(dialog, HitInspection):
                    assert dialog._receipt["evidence"]["point"]["original"]["y"] == {"row_index":5,"value":0.30}
                    if observing_history:
                        assert not dialog.add_peak.isVisible()
                        dialog.copy.click()
                        history_locators.append(json.loads(app.clipboard().text()))
                        dialog.reject()
                    else:
                        assert dialog.add_peak.isVisible()
                        selected.append(dialog._receipt)
                        dialog.add_peak.click()
                elif isinstance(dialog, ArchivePeakEditor):
                    assert dialog.candidate.currentData()["point_index"] == 2
                    assert dialog.candidate.count() == 1
                    dialog.text.setText("Measured 125 C")
                    dialog.review.click()
                    if not accept:
                        assert not dialog.isHidden()
                        dialog.reject()
                elif isinstance(dialog, NativePairReview):
                    assert dialog.save.isEnabled() and dialog.before.pixmap() is not None and dialog.after.pixmap() is not None
                    assert (file_sha256(archive), archive.stat().st_ino) == before
                    events.append(accept)
                    if accept:
                        dialog.save.click()
                    else:
                        dialog.reject()
            except BaseException as error:
                errors.append(error)
                dialog.reject()
        QtCore.QTimer.singleShot(0, action)
        return native_exec(dialog)

    monkeypatch.setattr(QtWidgets.QDialog, "exec", execute)
    def anchor_pixel(viewer):
        helper = viewer.painthelper
        bounds = helper.widgetBounds(viewer.document.resolveWidgetPath(None, path))
        def coordinate(axis, value):
            axis_widget = viewer.document.resolveWidgetPath(None, path + "/" + scale_name(layer[axis+"_scale"]))
            return axis_widget.dataToPlotterCoords(bounds, np.asarray([value]))[0]*helper.cgscale
        return viewer.viewportTransform().map(QtCore.QPointF(coordinate("x",125), coordinate("y",.3))).toPoint()

    competing = PlotEditor(archive, socket_path=None, timeout=60, figure_id=identity["plot_id"])
    try:
        competing.resize(950, 710)
        competing.show()
        competing.inspect_marks.setChecked(True)
        editor.resize(1050, 800)
        editor.show()
        editor.inspect_marks.setChecked(True)
        QtTest.QTest.qWait(250)
        viewer = editor.viewer
        session = editor._archive_session
        token = editor.summary["revision_token"]
        reader = PageFigureReader(session)
        head = reader.selected_figure(token, "current")
        ir = reader.retained_witness(head.owner, head.envelope, token).ir
        [view] = ir["views"]
        [layer] = view["layers"]
        path = graph_path(view["id"])
        pixel = anchor_pixel(viewer)
        for accept in (False, True):
            overlay = editor._hit_inspector.overlay
            assert editor.childAt(overlay.mapTo(editor, pixel)) is overlay
            QtTest.QTest.mouseClick(overlay, QtCore.Qt.MouseButton.LeftButton, pos=pixel)
            if errors:
                raise errors[0]
            if not accept:
                assert (file_sha256(archive), archive.stat().st_ino) == before
        assert events == [False,True] and len(selected) == 2
        assert editor.summary["revision"] == 1
        after = file_sha256(archive), archive.stat().st_ino
        completed = len(selected)
        QtTest.QTest.mouseClick(competing._hit_inspector.overlay, QtCore.Qt.MouseButton.LeftButton,
                               pos=anchor_pixel(competing.viewer))
        assert len(selected) == completed and "已更改" in QtWidgets.QToolTip.text()
        assert (file_sha256(archive), archive.stat().st_ino) == after
        competing.close()

        observing_history = True
        history = ArchiveHistoryObservation(editor, archive, selected[0]["project_id"],
                                            {"revision_token": selected[0]["revision_token"], "restorable": False},
                                            editor._archive_service)
        try:
            history.show()
            button = next(b for b in history.findChildren(QtWidgets.QPushButton) if b.text().startswith("在历史原生图"))
            QtTest.QTest.mouseClick(button, QtCore.Qt.MouseButton.LeftButton)
            QtTest.QTest.qWait(330)
            [child] = history.findChildren(QtWidgets.QMainWindow)
            inspector = child._history_hit_inspector
            QtTest.QTest.mouseClick(inspector.overlay, QtCore.Qt.MouseButton.LeftButton,
                                   pos=anchor_pixel(inspector.viewer))
            if errors:
                raise errors[0]
            assert history_locators == [{key: selected[0][key] for key in ("project_id","revision_token","reference")}
                                         | {"policy":"exact"}]
            assert (file_sha256(archive), archive.stat().st_ino) == after
            child.close()
        finally:
            history.close()
    finally:
        competing.close()
        editor.close()
        app.processEvents()

    old = selected[0]
    with closing(PlotService()) as service:
        current = service.open(archive, identity["plot_id"])
    assert current["revision_token"]["revision"] == 1
    assert current["peak_annotations"][0]["text"] == "Measured 125 C"
    active = mark_evidence(archive, expected_project_id=old["project_id"], expected_revision=current["revision_token"],
                           policy="current", reference=old["reference"])
    exact = mark_evidence(archive, expected_project_id=old["project_id"], expected_revision=old["revision_token"],
                          policy="exact", reference=old["reference"])
    assert active["evidence"] == exact["evidence"]
    assert exact["evidence"] == old["evidence"]
    assert exact["evidence"]["coordinates"]["y"]["original"]["sha256"] == source_hash
    (tmp_path / "qt-mark-locators.json").write_text(json.dumps({"project_file": str(archive),
                                                               "captures": [[history_locators[0], exact]]}))
