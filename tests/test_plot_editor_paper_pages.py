"""The Finder editor inspects and updates the same page bindings as command clients."""

import csv
import json
from hashlib import sha256
from importlib.util import find_spec

import pytest


@pytest.mark.comprehensive
def test_editor_reads_ai_pages_rebinds_only_reviewed_panel_and_exports_selected_pdf(tmp_path, monkeypatch, capfd):
    import pymupdf
    from PIL import Image
    from PyQt6 import QtWidgets
    from sciplot_core import plot_editor_pages
    from sciplot_core.cli import main
    from sciplot_core.plot_editor import PlotEditor

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    archive = tmp_path / "Study.sciplot"
    first, other = tmp_path / "first.csv", tmp_path / "second.csv"
    original_inputs = {first: b"Temperature (C),Heat Flow (W/g)\n66,-0.023\n61,0.008\n58,\n53,-0.016\n",
                       other: b"Temperature (C),Heat Flow (W/g)\n40,0.4\n46,-0.1\n55,0.2\n"}

    def cli(*args, expected=0):
        assert main([*map(str, args), "--json"]) == expected
        return json.loads(capfd.readouterr().out)

    for source, contents in original_inputs.items():
        source.write_bytes(contents)
    coordinates = ("--x", "temperature", "--y", "heat_flow")
    left = cli("task", "create", first, *coordinates, "--project-file", archive)["result"]
    right = cli("task", "create", other, *coordinates, "--append-to", archive,
                "--expected-generation", left["generation"])["result"]

    def choose_form(figure, fields):
        for label, widget in fields:
            if isinstance(widget, QtWidgets.QComboBox) and label in {"首张原图", "原图"}:
                widget.setCurrentIndex(next(i for i in range(widget.count())
                    if widget.itemData(i)["plot_id"] == figure))
            if label == "名称":
                widget.setText("Main figure")
        return True

    def outside_page_edit(page_id, panel_id):
        operations = [{"op": "set_label", "id": panel_id, "label": "AI label"}]
        if find_spec("mcp") is None:
            # The editor works without the optional MCP runtime; still exercise its competing CLI writer.
            return cli("compose", "archive-apply", archive, "--page", page_id,
                       "--expected-revision", 2, "--operations", json.dumps(operations))
        import anyio
        from test_mcp_stdio import Client, _call, _parameters

        async def edit():
            async with Client(_parameters(), read_timeout_seconds=60) as client:
                return await _call(client, "sciplot_compose", {"request": {
                    "action": "archive-apply", "project_file": str(archive), "page_id": page_id,
                    "expected_project_id": left["project_id"], "expected_revision": 2,
                    "operations": operations}})
        return anyio.run(edit)

    window = PlotEditor(archive, socket_path=None, timeout=2)
    try:
        window.figures.setCurrentIndex(window.figures.findData(right["plot_id"]))
        assert window.figure_id == right["plot_id"], window.status.text()
        native = window.viewer
        window.label.setText("unfinished local draft")
        window.label.setModified(True)
        visited = []

        def visit(dialog):
            visited.append(dialog)
            before = archive.read_bytes()
            assert dialog.page is None and dialog.new_page.isEnabled()
            monkeypatch.setattr(dialog, "_entry_form", lambda *_: False)
            dialog.new_page.click()
            assert archive.read_bytes() == before and dialog.page is None
            monkeypatch.setattr(dialog, "_entry_form", lambda _, fields: choose_form(left["plot_id"], fields))
            dialog.new_page.click()
            page_id = dialog.page["page_id"]
            assert dialog.page["revision"] == 0 and dialog.page["name"] == "Main figure"
            left_panel = dialog.page["panels"][0]["id"]
            monkeypatch.setattr(dialog, "_entry_form", lambda _, fields: choose_form(right["plot_id"], fields))
            dialog.add_figure.click()
            assert dialog.page["revision"] == 1 and not dialog.add_figure.isEnabled()
            right_panel = next(p["id"] for p in dialog.page["panels"] if p["id"] != left_panel)
            dialog.grid.setCurrentCell(0, 0)
            monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", lambda *_a, **_kw: ("", False))
            before = archive.read_bytes()
            dialog.move_panel.click()
            assert archive.read_bytes() == before
            monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", lambda *a, **_kw: (a[3][0], True))
            dialog.move_panel.click()
            assert dialog.page["revision"] == 2
            layout = cli("compose", "archive-inspect", archive, "--page", page_id)
            assert [(p["id"], p["column"], p["source"]["binding"]["plot_id"]) for p in layout["panels"]] == [
                (left_panel, 1, left["plot_id"]), (right_panel, 0, right["plot_id"])]
            assert outside_page_edit(page_id, right_panel)["revision"] == 3
            # Older GUI view rejects its 2→3 conflict instead of writing over the AI.
            saved = archive.read_bytes()
            dialog.grid.setCurrentCell(0, 1)
            dialog.move_panel.click()
            assert dialog.page is None and archive.read_bytes() == saved
            dialog.refresh.click()
            assert dialog.page["revision"] == 3 and dialog.grid.item(0, 0).text().startswith("AI label")
            photo = tmp_path / "specimen.png"
            Image.new("RGB", (60, 40), "tomato").save(photo)
            operations = [
                {"op": "create_page", "name": "Supporting", "rows": 1, "columns": 1, "width_mm": 122, "height_mm": 74},
                {"op": "add_asset", "id": "panel-1", "row": 0, "column": 0,
                 "source": {"kind": "archive_asset_import", "binding":
                            {"path": str(photo), "expected_sha256": sha256(photo.read_bytes()).hexdigest()}}}]
            cli("compose", "archive-apply", archive, "--page", "si", "--operations", json.dumps(operations))

            current = cli("plot", "open", archive, "--figure", left["plot_id"], "--direct")
            patch = tmp_path / "axis-edit.json"
            patch.write_text(json.dumps({"mode": "apply", "plot_id": left["plot_id"], "base_revision": current["revision"],
                                         "idempotency_key": "layout-source", "property": "axis.label",
                                         "target_id": "axis:x", "value": "Corrected temperature"}))
            changed = cli("plot", "intent", archive, "--request", patch, "--direct")
            assert changed["scientific_hash"] == current["scientific_hash"]
            saved = archive.read_bytes()
            dialog.refresh.click()
            dialog.grid.setCurrentCell(0, 1)
            assert dialog.update_panel.isEnabled() and not dialog.export_page.isEnabled()
            assert "图形样式已变" in dialog.grid.item(0, 1).text()
            monkeypatch.setattr(plot_editor_pages, "confirm", lambda *_: False)
            dialog.update_panel.click()
            assert saved == archive.read_bytes()
            monkeypatch.setattr(plot_editor_pages, "confirm", lambda *_: True)
            dialog.update_panel.click()
            assert dialog.page["revision"] == 4 and dialog.export_page.isEnabled()
            assert {p["source"]["binding"]["plot_id"]: p["source"]["binding"]["revision"] for p in dialog.page["panels"]} == {
                left["plot_id"]: changed["revision"], right["plot_id"]: right["revision"]}
            assert cli("compose", "archive-inspect", archive, "--page", "si")["revision"] == 0
            saved = archive.read_bytes()
            target = tmp_path / "release"
            monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(target), ""))
            dialog.export_source.click()
            assert archive.read_bytes() == saved
            with (target / "Source Data.csv").open(newline="", encoding="utf-8") as data:
                rows = list(csv.DictReader(data))
            digest = sha256((target / "Figure.pdf").read_bytes()).hexdigest()
            assert {(r["page_id"], r["page_revision"], r["pdf_sha256"]) for r in rows} == {(page_id, "4", digest)}
            ys = {key: [r["raw_value"] for r in rows if r["quantity"] == "y" and r["plot_id"] == key]
                  for key in (left["plot_id"], right["plot_id"])}
            assert ys == {left["plot_id"]: ["-0.023", "0.008", "", "-0.016"],
                          right["plot_id"]: ["0.4", "-0.1", "0.2"]}
            with pymupdf.open(target / "Figure.pdf") as pdf:
                assert len(pdf) == 1 and pdf[0].get_drawings() and not pdf[0].get_images()
                assert pdf[0].rect.width == pytest.approx(235 * 72 / 25.4, abs=.01)
            dialog.grid.setCurrentCell(0, 1)
            dialog.export_source.click()
            assert dialog.page["revision"] == 4 and dialog.grid.selectedItems()[0].column() == 1
            assert archive.read_bytes() == saved and sha256((target / "Figure.pdf").read_bytes()).hexdigest() == digest

            dialog.pages.setCurrentIndex(dialog.pages.findData("si"))
            target = tmp_path / "chosen-page.pdf"
            dialog.export_page.click()
            with pymupdf.open(target) as pdf:
                assert len(pdf) == 1 and pdf[0].get_images()
                assert pdf[0].rect.width == pytest.approx(122 * 72 / 25.4, abs=.01)
            exported = target.read_bytes()
            dialog.export_page.click()
            assert target.read_bytes() == exported and dialog.page["page_id"] == "si"
            assert archive.read_bytes() == saved
            dialog.back.click()

        errors = []

        def exercise(dialog):
            # Qt's signal boundary aborts on an escaping test assertion.
            try:
                visit(dialog)
            except Exception as exc:
                errors.append(exc)

        monkeypatch.setattr(plot_editor_pages.PaperPages, "exec", exercise)
        window.pages_button.click()
        if errors:
            raise errors[0]
        assert len(visited) == 1
        assert window.figure_id == right["plot_id"] and window.viewer is native
        assert window.label.text() == "unfinished local draft"
        assert {source: source.read_bytes() for source in original_inputs} == original_inputs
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


