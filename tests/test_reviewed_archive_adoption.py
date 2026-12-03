"""Reviewed group adoption fences the source, native evidence and the real target."""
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
    staged = core.review(wire,"proof", {"data": member}, stage)
    review_id, checkpoint = staged["review_id"], staged["result"]
    assert not target.exists() and len(staged["previews"])==2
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
    with patch.object(project_file,"_publish",after_publish):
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
