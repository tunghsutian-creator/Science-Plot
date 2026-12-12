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
    from PyQt6 import QtCore, QtTest, QtWidgets
    from sciplot_core import plot_editor_pages
    from sciplot_core.panel_assembly import archive_render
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
            monkeypatch.setattr(dialog, "_entry_form", plot_editor_pages.PaperPages._entry_form.__get__(dialog))
            renders = []
            render = archive_render.render_archive_page

            def count_render(*args, **kwargs):
                result = render(*args, **kwargs)
                renders.append(args[1]["revision"])
                return result

            monkeypatch.setattr(archive_render, "render_archive_page", count_render)

            def deliver(formats, *, accept=True, meanwhile=None):
                errors = []

                def choose():
                    modal = app.activeModalWidget()
                    try:
                        [box] = modal.findChildren(QtWidgets.QComboBox)
                        assert box.findData("source_data") == -1
                        box.setCurrentIndex(box.findData(",".join(formats)))
                        assert box.currentIndex() >= 0
                        if meanwhile is not None:
                            meanwhile()
                        buttons = modal.findChild(QtWidgets.QDialogButtonBox)
                        option = buttons.StandardButton.Save if accept else buttons.StandardButton.Cancel
                        QtTest.QTest.mouseClick(buttons.button(option), QtCore.Qt.MouseButton.LeftButton)
                    except Exception as exc:
                        errors.append(exc)
                        modal.reject()

                QtCore.QTimer.singleShot(0, choose)
                dialog.export_page.click()
                assert not errors, errors

            triple = ("pdf", "tiff_300", "source_data")
            deliver(triple, accept=False)
            assert not target.exists() and not renders and archive.read_bytes() == saved
            deliver(triple)
            assert renders == [4]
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
                pixels = pdf[0].get_pixmap(dpi=300, alpha=False, colorspace=pymupdf.csRGB)
                assert "Corrected temperature" in pdf[0].get_text()
            with Image.open(target / "Figure_300dpi.tiff") as image:
                assert image.tag_v2[282] == image.tag_v2[283] == 300 and image.tag_v2[296] == 2
                assert image.size == (pixels.width, pixels.height) and image.tobytes() == pixels.samples
            dialog.grid.setCurrentCell(0, 1)
            deliver(triple)
            assert renders == [4]
            assert dialog.page["revision"] == 4 and dialog.grid.selectedItems()[0].column() == 1
            assert archive.read_bytes() == saved and sha256((target / "Figure.pdf").read_bytes()).hexdigest() == digest

            target = tmp_path / "only-tiff"
            deliver(("tiff_300",))
            assert [file.name for file in target.iterdir()] == ["Figure_300dpi.tiff"] and renders == [4, 4]
            with Image.open(target / "Figure_300dpi.tiff") as image:
                assert image.tobytes() == pixels.samples

            target = tmp_path / "stale-should-not-publish"
            def intervene():
                operations = [{"op": "set_label", "id": left_panel, "label": "Concurrent edit"}]
                cli("compose", "archive-apply", archive, "--page", page_id,
                    "--expected-revision", 4, "--operations", json.dumps(operations))

            deliver(triple, meanwhile=intervene)
            assert not target.exists() and renders == [4, 4]
            assert dialog.page["page_id"] == page_id and dialog.page["revision"] == 5
            assert "未导出" in dialog.status.text() and dialog.export_page.isEnabled()
            saved = archive.read_bytes()
            dialog.pages.setCurrentIndex(dialog.pages.findData("si"))
            target = tmp_path / "chosen-page.pdf"
            deliver(("pdf",))
            with pymupdf.open(target) as pdf:
                assert len(pdf) == 1 and pdf[0].get_images()
                assert pdf[0].rect.width == pytest.approx(122 * 72 / 25.4, abs=.01)
            exported = target.read_bytes()
            deliver(("pdf",))
            assert target.read_bytes() == exported and dialog.page["page_id"] == "si"
            assert archive.read_bytes() == saved and renders == [4, 4, 0]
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
    from contextlib import contextmanager
    from PIL import Image
    from PyQt6 import QtWidgets
    from sciplot_core.panel_assembly import archive as page_store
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
    compose({"action": "archive-apply", "project_file": str(archive), "page_id": "changes",
             "expected_revision": None, "operations": [
                 {"op": "create_page", "name": "Second page", "rows": 1, "columns": 1,
                  "width_mm": 95, "height_mm": 50}]})
    opens = []
    real_open = page_store.project_file_read_session

    @contextmanager
    def observed(path, *, logical=False):
        with real_open(path, logical=logical) as session:
            opens.append(session.opened_generation)
            yield session

    monkeypatch.setattr(page_store, "project_file_read_session", observed)
    window = PlotEditor(archive, socket_path=None, timeout=2)
    try:
        assert window.pages_button.isEnabled() and window.viewer is None
        assert not window.review.isEnabled()
        opens.clear()  # count page workspace, not the already-open project window
        dialog = PaperPages(window, archive, window.archive_project_id)
        assert len(opens) == 1 and dialog.pages.count() == 2
        dialog.pages.setCurrentIndex(dialog.pages.findData("si"))
        assert len(opens) == 2
        assert dialog.grid.columnSpan(0, 0) == 2
        assert "image/png" in dialog.grid.item(0, 0).text()
        compose({"action": "archive-apply", "project_file": str(archive), "page_id": "new",
                 "expected_revision": None, "operations": [
                     {"op": "create_page", "name": "Other client's third page", "rows": 1, "columns": 1,
                      "width_mm": 95, "height_mm": 50}]})
        opens.clear()
        dialog.pages.setCurrentIndex(dialog.pages.findData("changes"))
        assert opens == [dialog._page_generation] and dialog.pages.count() == 3
        assert dialog.page["page_id"] == "changes" and "Other client's third page" in dialog.pages.itemText(
            dialog.pages.findData("new"))
        dialog.pages.setCurrentIndex(dialog.pages.findData("si"))
        newer = replacement.read_bytes()
        replacement.replace(archive)
        output = tmp_path / "wrong.pdf"
        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(output), ""))
        monkeypatch.setattr(dialog, "_entry_form", lambda *_: True)  # PDF default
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


