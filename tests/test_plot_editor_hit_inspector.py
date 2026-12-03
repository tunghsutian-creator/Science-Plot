"""Offscreen native Qt gesture isolation and exact evidence selection."""

import json

from PyQt6 import QtCore, QtTest, QtWidgets

from sciplot_core.plot_editor_hit_inspector import install_hit_inspector


def _curve(index):
    return {"family": "curve", "view_id": "view:main", "layer_id": "layer:measured",
            "mark_id": "point:measured", "index": index}


def _curve_receipt(hit):
    return {"reference": hit, "project_id": "study", "revision_token": {"revision": 8}, "evidence": {
        "sample": "A", "coordinates": {"x": {"original": {
            "file_name": "sealed.xlsx", "table_selection": {"sheet": "A"},
            "column_index": 1, "sha256": "77" * 32, "unit": "s"}, "mapped": {"unit": "s"}}},
        "point": {"original": {"x": {"value": 25, "row_index": 16}}, "mapped": {"x": 50}},
    }}


def test_pointer_overlay_is_opt_in_and_never_forwards_gesture_to_native_plot(monkeypatch):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    widget = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(widget)
    graphic = QtWidgets.QGraphicsView()
    graphic.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    layout.addWidget(graphic)
    widget.resize(500, 400)
    widget.show()
    app.processEvents()
    hits, reads, annotations = [], [], []
    def locate(viewer, position):
        hits.append((viewer, position))
        return [_curve(0), _curve(4)]

    def observe(hit):
        reads.append(hit)
        return _curve_receipt(hit)

    inspector = install_hit_inspector(graphic, locate, observe, parent=widget,
                                      annotate=lambda hit, receipt: annotations.append((hit, receipt)),
                                      can_annotate=lambda hit, _: hit["index"] == 4)
    center = graphic.viewport().rect().center()
    at_panel = graphic.viewport().mapTo(widget, center)
    assert widget.childAt(at_panel) is not inspector.overlay

    inspector.set_enabled(True)
    app.processEvents()
    mouse_target = widget.childAt(at_panel)
    assert mouse_target is inspector.overlay
    assert graphic.testAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert inspector.overlay.focusPolicy() == QtCore.Qt.FocusPolicy.NoFocus
    assert inspector.overlay.mapFrom(widget, at_panel) == center

    problems = []
    native_exec = QtWidgets.QDialog.exec
    def exec_with_actions(dialog):
        def select_candidate():
            try:
                assert not reads and dialog.choice.currentData() is None and not dialog.copy.isEnabled()
                dialog.choice.setCurrentIndex(2)
                assert reads == [_curve(4)]
                assert "sealed.xlsx · A · SHA-256" in dialog.details.toPlainText()
                assert "25 s，行 16 / 列 1" in dialog.details.toPlainText()
                assert "映射坐标 50 s" in dialog.details.toPlainText()
                assert dialog.add_peak.isVisible()
                dialog.copy.click()
                assert json.loads(app.clipboard().text()) == {"project_id": "study", "revision_token": {"revision": 8},
                                                               "reference": _curve(4), "policy": "current"}
                dialog.add_peak.click()
            except BaseException as problem:
                problems.append(problem)
                dialog.reject()
        QtCore.QTimer.singleShot(0, select_candidate)
        return native_exec(dialog)

    monkeypatch.setattr(QtWidgets.QDialog, "exec", exec_with_actions)
    QtTest.QTest.mouseClick(mouse_target, QtCore.Qt.MouseButton.RightButton, pos=center)
    QtTest.QTest.mousePress(mouse_target, QtCore.Qt.MouseButton.LeftButton, pos=center)
    QtTest.QTest.mouseRelease(mouse_target, QtCore.Qt.MouseButton.LeftButton, pos=center + QtCore.QPoint(40, 0))
    assert not hits
    QtTest.QTest.mouseClick(mouse_target, QtCore.Qt.MouseButton.LeftButton, pos=center)
    if problems:
        raise problems[0]
    assert hits == [(graphic, QtCore.QPointF(center))]
    assert annotations == [(_curve(4), _curve_receipt(_curve(4)))]
    widget.resize(540, 440)
    app.processEvents()
    assert inspector.overlay.size() == graphic.viewport().size()
    inspector.set_enabled(False)
    assert inspector.overlay.isHidden() and widget.childAt(at_panel) is not inspector.overlay
    widget.close()
