"""Project lifecycle checks using throwaway inputs and no external services."""

import json
from hashlib import sha256

import pytest

from sciplot_core.study import ENTRY, INDEX, PAGE, handle


def test_new_project_queue_rechecks_changed_contents(tmp_path):
    p = tmp_path / "one"
    report = handle(p, dict(op="init", title="空白"))
    assert report["files"] == report["unfiled"] == 0
    src = p / "收件箱/批1/试验.csv"
    src.parent.mkdir()
    src.write_text("time,value\n1,4\n")
    batch = handle(p, dict(op="inbox"))
    key = src.relative_to(p).as_posix()
    assert batch["total"] == 1 and batch["items"][0]["key"] == key
    request = dict(op="update", topic="拉伸", summary="待核", sources=[key])
    with pytest.raises(ValueError, match="generation"):
        handle(p, dict(request, generation=report["generation"]))
    handle(p, dict(request, generation=batch["generation"]))
    assert handle(p, dict(op="inbox"))["total"] == 0
    assert handle(p, dict(op="handoff", topic="拉伸", sources=True))["sources"]["items"] == [key]
    assert src.read_text() == "time,value\n1,4\n"
    src.write_text("time,value\n1,5\n")
    assert handle(p, dict(op="inbox"))["total"] == 1
    assert handle(p, dict(op="handoff", topic="拉伸"))["state"] == "review"


def test_upgrade_keeps_sources_and_receipts(tmp_path):
    p, source = tmp_path / "two", tmp_path / "inputs"
    source.mkdir()
    raw = source / "old.csv"
    raw.write_bytes(b"1,2")
    cfg = dict(op="init", title="two", roots={"old": str(source)},
               topics={"check": dict(summary="source", sources=["old/old.csv"])})
    first = handle(p, cfg)
    assert not (p / "收件箱").exists()
    second = handle(p, dict(op="enable_inbox", generation=first["generation"]))
    assert second["unfiled"] == 0 and second["files"] == 1
    saved = handle(p, dict(op="archive", generation=second["generation"],
                           topic="check", summary="test"))
    key = saved["receipt"]["path"]
    txt = (p / key).read_bytes()
    display = dict(op="caption", generation=saved["generation"], title="复核",
                   description="待核配方")
    with pytest.raises(ValueError, match="existing receipt"):
        handle(p, dict(display, receipt="../wrong"))
    handle(p, dict(display, receipt=key))
    assert (p / key).read_bytes() == txt and raw.read_bytes() == b"1,2"
    assert "复核" in (p / PAGE).read_text()


def test_entry_has_separate_examples_and_only_regenerates_owned_text(tmp_path):
    p = tmp_path / "three"
    handle(p, dict(op="init", title="three"))
    entry = p / ENTRY
    index = p / INDEX
    prev = json.loads(index.read_bytes())
    entry.write_bytes(b"old template")
    prev["outputs"][ENTRY] = sha256(entry.read_bytes()).hexdigest()
    index.write_text(json.dumps(prev))
    handle(p, dict(op="sync"))
    resume, handoff = [line for line in entry.read_text().splitlines()
                       if '"op":"resume"' in line or '"op":"handoff"' in line]
    assert "sources" not in resume and '"sources":true' in handoff
    entry.write_text("edited")
    assert handle(p, dict(op="sync"))["preserved_local_edits"] == [ENTRY]
    assert entry.read_text() == "edited"