@pytest.mark.comprehensive
def test_editor_pins_reviewed_figure_content_and_keeps_invalid_move_selection(tmp_path, monkeypatch, capsys):
    from shutil import copyfile

    from PyQt6 import QtWidgets
    from sciplot_core import plot_editor_pages
    from sciplot_core.cli import main
    from sciplot_core.panel_assembly.service import compose

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    source = tmp_path / "source.csv"
    source.write_text("Time,Stress\ns,Pa\n0,0.1\n1,0.2\n")
    archive, other = tmp_path / "Study.sciplot", tmp_path / "Divergent.sciplot"

    def cli(*args):
        assert main([*map(str, args), "--json"]) == 0
        return json.loads(capsys.readouterr().out)

    saved = cli("task", "create", source, "--x", "time", "--y", "stress", "--project-file", archive)["result"]
    project_id, plot_id = saved["project_id"], saved["plot_id"]

    def compose_here(action, **fields):
        return compose({"action": action, "project_file": str(archive), **fields})

    fixed_grid = {"op": "create_page", "name": "Main", "rows": 2, "columns": 2, "width_mm": 235, "height_mm": 100}
    compose_here("archive-apply", page_id="paper", expected_revision=None, operations=[
        fixed_grid, {"op": "add_figure", "id": "A", "row": 0, "column": 0, "column_span": 2, "plot_id": plot_id}])
    parent = QtWidgets.QWidget()
    dialog = plot_editor_pages.PaperPages(parent, archive, project_id)
    try:
        before = archive.read_bytes()
        dialog.grid.setCurrentCell(0, 0)
        monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", lambda *_a, **_kw: ("第 2 行，第 2 列", True))
        dialog._move()
        assert "目标位置放不下面板" in dialog.status.text()
        assert dialog.page["revision"] == 0 and dialog.grid.selectedItems()[0].column() == 0
        assert archive.read_bytes() == before
        monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", lambda *_a, **_kw: ("第 2 行，第 1 列", True))
        dialog._move()
        assert dialog.page["revision"] == 1 and dialog.page["panels"][0]["row"] == 1

        copyfile(archive, other)

        def change_label(file, label, key):
            request = tmp_path / f"{key}.json"
            request.write_text(json.dumps({"mode": "apply", "plot_id": plot_id, "base_revision": 0,
                                          "idempotency_key": key, "property": "axis.label",
                                          "target_id": "axis:x", "value": label}))
            return cli("plot", "intent", file, "--request", request, "--direct")

        original = change_label(archive, "Reviewed time", "reviewed")
        divergent = change_label(other, "Unreviewed time", "unreviewed")
        assert original["revision"] == divergent["revision"] == 1
        assert original["scientific_hash"] == divergent["scientific_hash"]
        assert original["presentation_hash"] != divergent["presentation_hash"]
        original_bytes, divergent_bytes = archive.read_bytes(), other.read_bytes()
        dialog.reload()

        def switch_archive(*_):
            swap = tmp_path / "swap.sciplot"
            swap.write_bytes(divergent_bytes)
            swap.replace(archive)
            return True

        monkeypatch.setattr(dialog, "_entry_form", switch_archive)
        dialog._add()
        assert archive.read_bytes() == divergent_bytes and dialog.page is None
        assert compose_here("archive-inspect", page_id="paper")["revision"] == 1

        archive.write_bytes(original_bytes)
        dialog.reload()
        dialog.grid.setCurrentCell(1, 0)
        monkeypatch.setattr(plot_editor_pages, "confirm", switch_archive)
        dialog._rebind()
        assert archive.read_bytes() == divergent_bytes and dialog.page is None
        assert compose_here("archive-inspect", page_id="paper")["panels"][0]["source"]["binding"]["revision"] == 0

        # Content observations are not a whole-archive generation fence:
        # an unrelated page's legitimate creation does not revoke the confirmed plot selection.
        archive.write_bytes(original_bytes)
        dialog.reload()
        dialog.grid.setCurrentCell(1, 0)

        def create_unrelated_page(*_):
            compose_here("archive-apply", page_id="other", expected_revision=None, operations=[
                {**fixed_grid, "name": "Supporting"}])
            return True

        monkeypatch.setattr(plot_editor_pages, "confirm", create_unrelated_page)
        dialog._rebind()
        bound = dialog.page["panels"][0]["source"]["binding"]
        assert dialog.page["revision"] == 2 and bound["presentation_hash"] == original["presentation_hash"]
        assert compose_here("archive-inspect", page_id="other")["revision"] == 0
    finally:
        dialog.close()
        parent.close()
        app.processEvents()
