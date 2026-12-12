"""Reviewed group adoption fences the source, native evidence and the real target."""
import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.project_lifecycle import project_file, project_file_group_review as core
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.task_archive_member import prepare_group_item
from sciplot_core.task_contract import validate_task_request


def _paper(page, member):
    return [{"id": page, "name": page.title(), "rows": 1, "columns": 1, "width_mm": 143, "height_mm": 95,
             "panels": [{"item_id": member, "row": 0, "column": 0}]}]


@pytest.mark.comprehensive
def test_first_drawing_adopts_exact_native_candidate_once_and_recovers(tmp_path):
    root = tmp_path.resolve()
    raw, target, stage = root / "Original.csv", root / "New.sciplot", root / "review"
    measured = b"Time,Mass\ns,%\n1,31\n2,33\n3,37\n"
    raw.write_bytes(measured)
    request = validate_task_request({"version": 1, "action": "create", "sources": [str(raw)],
        "project_file": str(target), "intent": {"x": {"quantity": "time"}, "y": {"quantity": "mass"}}})
    member = prepare_group_item({"request": request, "task_dir": str(root/"source")})["request"]
    wire = {"project_file": str(target), "pages": _paper("main", "data")}
    sync = os.fsync

    def fail_receipt_sync(fd):
        info = os.fstat(fd)
        for receipt in root.glob(".sciplot-intake-*/pending/review.json"):
            if os.path.samestat(info, receipt.stat()):
                raise OSError("intake receipt sync failed")
        sync(fd)

    with patch.object(os, "fsync", fail_receipt_sync), pytest.raises(OSError, match="intake receipt sync failed"):
        core.review(wire, "proof", {"data": member}, stage)
    assert not stage.exists() and not target.exists()
    staged = core.review(wire,"proof", {"data": member}, stage)
    review_id, checkpoint = staged["review_id"], staged["result"]
    assert not target.exists() and len(staged["previews"])==2
    receipt = stage / core.RECORD
    original_record = receipt.read_bytes()
    candidate_sha = file_sha256(stage / core.CANDIDATE)
    record = json.loads(original_record)
    corrupt_objects = [{}, {**record, "target": []}, {**record, "baseline": {"identity": [0]}},
                       {**record, "result": {**record["result"], "originals": [{}]}},
                       {**record, "previews": [None]}, {**record, "previews": [{**record["previews"][0], "file": "../wrong"}]}]
    for damaged in (b"null", b"[]", b"{", *(json.dumps(obj).encode() for obj in corrupt_objects)):
        receipt.write_bytes(damaged)
        for operation in (lambda: core.review(wire, "proof", {"data": member}, stage),
                          lambda: core.inspect(stage), lambda: core.approve(stage, review_id),
                          lambda: core.cancel(stage, review_id)):
            with pytest.raises(AssemblyError) as changed:
                operation()
            assert changed.value.code == "assembly_review_changed"
        assert not target.exists() and not (stage / "cancelled").exists()
        assert file_sha256(stage / core.CANDIDATE) == candidate_sha
    receipt.write_bytes(original_record)
    assert core.inspect(stage) == staged
    last = Path(staged["previews"][-1]["path"])
    pdf = last.read_bytes()
    last.write_bytes(pdf+b"changed")
    with pytest.raises(AssemblyError, match="changed"):
        core.approve(stage,review_id)
    assert not target.exists()
    last.write_bytes(pdf)
    extra = stage/"unreviewed file.txt"
    extra.write_text("Not part of this exact reviewed inventory.")
    with pytest.raises(EngineError, match="inventory"):
        core.approve(stage,review_id)
    assert not target.exists()
    extra.unlink()
    raw.write_bytes(measured.replace(b"33", b"42"))
    with pytest.raises(EngineError, match="source version"):
        core.approve(stage,review_id)
    assert not target.exists()
    raw.write_bytes(measured)
    target.write_bytes(b"Another writer acquired the intended name.")
    before = target.stat().st_ino, file_sha256(target)
    with pytest.raises(EngineError, match="No archive was replaced"):
        core.approve(stage,review_id)
    assert (target.stat().st_ino,file_sha256(target))==before
    target.unlink()

    native = project_file._publish
    writes = []
    def after_publish(path,temporary,candidate,base):
        writes.append(path)
        native(path,temporary,candidate,base)
        raise project_file.ProjectFileSaveUnconfirmed(candidate.receipt)
    with (patch.object(project_file,"_publish",after_publish),
          patch.object(core,"stage_review_previews",side_effect=AssertionError("Approval must not launch native rendering"))):
        with pytest.raises(EngineError, match="Look up this exact"):
            core.approve(stage,review_id)
    expected = target.stat().st_ino, file_sha256(target)
    moved = target.rename(root/"Relocated.sciplot")
    raw.unlink()
    with patch.object(project_file,"_publish",side_effect=AssertionError("Must not republish")):
        restored = core.inspect(stage,recipient=moved)
        assert restored == core.approve(stage,review_id,recipient=moved)
    assert writes==[target] and (moved.stat().st_ino,file_sha256(moved))==expected
    assert restored["status"]=="complete"
    assert restored["result"]["project_file"]==str(moved)
    assert restored["result"]["figures"][0]["revision_token"]==checkpoint["figures"][0]["revision_token"]
    assert restored["result"]["pages"]==checkpoint["pages"]


