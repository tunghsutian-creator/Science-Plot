"""A real archive restores reviewed presentation without moving scientific history."""

from contextlib import closing
import json

import pytest


@pytest.mark.comprehensive
def test_archive_history_cli_and_qt_restore_exact_style_once_after_lost_reply(tmp_path, monkeypatch, capfd):
    from PyQt6 import QtCore, QtTest, QtWidgets
    import pymupdf

    from sciplot_core import plot_editor
    from sciplot_core.cli import main
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_engine.contracts import archive_intent_lookup_request
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_lifecycle import project_file
    from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure, project_file_read_session
    from test_project_file_add_series import _replacement_request
    from test_project_file_append import _coordinates

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")
    archive = tmp_path / "Study.sciplot"
    first, other = tmp_path / "original.csv", tmp_path / "sibling.csv"
    raw = b"Temperature,Heat Flow\nC,W/g\nSample Z,Sample Z\n40,0.1\n41,0.2\n42,0.3\n"
    first.write_bytes(raw)
    other.write_bytes(raw.replace(b"0.3", b"0.8"))

    def cli(*args, expected=0):
        assert main([*map(str, args), "--json"]) == expected
        return json.loads(capfd.readouterr().out)

    args = ("--x", "temperature", "--y", "heat_flow")
    created = cli("task", "create", first, *args, "--project-file", archive)["result"]
    sibling = cli("task", "create", other, *args, "--append-to", archive,
                  "--expected-generation", created["generation"])["result"]
    plot, project = created["plot_id"], created["project_id"]
    pane = compose({"action": "archive-apply", "project_file": str(archive), "page_id": "paper", "expected_revision": None,
        "operations": [{"op": "create_page", "name": "Paper", "rows": 1, "columns": 1, "width_mm": 180, "height_mm": 120},
                       {"op": "add_figure", "id": "figure-a", "plot_id": plot, "row": 0, "column": 0}]})
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = plot_editor.PlotEditor(archive, figure_id=plot, socket_path=None, timeout=2)
    file = tmp_path / "request.json"

    def command(action, request, *, expected=0):
        file.write_text(json.dumps(request))
        return cli("plot", action, archive, "--request", file, "--direct", expected=expected)

    def history(**extra):
        return command("rollback", {"mode": "history", "plot_id": plot, "expected_project_id": project, **extra})

    def request(current, target, key):
        return {"mode": "plan", "plot_id": plot, "expected_project_id": project,
                "base_revision": current["revision"], "expected_revision": current,
                "target_revision": target["revision"], "expected_target_revision": target, "idempotency_key": key}

    try:
        monkeypatch.setattr(plot_editor, "approve_edit", lambda *_a, **_kw: True)
        p1 = {**plot_editor.editor_intent_address(window.summary),
              "property": "axis.label", "target_id": "axis:x", "value": "Keep this title"}
        assert window._edit_archive(p1) and window.summary["revision"] == 1
        p2 = {**plot_editor.editor_intent_address(window.summary), "mode": "apply",
              "property": "axis.label", "target_id": "axis:x", "value": "Wrong title"}
        latest = command("intent", p2)
        window.refresh.click()
        assert window.summary["revision"] == latest["revision"] == 2
        hold = archive.read_bytes()
        with monkeypatch.context() as checks:
            checks.setattr(ManagedVeuszCompiler, "compile_ir",
                           lambda *_a, **_kw: pytest.fail("Reading the history rendered a native artifact."))
            page = history(limit=1)
            rest = history(limit=1, before_revision=page["next_before_revision"])
        one, zero = page["history"][0], rest["history"][0]
        assert one["restorable"] and zero["restorable"] and rest["next_before_revision"] is None
        r1, r0 = one["revision_token"], zero["revision_token"]
        r2 = latest["revision_token"]
        assert [r1["revision"], r0["revision"]] == [1, 0] and archive.read_bytes() == hold
        previews = [command("rollback", request(r2, token, f"read-{token['revision']}")) for token in (r0, r1)]
        assert all(item["status"] == "needs_review" and item["preview"]["mime_type"] == "image/png" for item in previews)
        assert previews[0]["preview"]["sha256"] != previews[1]["preview"]["sha256"]
        tampered = {**previews[1]["apply_request"], "target_revision": 0}
        assert command("rollback", tampered, expected=1)["reason_code"] == "project_file_restore_plan_changed"
        assert archive.read_bytes() == hold

        invalid = {**request(r2, r1, "wrong-archive"), "expected_project_id": "different"}
        assert command("rollback", invalid, expected=1)["reason_code"] == "project_file_identity_conflict"
        assert command("rollback", request(r2, r2, "already-current"))["status"] == "no_change"
        assert archive.read_bytes() == hold
        with closing(PlotService()) as service:
            sibling_before = service.open(archive, sibling["plot_id"])
            service.intent(archive, {"mode": "apply", "idempotency_key": "sibling", "plot_id": sibling["plot_id"],
                "base_revision": sibling_before["revision"], "property": "axis.label", "target_id": "axis:x", "value": "Sibling edit"})
            original_sibling = service.open(archive, sibling["plot_id"])["revision_token"]
            historic = service.export(archive, handoff={"output_dir": str(tmp_path / "old-render"), "formats": ["pdf"],
                "plot_id": plot, "revision": 1, "saved_revision": True,
                "expected_project_id": project, "expected_revision": r1})
        sibling_bytes = archive.read_bytes()
        assert command("rollback", previews[1]["apply_request"], expected=1)["reason_code"] == "project_file_save_conflict"
        assert archive.read_bytes() == sibling_bytes

        action = next(item.menu() for item in window.menuBar().actions() if item.text() == "历史").actions()[0]
        seen, failures = [], []
        accept = False

        def choose_history(_w, _title, _label, items, **_options):
            def choose_native_review():
                dialog = app.activeModalWidget()
                try:
                    assert dialog.windowTitle() == "核对恢复样式"
                    labels = dialog.findChildren(QtWidgets.QLabel)
                    assert any("Keep this title" in item.text() and "Wrong title" in item.text() for item in labels)
                    assert any(item.pixmap() is not None and not item.pixmap().isNull() for item in labels)
                    seen.append(accept)
                    box = dialog.findChild(QtWidgets.QDialogButtonBox)
                    button = QtWidgets.QDialogButtonBox.StandardButton.Save if accept else QtWidgets.QDialogButtonBox.StandardButton.Cancel
                    QtTest.QTest.mouseClick(box.button(button), QtCore.Qt.MouseButton.LeftButton)
                except Exception as exc:
                    failures.append(exc)
                    dialog.reject()
            QtCore.QTimer.singleShot(0, choose_native_review)
            return next(text for text in items if text.startswith("r1 ·")), True

        monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", choose_history)
        action.trigger()
        assert not failures and seen == [False] and archive.read_bytes() == sibling_bytes
        accept = True
        real_publish, published = project_file._publish, []

        def lose_reply(path, staged, candidate, baseline):
            result = real_publish(path, staged, candidate, baseline)
            if path == archive:
                published.append(candidate.receipt.generation)
                raise ProjectFileSaveUnconfirmed(candidate.receipt)
            return result

        with monkeypatch.context() as fault:
            fault.setattr(project_file, "_publish", lose_reply)
            action.trigger()
        assert not failures and seen == [False, True] and len(published) == 1
        pending = window.archive_request
        assert pending is not None and pending["expected_target_revision"] == r1
        saved_bytes = archive.read_bytes()
        assert command("resume", archive_intent_lookup_request(pending))["revision"] == 3
        replay = command("rollback", pending)
        assert replay["revision"] == 3 and replay["status"] == "already_saved" and archive.read_bytes() == saved_bytes
        window.retry.click()
        assert window.archive_request is None and window.summary["revision"] == 3
        assert window.summary["revision_token"].presentation_hash == r1["presentation_hash"]
        assert window.summary["revision_token"].scientific_hash == r2["scientific_hash"]
        assert window.export_saved.data()["revision_token"] == replay["revision_token"]
        with project_file_read_session(archive) as session:
            assert session.opened_generation == published[0]
        with project_file_figure(archive, plot) as (_, owner, document):
            assert _coordinates(owner, document) == {"x": [40., 41., 42.], "y": [0.1, 0.2, 0.3]}
        same_page = compose({"action": "archive-inspect", "project_file": str(archive), "page_id": "paper"})
        assert same_page["revision"] == pane["revision"] and same_page["panels"] == pane["panels"]
        [issue] = same_page["source_issues"]
        assert issue["change"] == "presentation"

        corrected = tmp_path / "corrected.csv"
        corrected.write_bytes(raw.replace(b"0.3", b"0.9"))
        with closing(PlotService()) as service:
            current = service.open(archive, plot)
            assert service.open(archive, sibling["plot_id"])["revision_token"] == original_sibling
            export = service.export(archive, handoff={"output_dir": str(tmp_path / "restored-render"), "formats": ["pdf"],
                "plot_id": plot, "revision": 3, "expected_revision": replay["revision_token"]})
            with pymupdf.open(historic["exports"][0]["path"]) as old, pymupdf.open(export["exports"][0]["path"]) as new:
                assert "Keep this title" in new[0].get_text() and not new[0].get_images()
                assert new[0].get_pixmap().samples == old[0].get_pixmap().samples
            assert archive.read_bytes() == saved_bytes
            replacement = service.add_series_project_file(archive, _replacement_request(current, corrected), replace=True)
            changed = service.add_series_project_file(archive, replacement["apply_request"], replace=True)
        corrected_bytes = archive.read_bytes()
        latest_history = history()
        assert not latest_history["history"][0]["same_science"]
        rejected = command("rollback", request(changed["revision_token"], r1, "no-scientific-rollback"), expected=1)
        assert rejected["reason_code"] == "document_scientific_rollback_unsupported"
        assert archive.read_bytes() == corrected_bytes and first.read_bytes() == raw and other.exists()
    finally:
        window.close()
        app.processEvents()
