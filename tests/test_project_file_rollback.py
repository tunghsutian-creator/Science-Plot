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
    monkeypatch.setattr("sciplot_core.panel_assembly.archive_review_storage.user_cache_path", lambda *_a: tmp_path / "cache")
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
            def open_restore_from_actual_history():
                dialog = app.activeModalWidget()
                try:
                    assert dialog.windowTitle() == "已保存的图形历史 · r1" and dialog.restore.isEnabled()
                    assert dialog.native.pixmap() is not None and not dialog.native.pixmap().isNull()
                    QtCore.QTimer.singleShot(0, choose_native_review)
                    QtTest.QTest.mouseClick(dialog.restore, QtCore.Qt.MouseButton.LeftButton)
                except Exception as exc:
                    failures.append(exc)
                    if dialog is not None:
                        dialog.reject()

            QtCore.QTimer.singleShot(0, open_restore_from_actual_history)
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


@pytest.mark.comprehensive
@pytest.mark.parametrize("curves,rows", [(2, 31), (8, 601)])
def test_restore_adopts_one_reviewed_native_candidate_and_receipt_outlives_it(tmp_path, monkeypatch, capfd, curves, rows):
    from collections import Counter
    from pathlib import Path
    from zipfile import ZipFile

    from sciplot_core.cli import main
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.foundation.json_hashing import canonical_json_sha256
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_engine.contracts import archive_intent_lookup_request
    from sciplot_core.project_lifecycle import project_file, project_file_rollback
    from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, create_project_file
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
    from sciplot_core.project_store.repository import FileProjectStore
    from test_project_file_ftir_stack_delivery import _source

    monkeypatch.setattr("sciplot_core.panel_assembly.archive_review_storage.user_cache_path", lambda *_a: tmp_path / "cache")

    def wire(name, value):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def cli(*args, expected=0):
        result = main([*map(str, args), "--json"])
        captured = capfd.readouterr()
        data = json.loads(captured.out)
        assert result == expected, data
        return data

    source, archive, task = tmp_path / "Measured.csv", tmp_path / "Study.sciplot", tmp_path / "Intake"
    _source(source, curves, rows)
    raw_hash = file_sha256(source)
    if curves == 2:
        # Start with a genuine historical render already stored at the
        # singleton IR slot; the new approved native bytes cannot overwrite it.
        legacy = cli("task", "create", source, "--rule", "ftir_spectrum", "--curve-display", "stacked_offset",
                     "--task-dir", task, "--full")
        store = FileProjectStore(Path(legacy["project"]).parents[1])
        create_project_file(archive, store, expected_generation=store.snapshot()["generation"])
        plot = legacy["result"]["plot_id"]
    else:
        pending = cli("task", "create", source, "--rule", "ftir_spectrum", "--curve-display", "stacked_offset",
                      "--project-file", archive, "--task-dir", task, "--full")
        accepted = cli("task", "resume", task, "--response", wire("answer", pending["next_step"]["response_template"]),
                       "--full")["result"]
        plot = accepted["plot_id"]
    archive = archive.rename(tmp_path / "Exact offline study.sciplot")
    source.unlink()
    continued = cli("plot", "open", archive, "--figure", plot, "--direct")
    project, original = continued["project_id"], continued["revision_token"]
    with project_file_figure(archive, plot) as (_, owner, old):
        native = Path(owner.load_revision(owner.attachment.root, old["revision"])["binding"]["document"])
        older_native = file_sha256(native) if native.exists() else None
    if curves == 2:
        assert older_native is not None

    edited = cli("plot", "intent", archive, "--direct", "--request", wire("title", {
        "mode": "apply", "plot_id": plot, "base_revision": original["revision"], "expected_project_id": project,
        "expected_revision": original, "idempotency_key": "eliminate-wrong-title",
        "property": "axis.label", "target_id": "axis:x", "value": "Working label",
    }))
    current = edited["revision_token"]
    frozen = file_sha256(archive), archive.stat().st_ino
    counts = Counter()
    measured = {}
    original_compile, original_inspect = ManagedVeuszCompiler.compile_ir, ManagedVeuszCompiler.inspect_ir

    def compile_act(self, ir, *args, **kwargs):
        counts["compile"] += 1
        measured["candidate"] = ir["ir_hash"]
        return original_compile(self, ir, *args, **kwargs)

    def inspect_act(self, ir, *args, **kwargs):
        counts["inspect"] += 1
        return original_inspect(self, ir, *args, **kwargs)

    monkeypatch.setattr(ManagedVeuszCompiler, "compile_ir", compile_act)
    monkeypatch.setattr(ManagedVeuszCompiler, "inspect_ir", inspect_act)

    def command(kind, request, expected=0):
        return cli("plot", kind, archive, "--direct", "--request", wire("request", request), expected=expected)

    history = command("rollback", {"mode": "history", "plot_id": plot, "expected_project_id": project})
    assert history["history"][0]["restorable"] and history["history"][0]["revision_token"] == original
    assert not counts
    plan_request = {"mode": "plan", "plot_id": plot, "target_revision": original["revision"],
                    "expected_target_revision": original, "base_revision": current["revision"],
                    "expected_revision": current, "expected_project_id": project, "idempotency_key": "approved-restore"}
    plan = command("rollback", plan_request)
    review = plan["review"]
    assert plan["status"] == "needs_review" and not plan["saved"] and review["ir_hash"] == measured["candidate"]
    assert counts["compile"] == 1 and counts["inspect"] == 0
    assert archive.exists() and (file_sha256(archive), archive.stat().st_ino) == frozen
    assert "assets" not in plan and "directory" not in plan["review"]
    approval = plan["apply_request"]
    stage, = list((tmp_path / "cache").rglob(review["review_id"]))
    staged = stage / "document.vsz"
    candidate_sha = file_sha256(staged)

    def authenticated(overrides):
        edited_request = {key: value for key, value in {**approval, **overrides}.items() if key != "plan_id"}
        return {**edited_request, "plan_id": canonical_json_sha256(edited_request, allow_nan=False)}

    if curves == 2:
        legacy_proof = {k: v for k, v in review.items() if k != "review_id"}
        unavailable = command("rollback", authenticated({"review": legacy_proof}), 1)
        assert unavailable["reason_code"] == "project_file_native_review_unavailable"
        assert unavailable["repair"]["action"] == "review_again"
        assert command("rollback", {**approval, "review": {**review, "native_state_hash": "0"*64}}, 1)[
            "reason_code"] == "project_file_restore_plan_changed"
        assert command("rollback", authenticated({"idempotency_key": "copied-approval"}), 1)[
            "reason_code"] == "project_file_native_review_changed"
        # ZIP comments preserve the canonical project/generation and member set,
        # but external bytes no longer match the exact reviewed archive.
        before = archive.read_bytes()
        with ZipFile(archive, mode="a") as file:
            file.comment = b"Same generation, different file bytes."
        assert command("rollback", approval, 1)["reason_code"] == "project_file_native_review_changed"
        archive.write_bytes(before)
        img = next(stage.glob("*.png"))
        for file in (staged, img):
            payload = file.read_bytes()
            file.write_bytes(payload + b"corrupted")
            changed = command("rollback", approval, 1)
            assert changed["reason_code"] == "project_file_native_review_changed"
            assert changed["repair"]["action"] == "review_again"
            file.write_bytes(payload)
        assert (file_sha256(archive), archive.stat().st_ino) == frozen and counts["compile"] == 1
        assert counts["inspect"] == 0

    applied_native = []
    physical_publish = project_file._publish

    def lose_reply(path, scratch, candidate, base):
        outcome = physical_publish(path, scratch, candidate, base)
        if path == archive:
            applied_native.append(outcome)
            raise ProjectFileSaveUnconfirmed(candidate.receipt)
        return outcome

    with monkeypatch.context() as fault:
        if curves == 2:
            fault.setattr(project_file, "_publish", lose_reply)
        saved = command("rollback", approval, int(curves == 2))
    assert counts["compile"] == 1 and counts["inspect"] == 1
    if curves == 2:
        assert saved["reason_code"] == "project_file_save_unconfirmed" and len(applied_native) == 1
        # If the native custody no longer exists, the saved exact command still
        # resolves first, without reading, rebuilding or submitting an approval.
        project_file_rollback.discard_native_review(review["review_id"])
    assert not staged.exists()
    landed = file_sha256(archive), archive.stat().st_ino
    assert landed != frozen
    archive = archive.rename(tmp_path / "Relocated again after restore.sciplot")
    with monkeypatch.context() as no_private_proof:
        no_private_proof.setattr(project_file_rollback, "hold_native_review",
            lambda *_a, **_kw: pytest.fail("A saved restore tried to reopen disposed approval assets."))
        repeated = command("rollback", approval)
        acknowledged = command("resume", archive_intent_lookup_request(approval))
    assert repeated["status"] == "already_saved" and acknowledged["revision_token"] == repeated["revision_token"]
    assert repeated["revision"] == current["revision"] + 1
    assert repeated["scientific_hash"] == current["scientific_hash"] == original["scientific_hash"]
    assert repeated["presentation_hash"] == original["presentation_hash"]
    assert (file_sha256(archive), archive.stat().st_ino) == landed

    from sciplot_core.project_lifecycle.context import transaction_path
    with project_file_figure(archive, plot) as (_, owner, restored):
        head = owner.load_revision(owner.attachment.root, restored["revision"])
        assert head["binding"]["ir_hash"] == review["ir_hash"]
        native = Path(head["binding"]["document"])
        assert file_sha256(native) == candidate_sha
        if curves == 2:
            first_native = Path(owner.load_revision(owner.attachment.root, original["revision"])["binding"]["document"])
            assert file_sha256(first_native) == older_native and native != first_native
            assert tuple(native.relative_to(first_native.parent).parts)[0] == "reviewed"
        tx = owner.read(transaction_path(owner.attachment.root, approval["idempotency_key"]))
        proof = tx["comparison_selection"]["assets"]
        assert "directory" not in proof and "path" not in proof["preview"]
        assert proof["files"]["document.vsz"] == candidate_sha
    pinned = cli("plot", "open", archive, "--figure", plot, "--scope", "curve_trace", "--target-id", "layer:response:0",
                 "--project-id", project, "--revision-token", wire("restored-pin", repeated["revision_token"]), "--direct")
    assert pinned["point_count"] == rows and pinned["coordinates"]["y"]["original"]["sha256"] == raw_hash
