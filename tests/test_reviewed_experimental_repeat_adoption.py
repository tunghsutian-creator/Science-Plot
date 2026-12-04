"""Adopt only the single exact approved comparative archive; never recompute on replay."""
from pathlib import Path
from unittest.mock import patch

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.panel_assembly.errors import AssemblyError
from sciplot_core.project_lifecycle import project_file
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.task_groups import resume_group
from test_experimental_repeat_native import (
    _cli, _prepared_repeat, independent_cohort, reference_fixture_native, wire,
)


@pytest.mark.comprehensive
def test_repeat_archive_failure_and_lost_acknowledgement(tmp_path):
    root = tmp_path.resolve()
    reference, target, baseline = reference_fixture_native(root, 2)
    observed = independent_cohort(root, 2, visit="B")
    prior = (file_sha256(target),target.stat().st_ino)
    state = root / "Held comparison"
    pending,*_ = _prepared_repeat(observed,target,baseline,_cli("project","catalog",target),state)
    decision = {"action":"approve","review_id":pending["review_id"]}

    proof = Path(pending["previews"][-1]["path"])
    before = proof.read_bytes()
    proof.write_bytes(before+b"other final proof")
    with pytest.raises(AssemblyError,match="changed"):
        resume_group(state,review=decision)
    proof.write_bytes(before)
    assert (file_sha256(target),target.stat().st_ino)==prior

    chosen = observed["originals"][-1]
    raw = chosen.read_bytes()
    chosen.write_bytes(raw+b"wrong original")
    with pytest.raises(EngineError,match="source version"):
        resume_group(state,review=decision)
    chosen.write_bytes(raw)
    assert (file_sha256(target),target.stat().st_ino)==prior

    with patch.object(project_file,"_publish",side_effect=OSError("Injected pre-install signal")):
        with pytest.raises(OSError,match="Injected pre-install"):
            resume_group(state,review=decision)
    assert (file_sha256(target),target.stat().st_ino)==prior
    original = project_file._publish
    installed = []
    def lost(destination,stage,candidate,version):
        installed.append(destination)
        original(destination,stage,candidate,version)
        raise project_file.ProjectFileSaveUnconfirmed(candidate.receipt)
    with (patch.object(project_file,"_publish",lost),
          patch("sciplot_core.project_lifecycle.project_file_group_review.stage_review_previews",
                side_effect=AssertionError("Approval cannot render or re-pair"))):
        with pytest.raises(EngineError,match="exact review receipt"):
            resume_group(state,review=decision)
    assert installed==[target]
    saved = file_sha256(target),target.stat().st_ino
    assert saved!=prior
    moved = target.rename(root/"Moved exact comparison.sciplot")
    for source in (*reference["originals"],*observed["originals"]):
        source.rename(source.with_suffix(source.suffix+".offline"))
    recovered = _cli("task","group","inspect",state,"--recipient",moved)
    replayed = _cli("task","group","resume",state,"--review",
                    wire(root,"moved-replay",{**decision,"recipient":str(moved)}))
    assert recovered["status"]==replayed["status"]=="complete"
    assert recovered["result"]==replayed["result"]
    assert recovered["result"]["comparisons"]==pending["result"]["comparisons"]
    assert len(recovered["result"]["figures"])==9
    assert (file_sha256(moved),moved.stat().st_ino)==saved
