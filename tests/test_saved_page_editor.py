"""R22: the actual native editor and independent CLI/Daily agree on one sealed page."""

from base64 import b64decode
import csv
from contextlib import closing
from hashlib import sha256
import sys

import pytest

from test_panel_assembly_archive_review import _review, manuscript  # noqa: F401, F811


@pytest.mark.comprehensive
def test_saved_page_qt_fork_then_exact_preview_and_delivery(manuscript, tmp_path, monkeypatch):  # noqa: F811
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    import pymupdf
    from PyQt6 import QtCore, QtGui, QtTest, QtWidgets
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_editor import _run

    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.plot_editor_page_review import _PageReview
    from sciplot_core.plot_editor_pages import PaperPages
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_lifecycle.project_file import ProjectFileSession

    archive, seed, photo, source_hash = manuscript
    project_id = seed["project_id"]
    draft = _review(archive, seed, photo, width=225, height=105)
    creation = draft["edit"]["operations"]
    creation[0].update(column_weights=[1.2, 0.8])
    creation.append({"op": "set_crop", "id": "photo", "crop": [0.12, 0.24, 0.89, 0.8]})
    original = compose(draft["edit"] | {"project_file": str(archive), "expected_project_id": project_id})
    photo.unlink()
    archive = archive.rename(tmp_path / "Moved manuscript.sciplot")

    common = {"project_file": str(archive), "expected_project_id": project_id}
    page_id = original["page_id"]
    before = archive.read_bytes(), archive.stat().st_ino
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    parent = QtWidgets.QWidget()
    editor = PaperPages(parent, archive, project_id)
    editor.show()
    actions = editor.saved_actions
    failures, commits = [], []
    real_save = ProjectFileSession.save

    def save(session, **fields):
        result = real_save(session, **fields)
        if session.path == archive:
            commits.append(session.opened_generation)
        return result

    monkeypatch.setattr(ProjectFileSession, "save", save)

    def click(widget):
        QtTest.QTest.mouseClick(widget, QtCore.Qt.MouseButton.LeftButton)

    def finish_review(approve):
        def finish():
            active = app.activeModalWidget()
            try:
                assert isinstance(active, _PageReview)
                assert active.ticket["forked_from"]["page_id"] == page_id
                assert active.ticket["forked_from"]["revision"] == original["revision"]
                assert "review_id" in active.ticket
                if approve:
                    click(active.save)
                else:
                    active.reject()
                if app.activeModalWidget() is active:
                    pytest.fail(active.status.text())
            except BaseException as exc:
                failures.append(exc)
                if active:
                    active.reject()
        QtCore.QTimer.singleShot(0, finish)

    def name_copy(_title, fields):
        fields[0][1].setText("Revision response")
        return True

    try:
        assert editor.page["page_id"] == page_id and not actions.saved.isChecked()
        click(actions.preview)
        assert actions.view.currentIndex() == 1 and not actions.image.pixmap().isNull(), editor.status.text()
        assert "使用当前匹配来源" in editor.status.text()
        first_image = actions.image.pixmap().toImage()
        assert (archive.read_bytes(), archive.stat().st_ino) == before and not commits
        click(actions.preview)
        assert actions.view.currentIndex() == 0

        monkeypatch.setattr(editor, "_entry_form", name_copy)
        finish_review(False)
        click(actions.fork)
        assert not failures, failures
        assert (archive.read_bytes(), archive.stat().st_ino) == before and not commits
        finish_review(True)
        click(actions.fork)
        assert not failures, failures
        copy = editor.page
        assert copy["name"] == "Revision response" and copy["page_id"] != page_id
        assert copy["revision"] == 0 and copy["layout"] == original["layout"]
        assert copy["panels"] == original["panels"] and len(commits) == 1
        preserved = compose({"action": "archive-inspect", "page_id": page_id, "project_file": str(archive)})
        assert preserved["project_id"] == project_id and preserved["panels"] == original["panels"]

        with closing(PlotService()) as service:
            latest = service.intent(archive, {"mode": "apply", "plot_id": seed["plot_id"], "base_revision": 0,
                "idempotency_key": "new-current-axis-title", "property": "axis.label", "target_id": "axis:x",
                "value": "Revised wavenumber axis"})
        assert latest["revision"] == 1
        editor.reload(selected=page_id)
        assert not actions.saved.isChecked() and not actions.preview.isEnabled() and not actions.export.isEnabled()
        stale = archive.read_bytes(), archive.stat().st_ino
        assert actions.saved.isEnabled(), editor.page["source_issues"]
        QtTest.QTest.mouseClick(actions.saved, QtCore.Qt.MouseButton.LeftButton,
                               pos=QtCore.QPoint(8, actions.saved.height() // 2))
        assert actions.saved.isChecked()
        assert actions.preview.isEnabled() and actions.export.isEnabled()
        click(actions.preview)
        assert actions.view.currentIndex() == 1 and not actions.image.pixmap().isNull(), editor.status.text()
        assert "按版面保存的原图修订" in editor.status.text() and "未修改项目" in editor.status.text()
        assert first_image == actions.image.pixmap().toImage()
        assert (archive.read_bytes(), archive.stat().st_ino) == stale and len(commits) == 2

        def choose_source_data(_title, fields):
            selector = fields[0][1]
            selector.setCurrentIndex(selector.findData("pdf,source_data"))
            return True

        output = tmp_path / "Direct archived page"
        monkeypatch.setattr(editor, "_entry_form", choose_source_data)
        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_args, **_kw: (str(output), ""))
        click(actions.export)
        assert "按版面保存的原图修订" in editor.status.text() and "已导出" in editor.status.text(), editor.status.text()
        assert sorted(path.name for path in output.iterdir()) == ["Figure.pdf", "Source Data.csv"]
        with pymupdf.open(output / "Figure.pdf") as pdf:
            page = pdf[0]
            assert len(page.get_images()) == 1 and page.get_drawings()
            old_text = page.get_text()
            assert "Wavenumber" in old_text and "Revised wavenumber axis" not in old_text
        with (output / "Source Data.csv").open(newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert {row["pdf_sha256"] for row in rows} == {sha256((output / "Figure.pdf").read_bytes()).hexdigest()}
        assert {row["source_sha256"] for row in rows if row["record"] == "coordinate"} == {source_hash}
        assert [float(row["raw_value"]) for row in rows if row["record"] == "coordinate"
                and row["quantity"] == "x"] == [1500, 400, 1000]

        generation = editor._page_generation
        cli, _ = _run("compose", "archive-preview", archive, "--page", page_id, "--project-id", project_id,
                      "--expected-generation", generation, "--expected-revision", original["revision"],
                      "--source-policy", "exact_saved_bindings")
        request = common | {"action": "archive-preview", "page_id": page_id, "expected_generation": generation,
                            "expected_revision": original["revision"], "source_policy": "exact_saved_bindings"}

        async def independent():
            async with Client(stdio_client(_parameters(cli=True, profile="daily"), errlog=sys.__stderr__),
                              read_timeout_seconds=75) as client:
                seen = await _call(client, "sciplot_compose", {"request": request})
                proof = await client.read_resource(seen["preview_resource"])
                [resource] = proof.contents
                assert resource.mime_type == "image/png"
                assert sha256(b64decode(resource.blob, validate=True)).hexdigest() == seen["preview"]["sha256"]
                return seen

        daily = anyio.run(independent)
        for key in ("kind", "page_id", "revision", "generation", "source_policy", "layout", "panels", "project_id"):
            assert cli[key] == daily[key], key
        assert cli["preview"]["sha256"] == daily["preview"]["sha256"]
        actual = QtGui.QPixmap(cli["preview"]["path"])
        assert not actual.isNull() and actions.image.pixmap().toImage() == actual.toImage()
        assert not {"review_id", "apply_request"}.intersection(cli)
        assert (archive.read_bytes(), archive.stat().st_ino) == stale and len(commits) == 2

        # A real competing write after the Qt selection must not publish old authority implicitly.
        compose(common | {"action": "archive-apply", "page_id": copy["page_id"], "expected_revision": 0,
                          "operations": [{"op": "set_label", "id": copy["panels"][0]["id"], "label": "Other page edit"}]})
        after_competitor = archive.read_bytes(), archive.stat().st_ino
        blocked = tmp_path / "Do not install a stale selection"
        monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_args, **_kw: (str(blocked), ""))
        click(actions.export)
        assert not blocked.exists() and "未导出" in editor.status.text()
        assert (archive.read_bytes(), archive.stat().st_ino) == after_competitor and len(commits) == 3
    finally:
        editor.close()
        parent.close()
        app.processEvents()
