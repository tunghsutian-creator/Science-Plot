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
