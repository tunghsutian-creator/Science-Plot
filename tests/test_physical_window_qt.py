"""Actual Qt authoring retains exact axes and optional saved placement pins."""

from PyQt6 import QtCore, QtWidgets

from sciplot_core.plot_editor_physical_window import PhysicalWindowAuthor


def test_native_author_keeps_one_physical_request_and_does_not_infer_from_labels(tmp_path):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    parent = QtWidgets.QWidget()
    project_id = "a" * 32

    def candidate(index, quantity, unit):
        return {"label": f"Plot-{index}", "display_label": "Temperature", "quantity": quantity, "unit": unit,
                "scale_id": "scale:x", "dimension": "x",
                "expected_revision": {"plot_id": f"plot:{index}", "authority": "managed", "revision": 0,
                                      "scientific_hash": "1" * 64, "presentation_hash": "2" * 64}}

    def panel(index, page, status):
        return {"page_name": page, "panel_id": "a", "recipient_plot_id": f"plot:{index}", "status": status,
                "expected_page": {"project_id": project_id, "generation": "kept",
                                  "page_id": page, "revision": 0, "member_sha256": "3" * 64}}

    author = PhysicalWindowAuthor(parent, tmp_path / "Author.sciplot", {"project_id": project_id, "generation": "kept",
        "axes": [candidate(1, "temperature", "K"), candidate(2, "temperature", "C"), candidate(3, "time", "s")],
        "panels": [panel(1, "main", "current"), panel(2, "historic", "stale"),
                   panel(2, "supplement", "current")]})
    author.show()
    app.processEvents()
    assert not author.review.isEnabled()
    for index in (0, 1):
        author.figures.item(index).setCheckState(QtCore.Qt.CheckState.Checked)
    assert author.review.isEnabled()
    author.figures.item(2).setCheckState(QtCore.Qt.CheckState.Checked)
    assert not author.review.isEnabled()
    author.figures.item(2).setCheckState(QtCore.Qt.CheckState.Unchecked)
    assert author.panels.item(1).flags() == QtCore.Qt.ItemFlag.NoItemFlags
    assert author.crop.currentData() == "refuse"
    author.unit.setCurrentIndex(author.unit.findData("C"))
    author.lower.setText("15")
    author.upper.setText("65")
    author.ticks.setText("15, 25, 25")
    author.review.click()
    assert author.isVisible() and "distinct" in author.feedback.text()
    author.ticks.setText("15，25，45，65")
    author.panels.item(2).setCheckState(QtCore.Qt.CheckState.Checked)
    author.review.click()
    request = author.review_request
    assert request["version"] == 6
    assert request["window"] == {"quantity": "temperature", "dimension": "x", "unit": "C",
                                 "domain": [15, 65], "ticks": [15, 25, 45, 65], "out_of_range": "refuse"}
    assert [row["expected_revision"]["plot_id"] for row in request["figures"]] == ["plot:1", "plot:2"]
    assert request["page_rebinds"] == [{"expected_page": panel(2, "supplement", "current")["expected_page"],
                                       "panels": [{"panel_id": "a", "recipient_plot_id": "plot:2"}]}]
