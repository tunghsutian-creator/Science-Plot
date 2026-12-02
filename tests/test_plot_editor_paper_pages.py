"""The Finder editor inspects and updates the same page bindings as command clients."""

from contextlib import closing
from hashlib import sha256

import pytest

from test_project_file_append import _save_axis_revision, ordinary_archive  # noqa: F401


@pytest.mark.comprehensive
def test_editor_reads_ai_pages_rebinds_only_reviewed_panel_and_exports_selected_pdf(
    ordinary_archive, tmp_path, monkeypatch,  # noqa: F811
):
    import pymupdf
    from PIL import Image
    from PyQt6 import QtWidgets
    from sciplot_core import plot_editor_pages
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    archive, first, _, request = ordinary_archive
    with project_file_read_session(archive) as session:
        generation = session.opened_generation
    with closing(PlotService()) as service:
        other = service.append_project_file_xy(archive, request, expected_generation=generation)["plot_id"]

    photo = tmp_path / "specimen.png"
    Image.new("RGB", (60, 40), "tomato").save(photo)
    def command(action, **params):
        return compose({"action": action, "project_file": str(archive), **params})
    for page_id, name, panel in [
        ("paper", "Main figure", {"op": "add_figure", "plot_id": first}),
        ("si", "Supporting", {"op": "add_asset", "source": {"kind": "archive_asset_import", "binding":
            {"path": str(photo), "expected_sha256": sha256(photo.read_bytes()).hexdigest()}}}),
    ]:
        command("archive-apply", page_id=page_id, expected_revision=None, operations=[
            {"op": "create_page", "name": name, "rows": 1, "columns": 1, "width_mm": 122, "height_mm": 74},
            {"id": "panel-1", "row": 0, "column": 0, **panel}])

    window = PlotEditor(archive, socket_path=None, timeout=2)
    try:
        window.figures.setCurrentIndex(window.figures.findData(other))
        assert window.figure_id == other, window.status.text()
        native = window.viewer
        window.label.setText("unfinished local draft")
        window.label.setModified(True)

        visited = []

        def visit(dialog):
            visited.append(dialog)
            assert dialog.page["page_id"] == "paper"
            assert dialog.grid.item(0, 0).text().startswith("a · panel-1")
            assert dialog.export_page.isEnabled()
            _save_axis_revision(archive, first, "Corrected source label")
            saved = archive.read_bytes()
            dialog.refresh.click()
            dialog.grid.setCurrentCell(0, 0)
            assert dialog.update_panel.isEnabled() and not dialog.export_page.isEnabled()
            assert "图形样式已变" in dialog.grid.item(0, 0).text()
            monkeypatch.setattr(plot_editor_pages, "confirm", lambda *_: False)
            dialog.update_panel.click()
            assert saved == archive.read_bytes()
            monkeypatch.setattr(plot_editor_pages, "confirm", lambda *_: True)
            dialog.update_panel.click()
            assert dialog.page["revision"] == 1 and dialog.export_page.isEnabled()
            assert command("archive-inspect", page_id="si")["revision"] == 0
            dialog.pages.setCurrentIndex(dialog.pages.findData("si"))
            assert dialog.page["name"] == "Supporting"
            target = tmp_path / "chosen-page.pdf"
            monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(target), ""))
            dialog.export_page.click()
            assert target.is_file(), dialog.status.text()
            with pymupdf.open(target) as pdf:
                assert len(pdf) == 1 and pdf[0].get_images()
                assert pdf[0].rect.width == pytest.approx(122 * 72 / 25.4, abs=.01)
            dialog.back.click()

        monkeypatch.setattr(plot_editor_pages.PaperPages, "exec", visit)
        window.pages_button.click()
        assert len(visited) == 1
        assert window.figure_id == other and window.viewer is native
        assert window.label.text() == "unfinished local draft"
    finally:
        window.close()
        app.processEvents()


def test_image_only_page_opens_without_a_plot_and_refuses_a_replaced_project(tmp_path, monkeypatch):
    from PIL import Image
    from PyQt6 import QtWidgets
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_pages import PaperPages
    from sciplot_core.project_lifecycle.project_file import create_project_file
    from sciplot_core.project_store.repository import FileProjectStore

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    photo = tmp_path / "fracture.png"
    Image.new("RGB", (40, 30), "teal").save(photo)
    def make(name):
        root = tmp_path / name
        root.mkdir()
        store = FileProjectStore(root)
        target = root.with_suffix(".sciplot")
        create_project_file(target, store, expected_generation=store.snapshot(import_legacy=True)["generation"])
        compose({"action": "archive-apply", "project_file": str(target), "page_id": "si",
                 "expected_revision": None, "operations": [
                     {"op": "create_page", "name": "Microscopy", "rows": 1, "columns": 2,
                      "width_mm": 95, "height_mm": 50},
                     {"op": "add_asset", "id": "fracture", "row": 0, "column": 0, "column_span": 2,
                      "source": {"kind": "archive_asset_import", "binding":
                                 {"path": str(photo), "expected_sha256": sha256(photo.read_bytes()).hexdigest()}}}]})
        return target

    archive, replacement = make("paper"), make("other")
    window = PlotEditor(archive, socket_path=None, timeout=2)
    try:
        assert window.pages_button.isEnabled() and window.viewer is None
        assert not window.review.isEnabled()
        dialog = PaperPages(window, archive, window.archive_project_id)
        assert dialog.grid.columnSpan(0, 0) == 2
        assert "image/png" in dialog.grid.item(0, 0).text()
        newer = replacement.read_bytes()
        replacement.replace(archive)
        output = tmp_path / "wrong.pdf"
        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(output), ""))
        dialog.export_page.click()
        assert not output.exists() and archive.read_bytes() == newer
        assert not dialog.export_page.isEnabled()
        dialog.refresh.click()
        assert "已被替换" in dialog.status.text() and dialog.pages.count() == 0
    finally:
        window.close()
        app.processEvents()