@pytest.mark.comprehensive
def test_editor_reviews_two_panel_bindings_in_one_archived_page_revision(tmp_path, monkeypatch):
    from contextlib import closing

    from PyQt6 import QtCore, QtTest, QtWidgets
    from sciplot_core import plot_editor_pages
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_commands import PreparedSource
    from sciplot_core.project_lifecycle import project_file, project_file_managed_group
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session, saved_project_file_entries
    from test_project_file_add_series import _replacement_request
    from test_project_file_append import _ordinary_request

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    archive = tmp_path / "Reviewed Study.sciplot"
    raw, requests, sources = {}, {}, []
    for i in range(12):
        key, path = f"Figure{i:02}", tmp_path / f"original-{i:02}.csv"
        values = "".join(f"{40+j},{i+j/1000}\n" for j in range(12))
        contents = f"Temperature,Heat Flow\nC,W/g\nSample Z,Sample Z\n{values}".encode()
        path.write_bytes(contents)
        raw[path] = contents
        request = requests[key] = _ordinary_request(path)
        aliases = tuple(row["source_id"] for row in request["data_binding"]["data_sources"])
        sources.append(PreparedSource(f"{i:032x}", str(path), sha256(contents).hexdigest(), contents, aliases))

    created = project_file_managed_group.project_file_create_managed_group(
        archive, idempotency_key="ordinary-twelve", request_identity={"raw": [source.version for source in sources]},
        figure_ids=tuple(requests), prepare=lambda: (requests, tuple(sources)), capabilities=COMPATIBILITY_CAPABILITIES)
    by_figure = {item["figure_id"]: item["plot_id"] for item in created["figures"]}

    def command(action, **fields):
        return compose({"action": action, "project_file": str(archive), **fields})

    grid = {"op": "create_page", "rows": 2, "columns": 2, "width_mm": 235, "height_mm": 150}
    before = command("archive-apply", page_id="paper", expected_revision=None, operations=[
        {**grid, "name": "Paper"},
        *[{"op": "add_figure", "id": name, "plot_id": by_figure[f"Figure{i:02}"], "row": i // 2, "column": i % 2}
          for i, name in enumerate("ABCD")]])
    command("archive-apply", page_id="support", expected_revision=None, operations=[
        {**grid, "name": "Support"},
        {"op": "add_figure", "id": "also-A", "plot_id": by_figure["Figure00"], "row": 0, "column": 0}])
    sibling = command("archive-inspect", page_id="support")

    def change_title(plot, revision, key):
        with closing(PlotService()) as service:
            return service.intent(archive, {"mode": "apply", "plot_id": plot, "base_revision": revision,
                "idempotency_key": key, "property": "axis.label", "target_id": "axis:x", "value": f"Title {key}"})

    a = change_title(by_figure["Figure00"], 0, "A")
    change_title(by_figure["Figure01"], 0, "B")
    correction = tmp_path / "corrected.csv"
    corrected_values = "".join(f"{40+j},{204+j*3}\n" for j in range(12))
    corrected = f"Temperature,Heat Flow\nC,W/g\nSample Z,Sample Z\n{corrected_values}".encode()
    correction.write_bytes(corrected)
    raw[correction] = corrected
    with closing(PlotService()) as service:
        opened = service.open(archive, by_figure["Figure02"])
        planned = service.add_series_project_file(archive, _replacement_request(opened, correction), replace=True)
        scientific = service.add_series_project_file(archive, planned["apply_request"], replace=True)

    def observation():
        with project_file_read_session(archive) as session:
            snapshot = session.store.snapshot()
            assert len(saved_project_file_entries(session)) == 12
            return session.opened_generation, snapshot["sources"]

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    parent = QtWidgets.QWidget()
    dialog = plot_editor_pages.PaperPages(parent, archive, before["project_id"])
    dialog.show()
    seen_states, failures, published = [], [], []
    real_publish = project_file._publish

    def record_publish(path, staged, candidate, baseline, **kwargs):
        result = real_publish(path, staged, candidate, baseline, **kwargs)
        if path == archive:
            published.append(candidate.receipt.generation)
        return result

    monkeypatch.setattr(project_file, "_publish", record_publish)

    def review(accept, side_effect=None):
        def select_and_close():
            modal = app.activeModalWidget()
            try:
                choices = modal.findChild(QtWidgets.QListWidget)
                states = {item.text().split(" · ")[0]: item.checkState() for item in
                          (choices.item(i) for i in range(choices.count()))}
                seen_states.append(states)
                assert states == {"A": QtCore.Qt.CheckState.Checked, "B": QtCore.Qt.CheckState.Checked,
                                  "C": QtCore.Qt.CheckState.Unchecked}
                assert any("C ·" in choices.item(i).text() and "科研数据或定义已变" in choices.item(i).text()
                           for i in range(choices.count()))
                if side_effect:
                    side_effect()
                buttons = modal.findChild(QtWidgets.QDialogButtonBox)
                button = QtWidgets.QDialogButtonBox.StandardButton.Save if accept else QtWidgets.QDialogButtonBox.StandardButton.Cancel
                QtTest.QTest.mouseClick(buttons.button(button), QtCore.Qt.MouseButton.LeftButton)
            except Exception as exc:
                failures.append(exc)
                modal.reject()
        QtCore.QTimer.singleShot(0, select_and_close)
        QtTest.QTest.mouseClick(dialog.update_sources, QtCore.Qt.MouseButton.LeftButton)
        if failures:
            raise failures.pop()

    try:
        untouched = archive.read_bytes()
        cancelled_generation, retained_sources = observation()
        assert dialog.update_sources.isEnabled() and not dialog.export_page.isEnabled()
        review(False)
        assert archive.read_bytes() == untouched and not published
        assert observation() == (cancelled_generation, retained_sources)

        def change_b_while_open():
            nonlocal latest, b
            b = change_title(by_figure["Figure01"], 1, "later-B")
            latest = archive.read_bytes()

        latest, b = None, None
        review(True, change_b_while_open)
        assert len(published) == 1 and archive.read_bytes() == latest
        assert command("archive-inspect", page_id="paper")["revision"] == 0
        dialog.reload()
        fresh_generation, _ = observation()
        published.clear()
        review(True)
        final_generation, final_sources = observation()
        assert len(seen_states) == 3 and published == [final_generation] and final_generation != fresh_generation
        assert final_sources == retained_sources
        assert archive.read_bytes() != latest and {p: p.read_bytes() for p in raw} == raw
        page = dialog.page
        assert page["revision"] == 1
        now = {panel["id"]: panel for panel in page["panels"]}
        prior = {panel["id"]: panel for panel in before["panels"]}
        assert now["C"] == prior["C"] and now["D"] == prior["D"]
        for panel_id, saved in (("A", a), ("B", b)):
            binding = now[panel_id]["source"]["binding"]
            assert [binding[k] for k in ("revision", "presentation_hash")] == [saved[k] for k in ("revision", "presentation_hash")]
        [issue] = page["source_issues"]
        assert issue["panel_id"] == "C" and issue["current_source"]["scientific_hash"] == scientific["scientific_hash"]
        assert not dialog.update_sources.isEnabled() and not dialog.export_page.isEnabled()
        other = command("archive-inspect", page_id="support")
        assert other["revision"] == sibling["revision"] and other["panels"] == sibling["panels"]

        # The individual route still permits explicit review of a scientific change.
        dialog.grid.setCurrentCell(1, 0)
        approved = []
        monkeypatch.setattr(plot_editor_pages, "confirm", lambda _w, _title, detail: approved.append(detail) or True)
        dialog.update_panel.click()
        assert "科研数据或定义已变" in approved[0]
        assert dialog.page["revision"] == 2 and dialog.export_page.isEnabled()
    finally:
        dialog.close()
        parent.close()
        app.processEvents()
