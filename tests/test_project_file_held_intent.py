"""A native held intent survives independent compatible edits, not overlapping ones."""

from contextlib import closing

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_intent import project_file_intent
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, ProjectFileSession, create_project_file
from sciplot_core.project_lifecycle.project_file_summary import project_file_summary
from sciplot_core.project_store.repository import FileProjectStore
from test_figure_document import request_for_figure


@pytest.mark.comprehensive
@pytest.mark.parametrize("intervening", ["disjoint", "overlap", "already_present", "same_key_other_edit",
                                         "saved_reply_lost", "relocate_after_preview"])
def test_recover_held_intent_without_repeating_an_approval(tmp_path, monkeypatch, intervening):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    folder = tmp_path / "initial"
    folder.mkdir()
    project = folder / "project"
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    archive = tmp_path / "original.sciplot"
    with closing(PlotService()) as first:
        saved = first.create(request_for_figure(folder), project=project)
        create_project_file(archive, store, expected_generation=store.snapshot()["generation"])
        plot = saved["plot_id"]
        initial = project_file_summary(archive, plot)
        series = next(key for key, row in initial["edit_targets"].items()
                      if "series.display_label" in row["properties"])
        base = {"mode": "plan", "plot_id": plot, "base_revision": 0,
                "expected_project_id": initial["project_id"], "expected_revision": initial["revision_token"]}
        y_id = next(key for key, row in initial["edit_targets"].items()
                    if key != "axis:xb" and "axis.label" in row["properties"])
        y = {"property": "axis.label", "target_id": y_id, "value": "Measured signal"}
        name = {"property": "series.display_label", "target_id": series, "value": "Original sample"}
        held = project_file_intent(first, archive, {**base, "idempotency_key": "held", "edits": [y, name]},
                                   force_native_review=True)
        assert held["status"] == "needs_review"
    with closing(PlotService()) as external:
        other = (
            {"property": "axis.label", "target_id": "axis:xb", "value": "Final frequency"}
            if intervening in {"disjoint", "same_key_other_edit", "relocate_after_preview"} else
            {**y, "value": "Other signal"} if intervening == "overlap" else y
        )
        if intervening == "saved_reply_lost":
            save = ProjectFileSession.save

            def save_without_ack(session, **kwargs):
                receipt = save(session, **kwargs)
                raise ProjectFileSaveUnconfirmed(receipt)

            with monkeypatch.context() as fault:
                fault.setattr(ProjectFileSession, "save", save_without_ack)
                with pytest.raises(EngineError) as lost:
                    external.intent(archive, held["apply_request"])
            assert lost.value.reason_code == "project_file_save_unconfirmed"
        else:
            key = "held" if intervening == "same_key_other_edit" else "external"
            proposed = external.intent(archive, {**base, "idempotency_key": key, **other})
            published = external.intent(archive, proposed["apply_request"])
            assert published["status"] == "saved"
    moved = archive.rename(tmp_path / "moved.sciplot")
    original_after_external = file_sha256(moved)
    review_id = held["review"]["review_id"]
    with closing(PlotService()) as restarted:
        request = {"mode": "recover", "review_id": review_id}
        if intervening == "saved_reply_lost":
            recovery = restarted.intent(moved, request)
            assert recovery["status"] == "already_saved" and recovery["revision"] == 1
            assert file_sha256(moved) == original_after_external
            return
        with pytest.raises(EngineError):
            restarted.intent(moved, held["apply_request"])
        if intervening == "same_key_other_edit":
            with pytest.raises(EngineError) as reused:
                restarted.intent(moved, request)
            assert reused.value.reason_code == "document_idempotency_conflict"
            assert file_sha256(moved) == original_after_external
            return
        if intervening == "relocate_after_preview":
            from sciplot_core.project_lifecycle import project_file_intent as native
            render = native._typed_native_preview
            relocated = tmp_path / "moved-during-native-review.sciplot"
            produced = []

            def move_after_preview(*args, **kwargs):
                result = render(*args, **kwargs)
                produced.append(result["review"]["review_id"])
                moved.rename(relocated)
                return result

            with monkeypatch.context() as fault:
                fault.setattr(native, "_typed_native_preview", move_after_preview)
                with pytest.raises(EngineError) as changed:
                    restarted.intent(moved, request)
            assert changed.value.reason_code == "project_file_save_conflict"
            assert not moved.exists() and file_sha256(relocated) == original_after_external
            with pytest.raises(EngineError) as expired:
                restarted.intent(relocated, {"mode": "recover", "review_id": produced[0]})
            assert expired.value.reason_code == "project_file_native_review_unavailable"
            return
        recovery = restarted.intent(moved, request)
        assert file_sha256(moved) == original_after_external
        if intervening == "overlap":
            assert recovery["status"] == "conflict"
            assert recovery["comparisons"][0]["current"] == "Other signal"
            assert "apply_request" not in recovery
            return
        assert recovery["status"] == "needs_review"
        assert recovery["review"]["review_id"] != review_id
        assert recovery["before_preview"]["sha256"] != recovery["preview"]["sha256"]
        rows = recovery["recovery"]["comparisons"]
        assert rows[0]["status"] == ("already_present" if intervening == "already_present" else "ready")
        assert rows[1]["status"] == "ready"
        next_apply = recovery["apply_request"]
        assert next_apply["expected_revision"] == published["revision_token"]
        assert next_apply["idempotency_key"] != "held"
        assert ("edits" in next_apply) == (intervening == "disjoint")
        from sciplot_core.project_lifecycle import project_file_intent as native
        with monkeypatch.context() as no_render:
            def should_not_render(*args, **kwargs):
                pytest.fail("An identical held review must not call the native renderer.")

            no_render.setattr(native, "_typed_native_preview", should_not_render)
            unchanged = restarted.intent(moved, {"mode": "recover", "review_id": recovery["review"]["review_id"]})
        assert unchanged["held_review_unchanged"] and unchanged["apply_request"] == next_apply
        assert file_sha256(moved) == original_after_external
        accepted = restarted.intent(moved, next_apply)
        after = file_sha256(moved)
        assert accepted["status"] == "saved" and accepted["revision"] == 2
        assert accepted["scientific_hash"] == published["scientific_hash"] == initial["scientific_hash"]
        assert restarted.intent(moved, next_apply)["status"] == "already_saved"
        assert file_sha256(moved) == after
