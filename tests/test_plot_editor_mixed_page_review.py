"""Existing native PaperPages: real mixed-page drafting, preview, write, and publication."""

import csv
import json
from hashlib import sha256
from io import BytesIO
from math import isclose
from pathlib import Path
import subprocess
from zipfile import ZipFile

import pytest


@pytest.mark.comprehensive
def test_qt_reviews_one_mixed_paper_page_and_publishes_approved_bytes(tmp_path, monkeypatch):
    import anyio
    import pymupdf
    from mcp import Client
    from PIL import Image, ImageDraw
    from PyQt6 import QtCore, QtTest, QtWidgets
    from test_mcp_stdio import _call, _parameters
    from test_project_file_style_editor import _project

    from sciplot_core.panel_assembly.archive_assets import asset_member_name
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_page_draft import PageDraft
    from sciplot_core.plot_editor_page_review import _PageReview
    from sciplot_core.plot_editor_pages import PaperPages
    from sciplot_core.project_lifecycle import project_file

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / "cache"))
    archive, ids, originals = _project(tmp_path)
    archive = archive.rename(tmp_path / "Offline manuscript.sciplot")
    for path, raw in originals:
        assert path.read_bytes() == raw
        path.unlink()
    source = tmp_path / "Raw microscopy.png"
    image = Image.new("RGB", (100, 80), (255, 0, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle((12, 20, 49, 66), fill=(240, 119, 23))
    draw.rectangle((50, 20, 87, 66), fill=(14, 100, 210))
    image.save(source)
    raw_image = source.read_bytes()
    image_sha = sha256(raw_image).hexdigest()
    monkeypatch.setattr("platformdirs.user_state_path", lambda _app: tmp_path / "state")
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *_a, **_k: (str(source), ""))
    out = tmp_path / "Approved paper"
    occupied = tmp_path / "Existing delivery"
    occupied.mkdir()
    prior = occupied / "do not overwrite.txt"
    prior.write_text("untouched")
    destination = [out]
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(destination[0]), ""))

    common = {"project_file": str(archive)}
    original = compose({"action": "archive-apply", **common, "page_id": "paper", "expected_revision": None,
        "operations": [{"op": "create_page", "name": "Mixed manuscript", "rows": 2, "columns": 2,
                        "width_mm": 208, "height_mm": 158},
                       {"op": "add_figure", "id": "calorimetry", "row": 0, "column": 0, "plot_id": ids["dsc"]}]})
    project = original["project_id"]
    thin = compose({"action": "archive-apply", **common, "page_id": "thin", "expected_revision": None,
        "operations": [{"op": "create_page", "name": "Thin manuscript", "rows": 1, "columns": 2,
                        "width_mm": 208, "height_mm": 100},
                       {"op": "add_figure", "id": "narrow-ft", "row": 0, "column": 0, "plot_id": ids["ftir"]}]})
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    w = PlotEditor(archive, socket_path=None, timeout=75)
    w.show()
    recorded, rendered, errors = [], [], []
    real_publish = project_file._publish
    real_native = ManagedVeuszCompiler.render_panel_pdf

    def record_publish(path, staged, candidate, baseline, **kwargs):
        result = real_publish(path, staged, candidate, baseline, **kwargs)
        if path == archive:
            recorded.append(candidate.receipt.generation)
        return result

    def record_native(compiler, ir, destination):
        rendered.append(destination)
        return real_native(compiler, ir, destination)

    monkeypatch.setattr(project_file, "_publish", record_publish)
    monkeypatch.setattr(ManagedVeuszCompiler, "render_panel_pdf", record_native)
    accepted = {}
    button = QtWidgets.QDialogButtonBox.StandardButton
    role = QtCore.Qt.ItemDataRole.UserRole

    def click(control):
        QtTest.QTest.mouseClick(control, QtCore.Qt.MouseButton.LeftButton)

    def schedule(action):
        def guarded():
            modal = app.activeModalWidget()
            try:
                action(modal)
            except Exception as exc:
                errors.append(exc)
                active = app.activeModalWidget()
                if active is not None:
                    active.reject()
                if modal is not None and active is not modal:
                    modal.reject()
        QtCore.QTimer.singleShot(0, guarded)

    def dismiss(dialog, choice):
        click(dialog.findChild(QtWidgets.QDialogButtonBox).button(choice))

    def field(dialog, kind, name):
        return next(widget for widget in dialog.findChildren(kind) if widget.accessibleName() == name)

    def configure(draft):
        assert isinstance(draft, PageDraft)
        assert draft.items.count() == 1 and not draft.crop_panel.isEnabled()
        draft.weights["row_weights"].setText("1.2:0.8")
        draft.weights["column_weights"].setText("1.3:0.7")
        draft.choices.setCurrentIndex(draft.choices.findText("PDF + 300 dpi TIFF + 源数据"))

        def place_image(form):
            assert "Raw microscopy.png" in form.windowTitle()
            field(form, QtWidgets.QLineEdit, "来源 DOI（可留空）").setText("10.1000/test-image")
            assert field(form, QtWidgets.QSpinBox, "起始列").value() == 2
            dismiss(form, button.Ok)

        schedule(place_image)
        click(draft.add_image)
        assert draft.items.count() == 2 and draft.crop_panel.isEnabled()
        accepted["image_id"] = draft.items.currentItem().data(role)

        def specify_crop(form):
            for name, value in zip(("左边", "上边", "右边", "下边"), (0.12, 0.25, 0.88, 0.82), strict=True):
                field(form, QtWidgets.QDoubleSpinBox, name).setValue(value)
            dismiss(form, button.Ok)

        schedule(specify_crop)
        click(draft.crop_panel)

        def place_figure(form):
            figures = field(form, QtWidgets.QComboBox, "原图及修订")
            figures.setCurrentIndex(next(index for index in range(figures.count())
                                         if figures.itemData(index)["plot_id"] == ids["ftir"]))
            field(form, QtWidgets.QSpinBox, "跨列数").setValue(2)
            assert field(form, QtWidgets.QSpinBox, "起始行").value() == 2
            dismiss(form, button.Ok)

        schedule(place_figure)
        click(draft.add_plot)
        assert draft.items.count() == 3 and not draft.crop_panel.isEnabled()
        assert not errors

    def draft_review(draft, decision):
        configure(draft)
        before = archive.read_bytes()
        count = len(rendered)

        def dialog_action(dialog):
            assert isinstance(dialog, _PageReview) and dialog.save.isEnabled()
            preview = field(dialog, QtWidgets.QLabel, "审稿 PDF 实际显示")
            assert preview.pixmap().width() > 900
            approval = dialog.ticket
            preview_path = Path(approval["preview_pdf"])
            assert sha256(preview_path.read_bytes()).hexdigest() == approval["pdf_sha256"]
            assert len(rendered) == count + 2
            assert archive.read_bytes() == before and not out.exists()
            if decision == "cancel":
                dismiss(dialog, button.Cancel)
                return
            if decision == "stale":
                compose({"action": "archive-apply", **common, "expected_project_id": project, "page_id": "paper",
                         "expected_revision": 0,
                         "operations": [{"op": "set_label", "id": "calorimetry", "label": "Independent"}]})
                competitor = archive.read_bytes()
                click(dialog.deliver)
                assert "操作未完成" in dialog.status.text()
                assert archive.read_bytes() == competitor and not out.exists()
                assert len(rendered) == count + 2
                dismiss(dialog, button.Cancel)
                return
            accepted.update(approval)
            source.unlink()  # An accepted preview already binds the actual original bytes.
            destination[0] = occupied
            click(dialog.deliver)
            assert "已保存，尚未交付" in dialog.status.text()
            assert prior.read_text() == "untouched" and list(occupied.iterdir()) == [prior] and not out.exists()
            assert len(recorded) == 2 and len(rendered) == count + 2
            destination[0] = out
            click(dialog.deliver)  # Only retry delivery, not the archive write or the scientific render.
            assert len(recorded) == 2 and len(rendered) == count + 2
            assert out.is_dir(), dialog.status.text()

        schedule(dialog_action)
        click(draft.review)
        if decision != "publish":
            assert draft.items.count() == 3  # Cancellation/refusal leaves the draft open.
            assert not out.exists()
            draft.reject()

    def paper_actions(pages):
        assert isinstance(pages, PaperPages) and pages.page["page_id"] == "paper"
        initial = archive.read_bytes()
        for decision in ("cancel", "stale", "publish"):
            schedule(lambda draft, decision=decision: draft_review(draft, decision))
            click(pages.review_page)
            assert not errors
            if decision == "cancel":
                assert not recorded and archive.read_bytes() == initial
            if decision == "stale":
                assert len(recorded) == 1 and pages.page["revision"] == 0
                click(pages.refresh)
                assert pages.page["revision"] == 1
            if decision == "publish":
                assert len(recorded) == 2 and pages.page["revision"] == 2
                assert "已交付审核版" in pages.status.text()
        pages.pages.setCurrentIndex(pages.pages.findData("thin"))
        frozen = archive.read_bytes()
        native_count = len(rendered)

        def narrow(draft):
            assert isinstance(draft, PageDraft)
            draft.sizes["width_mm"][0].setValue(48)
            draft.sizes["height_mm"][0].setValue(28)
            click(draft.review)
            assert "narrow-ft" in draft.status.text() and "failed native export" in draft.status.text()
            assert archive.read_bytes() == frozen and len(rendered) == native_count
            assert app.activeModalWidget() is draft
            draft.reject()

        schedule(narrow)
        click(pages.review_page)
        assert pages.page["revision"] == thin["revision"] and len(recorded) == 2
        assert archive.read_bytes() == frozen
        pages.accept()

    try:
        # Actual main-window control must not discard an unrelated figure draft.
        w.label.setModified(True)
        before = archive.read_bytes()

        def dirty_page(pages):
            assert isinstance(pages, PaperPages) and pages.page["page_id"] == "paper"
            assert not pages.review_page.isEnabled() and "请先处理当前图的草稿" in pages.review_page.toolTip()
            assert pages.export_page.isEnabled()  # The legacy read/export continues to work.
            click(pages.review_page)
            assert app.activeModalWidget() is pages and archive.read_bytes() == before
            pages.accept()

        schedule(dirty_page)
        click(w.pages_button)
        assert not errors and w.label.isModified() and archive.read_bytes() == before
        w.label.setModified(False)
        schedule(paper_actions)
        click(w.pages_button)
        if errors:
            raise errors[0]
    finally:
        w.close()
        app.processEvents()
    assert len(rendered) == 6 and len(recorded) == 2
    assert sorted(path.name for path in out.iterdir()) == sorted(accepted["files"])
    [pdf_file], [tiff_file], [source_file] = list(out.glob("*.pdf")), list(out.glob("*.tiff")), list(out.glob("*.csv"))
    assert sha256(pdf_file.read_bytes()).hexdigest() == accepted["pdf_sha256"]
    with pymupdf.open(pdf_file) as document:
        page = document[0]
        assert isclose(page.rect.width, 208 * 72 / 25.4, abs_tol=.01)
        assert isclose(page.rect.height, 158 * 72 / 25.4, abs_tol=.01)
        assert len(page.get_drawings()) > 20 and "Heat Flow" in page.get_text() and "Wavenumber" in page.get_text()
        [microscopy] = page.get_images()
        assert microscopy[2:4] == (76, 46)
        with Image.open(BytesIO(document.extract_image(microscopy[0])["image"])) as decoded:
            assert decoded.convert("RGB").tobytes() == (bytes((240, 119, 23)) * 38 + bytes((14, 100, 210)) * 38) * 46
    with Image.open(tiff_file) as raster:
        assert raster.info["dpi"] == (300, 300) and raster.size == (2457, 1867)
    with source_file.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 37 and all(accepted["pdf_sha256"] in row.values() for row in rows)
    assert sum(image_sha in row.values() for row in rows) == 1
    assert all(not path.exists() for path, _ in originals) and not source.exists()
    with ZipFile(archive) as bundle:
        [member] = [name for name in bundle.namelist() if name.endswith("/writes/" + asset_member_name(image_sha))]
        assert bundle.read(member) == raw_image

    # A newly started official CLI and MCP both see the exact approved page and retained artifact proof.
    repo = Path(__file__).resolve().parents[1]
    cli = subprocess.run([str(repo / "skill/scripts/sciplot"), "compose", "archive-inspect", str(archive),
                          "--page", "paper", "--json"], text=True, capture_output=True, timeout=60)
    assert cli.returncode == 0, (cli.stdout, cli.stderr)
    inspected = json.loads(cli.stdout)
    assert inspected["revision"] == 2 and inspected["source_issues"] == []
    assert inspected["layout"]["row_weights"] == [1.2, .8]
    assert inspected["layout"]["column_weights"] == [1.3, .7]
    [photo] = [panel for panel in inspected["panels"] if panel["id"] == accepted["image_id"]]
    assert photo["crop"] == [.12, .25, .88, .82] and photo["source"]["binding"]["sha256"] == image_sha

    async def peer():
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=75) as client:
            lookup = await _call(client, "sciplot_compose", {"request": {
                "action": "archive-confirm", **common, "expected_project_id": project,
                "review_id": accepted["review_id"], "mode": "lookup"}})
            current = await _call(client, "sciplot_compose", {"request": {
                "action": "archive-inspect", **common, "page_id": "paper"}})
            return lookup, current

    lookup, current = anyio.run(peer)
    assert current["revision"] == inspected["revision"] and current["panels"] == inspected["panels"]
    assert lookup["status"] == "already_saved" and lookup["pdf_sha256"] == accepted["pdf_sha256"]