@pytest.mark.comprehensive
def test_existing_intake_cannot_replace_competing_layout_and_cancel_never_saves(tmp_path):
    from sciplot_core.panel_assembly.archive import compose_archive

    root = tmp_path.resolve()
    raw, target = root/"Time mass.csv", root/"Manuscript.sciplot"
    raw.write_text("Time,Mass\ns,%\n0,19\n3,23\n4,27\n")
    request = validate_task_request({"version":1,"action":"create","sources":[str(raw)],"project_file":str(target),
        "intent":{"x":{"quantity":"time"},"y":{"quantity":"mass"}}})
    member = prepare_group_item({"request":request,"task_dir":str(root/"initial-input")})["request"]
    stage = root/"first-review"
    first = core.review({"project_file":str(target),"pages":_paper("main","first")},"first",{"first":member},stage)
    saved = core.approve(stage,first["review_id"])["result"]
    assert saved["figures"][0]["revision_token"] == first["result"]["figures"][0]["revision_token"]
    group = {"project_file":str(target),"expected_project_id":saved["project_id"],
             "expected_generation":saved["generation"],"pages":_paper("si","second")}
    stage = root/"append-review"
    before = target.stat().st_ino,file_sha256(target)
    pending = core.review(group,"append",{"second":member},stage)
    assert (target.stat().st_ino,file_sha256(target))==before
    receipt = stage / core.RECORD
    original = receipt.read_bytes()
    receipt.write_text("{}")
    with pytest.raises(AssemblyError) as corrupt:
        core.inspect(stage)
    assert corrupt.value.code == "assembly_review_changed" and (target.stat().st_ino, file_sha256(target)) == before
    receipt.write_bytes(original)
    assert core.inspect(stage) == pending
    compose_archive({"action":"archive-apply","project_file":str(target),"page_id":"main","expected_revision":0,
                     "operations":[{"op":"set_page","width_mm":155,"height_mm":96}]})
    competing = target.stat().st_ino,file_sha256(target)
    assert competing!=before
    with pytest.raises(EngineError, match="No archive was replaced"):
        core.approve(stage,pending["review_id"])
    assert (target.stat().st_ino,file_sha256(target))==competing
    assert core.cancel(stage,pending["review_id"])["status"]=="cancelled"
    assert core.approve(stage,pending["review_id"])["status"]=="cancelled"
    assert not (stage/core.CANDIDATE).exists()
    assert (target.stat().st_ino,file_sha256(target))==competing
