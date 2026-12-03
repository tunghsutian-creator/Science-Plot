"""Custody and lifetime of the exact private candidate used by archive reviews."""
import base64
from hashlib import sha256
import os
from time import time
from types import SimpleNamespace

import pytest

from sciplot_core.panel_assembly.archive_review_storage import review_root
from sciplot_core.project_lifecycle.archive_native_review import (
    archive_review_scope, discard_native_review, hold_native_review, read_review_preview,
    reviewed_comparison, stage_native_review, store_native_review, store_review_preview,
)
from sciplot_core.project_lifecycle.errors import EngineError


def image(data: bytes) -> dict[str, str]:
    return {"mime_type": "image/png", "sha256": sha256(data).hexdigest(),
            "base64": base64.b64encode(data).decode("ascii")}


def test_exact_figure_review_is_held_locally_and_cancel_is_readonly(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    archive = tmp_path / "measured.sciplot"
    archive.write_bytes(b"private archive placeholder includes no review files")
    saved = SimpleNamespace(path=archive, opened_generation="g", opened_sha256=sha256(archive.read_bytes()).hexdigest(),
                            project_id="synthetic-project")
    frozen = archive.read_bytes(), archive.stat().st_ino
    command = {"plot_id": "plot:a", "base_revision": 0, "target_id": "layer:one", "width": 1.4}
    scope = archive_review_scope(saved, "typed-intent", command)
    assert scope != archive_review_scope(saved, "typed-intent", {**command, "width": 0.8})
    assert scope != archive_review_scope(saved, "rollback", command)
    assert scope != archive_review_scope(SimpleNamespace(**{**vars(saved), "opened_generation": "g2"}), "typed-intent", command)
    with stage_native_review() as stage:
        preview = image(b"candidate bytes")
        asset = store_review_preview(stage, "before.png", preview)
        ticket = store_native_review(stage, {"scope": scope, "before": asset})
        assert not stage.exists()
    with hold_native_review(ticket) as (root, record):
        assert record["scope"] == scope and read_review_preview(root, record["before"]) == preview
        with pytest.raises(EngineError) as busy:
            with hold_native_review(ticket):
                pytest.fail("same lease can never be held twice")
        assert busy.value.reason_code == "project_file_native_review_unavailable"
        discard_native_review(ticket)
        assert root.exists()  # Cancellation respects an active consumer's lease.
    discard_native_review(ticket)
    assert not root.exists()
    with pytest.raises(EngineError) as canceled:
        with hold_native_review(ticket):
            pytest.fail("cancelled custody must not repaint a replacement")
    assert canceled.value.reason_code == "project_file_native_review_unavailable"
    assert (archive.read_bytes(), archive.stat().st_ino) == frozen


@pytest.mark.parametrize("defect", ["expired", "edited_receipt", "image_changed", "image_symlink", "member_mode", "member_symlink"])
def test_exact_figure_review_fails_closed_on_missing_or_replaced_evidence(tmp_path, monkeypatch, defect):
    monkeypatch.setenv("HOME", str(tmp_path))
    with stage_native_review() as stage:
        member = stage / "member-0"
        member.mkdir(mode=0o700)
        asset = store_review_preview(member, "before.png", image(b"reviewed image proof"))
        ticket = store_native_review(stage, {"before": asset})
    root = review_root(family="figure-reviews") / ticket
    member = root / "member-0"
    if defect == "expired":
        stale = time() - 13 * 3600
        os.utime(root, (stale, stale))
    elif defect == "edited_receipt":
        (root / "review.json").write_text('{"changed":true}')
    elif defect == "image_changed":
        (member / "before.png").write_bytes(b"replaced view proof")
    elif defect == "image_symlink":
        path = (member / "before.png").rename(member / "same.png")
        (member / "before.png").symlink_to(path)
    elif defect == "member_mode":
        member.chmod(0o755)
    else:
        moved = member.rename(root / "moved")
        member.symlink_to(moved)
    with pytest.raises(EngineError) as refused:
        with hold_native_review(ticket) as (_held, record):
            read_review_preview(member, record["before"])
    assert refused.value.reason_code == ("project_file_native_review_unavailable" if defect == "expired"
                                         else "project_file_native_review_changed")


def test_reviewed_comparison_reuses_only_exact_trusted_local_native_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    review = dict(ir_hash="a" * 64, native_state_hash="s", compiler_identity={"build": "test"}, presentation_hash="p")
    baseline = {"plot_id": "plot:measured", "revision": 2}
    with stage_native_review() as stage:
        asset = store_review_preview(stage, "preview.png", image(b"approved image"))
        files = {"document.vsz": b"native candidate", f"plot-ir-{review['ir_hash']}.json": b"IR proof"}
        for name, body in files.items():
            (stage / name).write_bytes(body)
        assets = {"preview": asset, "scientific_audit": {"status": "passed"},
                  "files": {**{name: sha256(body).hexdigest() for name, body in files.items()}, "preview.png": asset["sha256"]}}
        ticket = store_native_review(stage, {"review": review, "assets": assets})
    with hold_native_review(ticket) as (root, record):
        actual = reviewed_comparison(root, record["assets"], baseline=baseline, review=review, operation_id=ticket)
        assert actual["baseline"] == baseline and actual["operation_id"] == ticket and not actual["export"]
        assert actual["assets"] == {**assets, "directory": str(root),
                                     "preview": {"path": str(root / "preview.png"), "sha256": asset["sha256"]}}
        (root / "document.vsz").rename(root / "same.vsz")
        (root / "document.vsz").symlink_to(root / "same.vsz")
        with pytest.raises(EngineError) as refusal:
            reviewed_comparison(root, assets, baseline=baseline, review=review, operation_id=ticket)
        assert refusal.value.reason_code == "project_file_native_review_changed"


def test_failed_native_preparation_never_seals_a_review(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(RuntimeError):
        with stage_native_review() as stage:
            (stage / "preparation").write_text("not approved")
            raise RuntimeError("a native painter failed")
    assert list(review_root(family="figure-reviews").iterdir()) == []


def test_preexisting_peak_receipt_layout_remains_readable(tmp_path, monkeypatch):
    from sciplot_core.foundation.json_io import atomic_write_json
    from sciplot_core.panel_assembly.archive_review_storage import review_digest
    from sciplot_core.project_lifecycle.contracts import AuthorityMode, RevisionToken
    from sciplot_core.project_lifecycle.project_file_peak_intent import peak_selection

    monkeypatch.setenv("HOME", str(tmp_path))
    baseline = RevisionToken("plot:measurement", AuthorityMode.MANAGED, 0, "1" * 64, "2" * 64)
    session = SimpleNamespace(path=tmp_path / "dsc.sciplot", project_id="old", opened_sha256="3" * 64,
                              opened_generation="4" * 64)
    command = {"plot_id": baseline.plot_id, "base_revision": 0, "idempotency_key": "same",
               "property": "annotation.peak", "target_id": "annotation:existing", "value": {"op": "remove"}}
    review = dict(ir_hash="a" * 64, native_state_hash="state", compiler_identity={"owner": "old"},
                  presentation_hash="p")
    # Write the exact previous private schema independently of the new writer.
    cache = review_root(create=True, family="peak-reviews")
    shared = {"document.vsz": b"native", f"plot-ir-{review['ir_hash']}.json": b"IR", "preview.png": b"PNG"}
    record = {"kind": "sciplot_private_archive_peak_review", "nonce": "old-instance",
              "scope": {"path": str(session.path), "project": "old", "archive_sha256": session.opened_sha256,
                        "generation": session.opened_generation, "baseline": baseline.to_payload(),
                        "edit_sha256": review_digest(command)},
              "review": review, "after_science": "new-science", "patch_digest": "tracked",
              "assets": {"files": {name: sha256(data).hexdigest() for name, data in shared.items()},
                         "scientific_audit": {"status": "passed"},
                         "preview": {"file_name": "preview.png", "sha256": sha256(shared["preview.png"]).hexdigest()}},
              "before_image": "before"}
    ticket = review_digest(record)
    root = cache / ticket
    root.mkdir(mode=0o700)
    atomic_write_json(root / "review.json", record)
    for name, contents in shared.items():
        (root / name).write_bytes(contents)
    with peak_selection(session, {**command, "review": review, "peak_review_id": ticket}, baseline,
                        SimpleNamespace(digest="tracked")) as selected:
        assert selected["operation_id"] == selected["peak_review_id"] == ticket
        assert selected["candidate_scientific_hash"] == "new-science"
        assert selected["assets"]["directory"] == str(root)
    assert not root.exists()


def test_only_completed_review_transient_locations_are_removed_from_the_receipt():
    from sciplot_core.project_lifecycle.archive_native_review import without_review_locations

    data = {"phase": "complete", "request": {"exact": "old approval"},
            "comparison_selection": {"operation_id": "proof", "ir_hash": "native-ir",
                                     "assets": {"directory": "/tmp/private/stage",
                                                "files": {"plot.vsz": "sha"}, "scientific_audit": {"status": "passed"},
                                                "preview": {"path": "/tmp/private/stage/preview.png", "sha256": "png"}}}}
    assert without_review_locations({**data, "phase": "reviewing"})["comparison_selection"] == data["comparison_selection"]
    done = without_review_locations(data)
    assert done["request"] is data["request"]
    assert done["comparison_selection"] == {
        "operation_id": "proof", "ir_hash": "native-ir",
        "assets": {"files": {"plot.vsz": "sha"}, "scientific_audit": {"status": "passed"},
                   "preview": {"sha256": "png"}}}
    assert data["comparison_selection"]["assets"]["directory"] == "/tmp/private/stage"


def test_reviewed_archive_different_name_needs_verified_file_and_absent_origin(tmp_path):
    from sciplot_core.project_lifecycle.project_file import ProjectFileSession
    from sciplot_core.project_lifecycle.project_file_metadata import _fingerprint, _object_instance, _regular_file

    root = tmp_path.resolve()
    origin = root / "original"
    destination = root / "moved"
    origin.mkdir()
    destination.mkdir()
    original, moved = origin / "Measured.sciplot", destination / "Renamed.sciplot"
    original.write_bytes(b"original scientific archive")

    def read(path):
        with _regular_file(path) as opened:
            version = _fingerprint(opened)
            identity = _object_instance(os.fstat(opened.fileno()))
        return ProjectFileSession(path, None, SimpleNamespace(project_id="p", generation="g"), version,
                                  opened_instance=identity)

    before = read(original)
    witness = before.opened_review_object()
    original.rename(moved)
    after = read(moved)
    base = {"archive_sha256": before.opened_sha256, "generation": before.opened_generation}
    if witness is None:
        # Without a stable creation identity present in the existing stat
        # API, the moved write is not authorized.
        assert not after.bind_held_path(moved, str(original), witness, **base)
        return
    assert after.bind_held_path(moved, str(original), witness, **base)
    assert not after.bind_held_path(moved, str(original), [*witness[:2], "recycled", *witness[3:]], **base)
    assert not after.bind_held_path(moved, str(original), None, **base)  # pre-existing receipt format
    assert not after.bind_held_path(moved, str(original), witness, **{**base, "generation": "wrong"})
    alias = root / "alias"
    alias.symlink_to(destination, target_is_directory=True)
    assert not after.bind_held_path(alias / moved.name, str(original), witness, **base)
    original.symlink_to(root / "does not exist")
    assert not after.bind_held_path(moved, str(original), witness, **base)
    original.unlink()
    held_parent = root / "original parent parked"
    origin.rename(held_parent)
    origin.mkdir()
    assert not after.bind_held_path(moved, str(original), witness, **base)
    origin.rmdir()
    origin.symlink_to(held_parent, target_is_directory=True)
    assert not after.bind_held_path(moved, str(original), witness, **base)
