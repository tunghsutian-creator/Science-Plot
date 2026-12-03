"""Blocked publication feedback carries only exact repair evidence, never an approval."""

import json

from PyQt6 import QtWidgets

from sciplot_core.plot_editor_paper_portfolio import PortfolioQualityRepair, _quality_details


def test_native_blocker_shows_exact_layout_and_density_without_approval(tmp_path):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    parent = QtWidgets.QWidget()
    ticket = {"paper_dir": str(tmp_path / "Held good pages"), "quality_id": "7" * 64,
              "status": "quality_blocked", "retained_items": [{"label": "Unchanged"}],
              "quality_issues": [
                  {"label": "Main", "name": "Main page", "panel_id": "thermal",
                   "reason_code": "paper_native_layout",
                   "native_issues": [{"code": "labels_outside", "semantic_id": "legend:view:main",
                                      "bounds_mm": [2, 7, 27, 90], "allowed_bounds_mm": [2, 7, 27, 78]}]},
                  {"label": "SI", "name": "Supplement", "panel_id": "microscopy",
                   "reason_code": "paper_raster_ppi_below_minimum", "effective_ppi": [285.75, 190.50],
                   "minimum_raster_ppi": 300, "placement_mm": [8, 10, 80, 60], "crop": [0, 0, 1, .5]},
              ]}
    native = PortfolioQualityRepair(parent, ticket)
    native.show()
    app.processEvents()
    assert "Main" in native.issues.currentText() and "thermal" in native.issues.currentText()
    assert "legend:view:main" in native.details.toPlainText() and "[2, 7, 27, 78]" in native.details.toPlainText()
    native.issues.setCurrentIndex(1)
    text = native.details.toPlainText()
    assert "Supplement" in text and "microscopy" in text and "285.75 PPI" in text and "190.50 PPI" in text
    assert "300 PPI" in text and "[8, 10, 80, 60] mm" in text and "DPI 标签" in text
    native.copy_resume.click()
    assert json.loads(app.clipboard().text()) == {"quality_resume": {
        key: ticket[key] for key in ("paper_dir", "quality_id")}}
    assert {button.text() for button in native.findChildren(QtWidgets.QPushButton)} == {"Close", "复制修复后重审的凭证"}
    native.close()


def test_native_reports_solver_space_without_inventing_measured_bounds():
    text = _quality_details({"label": "SI", "name": "Supplement", "panel_id": "curve",
        "reason_code": "figure_layout_legend_no_space", "native_frame_mm": [105.8, 37.7],
        "native_issues": [{"guide_id": "guide:legend", "path": "/guides", "constraint": "legend_space"}]})
    assert "guide:legend" in text and "画框空间不足" in text and "[105.8, 37.7] mm" in text
    assert "未绘制字形" in text and "实测边界" not in text


def test_existing_daily_paper_tool_advertises_exact_quality_repair_without_new_tool():
    from sciplot_core.mcp_server.server import Adapter

    exposed = Adapter(profile="daily").tools
    start = exposed["sciplot_paper_start"].input_schema["properties"]["request"]
    options = start["properties"]
    assert options["quality_review"] == {"const": True}
    assert options["minimum_raster_ppi"] == {"type": "number", "exclusiveMinimum": 0}
    resume = options["quality_resume"]
    assert resume["additionalProperties"] is False and set(resume["required"]) == {"paper_dir", "quality_id"}
    assert "not approvable" in start["description"]
    assert not any(name.startswith("sciplot_paper_quality_") for name in exposed)
