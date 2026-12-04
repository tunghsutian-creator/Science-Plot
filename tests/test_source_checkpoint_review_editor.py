"""Native reviewer differentiates genuine new outputs from changed figures."""

import pytest


@pytest.mark.comprehensive
def test_native_review_switches_existing_pair_to_new_after_only():
    from PyQt6 import QtCore, QtGui, QtWidgets
    from sciplot_core.plot_editor_dialogs import NativePairReview

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    parent = QtWidgets.QWidget()
    old = QtGui.QPixmap(10, 10)
    old.fill(QtCore.Qt.GlobalColor.red)
    current = QtGui.QPixmap(10, 10)
    current.fill(QtCore.Qt.GlobalColor.blue)
    dlg = NativePairReview(parent, "review", [{"plot_id": "existing"}, {"plot_id": "new"}],
                           {"existing": "changed", "new": "admitted"},
                           {"existing": (old, current), "new": (None, current)},
                           lambda item: item["plot_id"], after_caption="after", detail_name="details", ready="ready")
    assert app is not None and not dlg.save.isEnabled()
    assert dlg.before.pixmap().toImage() == old.toImage()
    dlg.choices.setCurrentIndex(1)
    assert dlg.before.text() == "新增图，无旧版预览" and dlg.before.pixmap().isNull()
    assert dlg.after.pixmap().toImage() == current.toImage() and dlg.save.isEnabled()
    dlg.choices.setCurrentIndex(0)
    assert dlg.before.pixmap().toImage() == old.toImage() and not dlg.before.text()
    dlg.close()


def test_daily_advertises_the_canonical_checkpoint_operations_without_requiring_them_for_replay():
    from sciplot_core.mcp_server.daily_schema_projection import discovery_tool
    from sciplot_core.mcp_server.schemas import tool_definitions
    from sciplot_core.project_lifecycle.project_file_checkpoint_inputs import checkpoint_schema

    tool, = [tool for tool in tool_definitions("daily")
             if tool.name == "sciplot_project_file_replace_series_source"]
    request = discovery_tool(tool).input_schema["properties"]["request"]
    assert request["required"] == ["mode"]
    assert request["properties"]["operations"] == checkpoint_schema()["properties"]["operations"]
