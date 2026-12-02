"""Copy one stored page through real Qt or CLI/Daily and reopen it without the source archive."""

import json
from pathlib import Path
import sys

import pytest
from test_panel_assembly_archive_review import _review, manuscript  # noqa: F401


@pytest.mark.comprehensive
def test_saved_page_editable_copy_uses_existing_qt_and_daily_save_as(manuscript, tmp_path, monkeypatch):  # noqa: F811
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from PyQt6 import QtCore, QtTest, QtWidgets
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_editor import _run

    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.plot_editor_pages import PaperPages
    from sciplot_core.project_lifecycle.project_file_summary import project_file_summary

    source, seed, photo, original_sha = manuscript
    photo_sha = file_sha256(photo)
    project_id, plot_id = seed["project_id"], seed["plot_id"]
    path = {"project_file": str(source)}
    crop = [0.13, 0.24, 0.89, 0.8]
    draft = _review(source, seed, photo, width=225, height=105)
    creation = draft["edit"]["operations"]
    creation[0].update(column_weights=[1.2, .8])
    creation.append({"op": "set_crop", "id": "photo", "crop": crop})
    main = compose(draft["edit"] | path)
    compose(path | {"action": "archive-apply", "page_id": "sibling", "expected_revision": None, "operations": [
        {**creation[0], "name": "Unselected sibling"}, {**creation[1], "id": "other-panel"}]})
    latest, _ = _run("plot", "intent", source, "--direct", "--request",
                     _json(tmp_path, "title", {"mode": "apply", "plot_id": plot_id, "base_revision": 0,
                       "idempotency_key": "change-current-title", "property": "axis.label",
                       "target_id": "axis:x", "value": "New source headline"}))
    assert latest["revision"] == 1
    photo.unlink()
    source = source.rename(tmp_path / "Moved source.sciplot")
    before = source.read_bytes(), source.stat().st_ino
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    parent = QtWidgets.QWidget()
    dialog = PaperPages(parent, source, project_id)
    dialog.show()
    actions = dialog.saved_actions
    destination = tmp_path / "An editable proof.sciplot"

    def choose(*_args, **_kwargs):
        return str(destination), ""

    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", choose)
    button = QtCore.Qt.MouseButton.LeftButton
    failed, notices = [], []

    def review(approve):
        def choose_approval():
            try:
                modal = app.activeModalWidget()
                assert modal.windowTitle() == "确认复制完整原始文件和所选内容"
                disclosure = "\n".join(label.text() for label in modal.findChildren(QtWidgets.QLabel))
                notices.append(disclosure)
                assert not destination.exists()
                for label in (main["name"], "版面保存的原图修订", original_sha, photo_sha, "隐藏工作表",
                              "画面外内容", "不做脱敏"):
                    assert label in disclosure
                assert "Unselected sibling" not in disclosure
                target = QtWidgets.QDialogButtonBox.StandardButton.Save if approve else QtWidgets.QDialogButtonBox.StandardButton.Cancel
                QtTest.QTest.mouseClick(modal.findChild(QtWidgets.QDialogButtonBox).button(target), button)
            except Exception as exc:
                failed.append(exc)
                if app.activeModalWidget():
                    app.activeModalWidget().reject()

        QtCore.QTimer.singleShot(0, choose_approval)

    try:
        assert dialog.page["page_id"] == main["page_id"]
        assert not actions.copy_project.isEnabled() and not actions.saved.isChecked()
        QtTest.QTest.mouseClick(actions.saved, button, pos=QtCore.QPoint(8, actions.saved.height() // 2))
        assert actions.copy_project.isEnabled() and actions.saved.isChecked()
        review(approve=False)
        QtTest.QTest.mouseClick(actions.copy_project, button)
        assert not failed and not destination.exists(), failed
        assert (source.read_bytes(), source.stat().st_ino) == before
        review(approve=True)
        QtTest.QTest.mouseClick(actions.copy_project, button)
        assert not failed and len(notices) == 2 and notices[0] == notices[1], failed
        assert destination.is_file(), dialog.status.text()
        assert "已另存可编辑的" in dialog.status.text()
        target_original = destination.read_bytes(), destination.stat().st_ino
        QtTest.QTest.mouseClick(actions.copy_project, button)
        assert "未另存独立项目" in dialog.status.text()
        assert (destination.read_bytes(), destination.stat().st_ino) == target_original
        assert (source.read_bytes(), source.stat().st_ino) == before

        selector = {"page": {"page_id": main["page_id"], "expected_revision": main["revision"],
                             "source_policy": "exact_saved_bindings"}}
        daily_target = tmp_path / "Daily editable proof.sciplot"
        plan, _ = _run("project", "save-as-file", source, "--project-id", project_id, "--expected-generation",
                       dialog._page_generation, "--selection", _json(tmp_path, "selected-page", selector),
                       "--out", daily_target)
        assert not daily_target.exists() and plan["apply_request"]["selection"] == selector
        assert plan["page"]["name"] == main["name"]
        assert {item["sha256"] for item in plan["complete_originals"]} == {original_sha}
        assert {item["sha256"] for item in plan["complete_assets"]} == {photo_sha}

        async def official():
            async with Client(stdio_client(_parameters(cli=True, profile="daily"), errlog=sys.__stderr__),
                              read_timeout_seconds=75) as client:
                return await _call(client, "sciplot_project_file_save_as", plan["apply_request"])

        saved = anyio.run(official)
        assert daily_target.is_file() and saved["project_file"] == str(daily_target)
        assert (source.read_bytes(), source.stat().st_ino) == before
        parked = source.rename(tmp_path / "Original no longer used.sciplot")
        moved_dir = tmp_path / "Offline study"
        moved_dir.mkdir()
        for new_path in (destination, daily_target):
            moved = new_path.rename(moved_dir / new_path.name)
            assert not source.exists() and not photo.exists()
            copied = compose({"action": "archive-list", "project_file": str(moved)})
            [page] = copied["pages"]
            assert page["name"] == main["name"] and copied["project_id"] != project_id
            result = compose({"action": "archive-inspect", "project_file": str(moved), "page_id": page["page_id"]})
            assert result["layout"] == main["layout"] and not result["source_issues"]
            curve, image = (next(panel for panel in result["panels"] if panel["id"] == key)
                            for key in ("measured-ftir", "photo"))
            assert image["crop"] == crop and image["source"]["binding"]["sha256"] == photo_sha
            pin = curve["source"]["binding"]
            assert pin["plot_id"] != plot_id and pin["revision"] == 0
            figure = project_file_summary(moved, pin["plot_id"])
            assert not figure.get("read_only") and figure["revision"] == 0
            assert pin["scientific_hash"] == figure["scientific_hash"]
            changed, _ = _run("plot", "intent", moved, "--direct", "--request",
                              _json(tmp_path, "independent-edit", {"mode": "apply", "plot_id": pin["plot_id"],
                                  "base_revision": 0, "idempotency_key": "local-edit",
                                  "property": "axis.label", "target_id": "axis:x", "value": "Only in independent copy"}))
            assert changed["revision"] == 1
            assert project_file_summary(moved, pin["plot_id"])["revision"] == 1

        assert (parked.read_bytes(), parked.stat().st_ino) == before
    finally:
        dialog.close()
        parent.close()
        app.processEvents()


def _json(root: Path, name: str, payload: dict) -> Path:
    path = root / (name + ".json")
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path
