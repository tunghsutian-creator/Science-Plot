"""The native paper picker honors exact physical placements and refuses raster evidence."""

from contextlib import closing
import json

from PIL import Image
import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.panel_assembly.service import compose
from sciplot_core.plot_engine.service import PlotService
from test_project_file_observed_peaks import _named


@pytest.mark.comprehensive
def test_placed_panel_hit_reflows_exact_selected_occurrence_and_copies_panel_token(tmp_path, monkeypatch):
    import numpy as np
    from PyQt6 import QtCore, QtTest, QtWidgets
    from sciplot_core.plot_backends.figure_marks import graph_path, scale_name
    from sciplot_core.plot_editor_hit_inspector import HitInspection, HitInspector
    from sciplot_core.plot_editor_pages import PaperPages
    from sciplot_core.plot_editor_paper_hits import held_paper_view

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    raw = tmp_path / "Measured DSC.csv"
    raw.write_text("Temperature,Heat Flow\nC,W/g\nE1,E1\n100,0.01\n120,0.05\n140,0.02\n160,0.03\n")
    sha = file_sha256(raw)
    paper = tmp_path / "Paper.sciplot"
    plot = _named(paper, raw, "dsc_curve")["plot_id"]
    artwork = tmp_path / "picture.png"
    Image.new("RGB", (48, 32), "blue").save(artwork)
    common = {"project_file": str(paper), "page_id": "main"}
    compose({"action": "archive-apply", **common, "expected_revision": None, "operations": [
        {"op": "create_page", "name": "Main manuscript", "rows": 2, "columns": 3,
         "width_mm": 234, "height_mm": 175},
        {"op": "add_figure", "id": "narrow", "plot_id": plot, "row": 0, "column": 0},
        {"op": "add_figure", "id": "wide", "plot_id": plot, "row": 0, "column": 1, "column_span": 2},
        {"op": "add_asset", "id": "raster", "source": {"kind": "archive_asset_import",
            "binding": {"path": str(artwork), "expected_sha256": file_sha256(artwork)}}, "row": 1, "column": 0},
        {"op": "set_crop", "id": "raster", "crop": [.125, .25, .875, .75]},
    ]})
    token = compose({"action": "archive-inspect", **common})["page_token"]
    with closing(PlotService()) as service:
        current = service.open(paper, plot)
        plan = service.intent(paper, {"mode": "plan", "plot_id": plot, "base_revision": 0,
                                      "idempotency_key": "new axis", "expected_project_id": current["project_id"],
                                      "expected_revision": current["revision_token"], "target_id": "axis:x",
                                      "property": "axis.label", "value": "Current unbound axis"})
        assert service.intent(paper, plan["apply_request"])["revision"] == 1
    raw.unlink()
    artwork.unlink()
    archive_hash = file_sha256(paper)
    widths = []
    for selected in ("narrow", "wide"):
        with held_paper_view(paper, token, selected) as held:
            _, occurrence, witness, ir, _, size = held
            widths.append(size[0])
            assert list(occurrence.page.selected) == [selected] and occurrence.page.assets == {}
            assert ir["scientific_hash"] == witness.envelope["document"]["scientific_hash"]
            assert witness.envelope["document"]["revision"] == 0
    assert widths[1] > widths[0] * 1.8
    with pytest.raises(AssemblyError, match="嵌入图片"):
        with held_paper_view(paper, token, "raster"):
            pytest.fail("Raster artwork does not expose native records")

    parent = QtWidgets.QWidget()
    problems, copied, receipts = [], [], []
    native_exec = QtWidgets.QDialog.exec

    def exec_click(dialog):
        def drive():
            try:
                if isinstance(dialog, HitInspection):
                    if dialog.choice.currentData() is None:
                        dialog.choice.setCurrentIndex(1)
                    words = dialog.details.toPlainText()
                    assert sha in words and "r0" in words and "120" in words
                    assert not dialog.add_peak.isVisible()
                    dialog.copy.click()
                    copied.append(json.loads(app.clipboard().text()))
                    receipts.append(dialog._receipt)
                else:
                    viewer = dialog.findChild(QtWidgets.QGraphicsView)
                    inspector = viewer.findChild(HitInspector)
                    assert inspector is not None
                    observed = viewer.document
                    helper = viewer.painthelper
                    record, = helper.widgetBoundsIterator(widgettype=type(observed.resolveWidgetPath(None, graph_path("view:main"))))
                    _, bounds = record
                    graph = graph_path("view:main")
                    x = observed.resolveWidgetPath(None, graph + "/" + scale_name("scale:x"))
                    y = observed.resolveWidgetPath(None, graph + "/" + scale_name("scale:y"))
                    point = QtCore.QPointF(x.dataToPlotterCoords(bounds, np.asarray([120.]))[0] * helper.cgscale,
                                           y.dataToPlotterCoords(bounds, np.asarray([.05]))[0] * helper.cgscale)
                    click = viewer.viewportTransform().map(point).toPoint()

                    assert inspector.overlay.rect().contains(click)
                    QtTest.QTest.mouseClick(inspector.overlay, QtCore.Qt.MouseButton.LeftButton, pos=click)
                    assert copied, "The real mouse click should open native evidence."
            except BaseException as error:
                problems.append(error)
            dialog.reject()
        QtCore.QTimer.singleShot(0, drive)
        return native_exec(dialog)

    monkeypatch.setattr(QtWidgets.QDialog, "exec", exec_click)
    pages = PaperPages(parent, paper, token["project_id"])
    pages.show()
    app.processEvents()
    pages.grid.setCurrentCell(0, 1)
    assert pages.inspect_panel.isEnabled()
    pages.inspect_panel.click()
    pages.close()
    if problems:
        raise problems[0]
    [locator] = copied
    assert locator["panel"] == {"expected_page": pages.page["page_token"], "panel_id": "wide"}
    assert locator["revision_token"]["revision"] == 0 and locator["policy"] == "exact"
    assert locator["reference"]["family"] == "curve" and locator["reference"]["index"] == 1
    assert file_sha256(paper) == archive_hash
    (tmp_path / "qt-mark-locators.json").write_text(json.dumps({"project_file": str(paper),
                                                              "captures": [[locator, receipts[0]]]}))
