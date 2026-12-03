"""Resolve native painted coordinates, not an unrendered figure approximation."""
from pathlib import Path

import numpy as np
import pytest

from test_scalar_figure_core import resolve, scalar_figure


@pytest.mark.comprehensive
def test_native_heatmap_hit_returns_unobserved_cell_under_own_axis_transform(tmp_path):
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QTransform
    from PyQt6.QtWidgets import QApplication
    from veusz.document.painthelper import PaintHelper
    from types import SimpleNamespace

    from sciplot_core.plot_backends.figure_marks import graph_path, scale_name
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_editor_native_hit import native_hits
    from sciplot_core.veusz_worker.document_edit import loaded_native_document

    app = QApplication.instance() or QApplication([])
    spec, datasets = scalar_figure()
    ir = resolve(spec, datasets)
    compiler = ManagedVeuszCompiler()
    artifact = compiler.compile_ir(ir, tmp_path / "native")
    with loaded_native_document(Path(artifact["document"]), exact_scalar_grid=True) as doc:
        helper = PaintHelper(doc, (390, 280))
        doc.paintTo(helper, 0)
        transform = QTransform().translate(39, 28).scale(1.12, 1.12)
        viewer = SimpleNamespace(document=doc, painthelper=helper, viewportTransform=lambda: transform)
        [view] = ir["views"]
        [layer] = view["layers"]
        def project(dimension, value):
            axis = doc.resolveWidgetPath(None, graph_path(view["id"]) + "/" + scale_name(layer[dimension + "_scale"]))
            return axis.dataToPlotterCoords(helper.widgetBounds(doc.resolveWidgetPath(None, graph_path(view["id"]))), np.asarray([value]))[0]
        grid = ir["scalar_grids"]["mark:scalar"]
        assert grid["z_values"][0][2] is None
        pos = transform.map(QPointF(project("x", grid["x_values"][2]), project("y", grid["y_values"][0])))
        assert native_hits(viewer, ir, pos) == [{"family": "scalar", "view_id": view["id"],
                    "layer_id": layer["id"], "mark_id": "mark:scalar", "row": 0, "column": 2}]
        assert native_hits(viewer, ir, QPointF(-500, -500)) == []
    assert app is not None


@pytest.mark.comprehensive
def test_qt_log_axis_click_retains_overlaps_and_excludes_clipped_vertices(tmp_path, monkeypatch):
    from copy import deepcopy
    from PyQt6 import QtCore, QtTest, QtWidgets
    from sciplot_core.plot_backends.figure_marks import graph_path, scale_name
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_editor_hit_inspector import HitInspection, install_hit_inspector
    from sciplot_core.plot_editor_native_hit import native_hits
    from sciplot_core.plot_editor_native_view import open_plot_view
    from test_figure_grammar import example

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    spec, raw = example()
    spec["scales"][0].update(domain=[1., 100.], transform="log")
    view, = spec["views"]
    view["axes"][0]["ticks"] = [1., 10., 100.]
    raw["raw:A"]["columns"]["column:0"]["values"] = [.99, 10., 80.]
    raw["raw:A"]["columns"]["column:1"]["values"] = [12., 6., 14.]
    second = deepcopy(view["layers"][0])
    second.update(id="layer:repeat", z_order=1, label="Overlap", legend={"label": "", "visible": False})
    for i, mark in enumerate(second["marks"]):
        mark["id"] = f"mark:repeat:{i}"
    view["layers"].append(second)
    ir = resolve(spec, raw)
    artifact = ManagedVeuszCompiler().compile_ir(ir, tmp_path / "native", preview=False)
    shell = QtWidgets.QMainWindow()
    viewer = open_plot_view(shell, Path(artifact["document"]), artifact["document_sha256"])
    shell.setCentralWidget(viewer)
    locate = []
    def find(native, pos):
        hits = native_hits(native, ir, pos)
        locate.append(hits)
        return hits
    dialogs = []
    def review(dialog):
        dialogs.append([dialog.choice.itemData(i) for i in range(dialog.choice.count())])
        return QtWidgets.QDialog.DialogCode.Rejected
    monkeypatch.setattr(HitInspection, "exec", review)
    inspector = install_hit_inspector(viewer, find, lambda hit: None, parent=shell)
    shell.resize(780, 590)
    shell.show()
    viewer.setZoomFactor(1.17)
    inspector.set_enabled(True)
    viewer.checkPlotUpdate()
    for _ in range(100):
        app.processEvents()
        if viewer.painthelper is not None and inspector.overlay.isVisible():
            break
        QtTest.QTest.qWait(20)
    try:
        helper = viewer.painthelper
        assert helper is not None and inspector.overlay.isVisible()
        root = graph_path(view["id"])
        graph = viewer.document.resolveWidgetPath(None, root)
        bounds = helper.widgetBounds(graph)
        def scene_point(x, y):
            p = []
            for value, dim in zip((x, y), "xy", strict=True):
                axis = viewer.document.resolveWidgetPath(None, root + "/" + scale_name("scale:" + dim))
                p.append(axis.dataToPlotterCoords(bounds, np.asarray([value]))[0] * helper.cgscale)
            return QtCore.QPointF(*p)
        overlap = viewer.mapFromScene(scene_point(10., 6.))
        assert abs(scene_point(10., 6.).x() - (bounds[0] + bounds[2]) * helper.cgscale / 2) < 1
        assert len(native_hits(viewer, ir, QtCore.QPointF(overlap))) == 2
        assert shell.childAt(inspector.overlay.mapTo(shell, overlap)) is inspector.overlay
        QtTest.QTest.mouseClick(inspector.overlay, QtCore.Qt.MouseButton.LeftButton, pos=overlap)
        assert dialogs and dialogs[0][0] is None
        assert {item["layer_id"] for item in dialogs[0][1:]} == {"layer:modulus", "layer:repeat"}
        assert {item["index"] for item in locate[-1]} == {1}
        near_edge = viewer.mapFromScene(scene_point(1.01, 12.))
        assert abs(viewer.mapFromScene(scene_point(.99, 12.)).x() - near_edge.x()) <= 6
        QtTest.QTest.mouseClick(inspector.overlay, QtCore.Qt.MouseButton.LeftButton, pos=near_edge)
        assert locate[-1] == [] and len(dialogs) == 1
    finally:
        shell.close()
        shell.deleteLater()
