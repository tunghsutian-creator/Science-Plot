"""Study finish must preserve an independently verifiable native page release."""

from hashlib import sha256
from pathlib import Path
import sys

import pytest

from sciplot_core.current import dialogue, manuscript
from sciplot_core.current.snapshot import PROJECT_FILE
from test_study_curve_http import BOOK
from test_study_outputs import call
from test_study_page_project import page as page

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS page output")


@pytest.fixture
def task(page):
    folder, query, src = page
    linked = call(folder, "update", query, topic="整图", summary="核对", sources=[BOOK])
    active = call(folder, "begin", linked, topic="整图", goal="交接")
    work = Path(active["workdir"])
    (work / "说明.md").write_text("普通附件")
    return folder, active, src, work


def publish(src, work):
    bundle = work / "包"
    result = manuscript.run(src, publish_to=bundle)
    digest = sha256((bundle / "manifest.json").read_bytes()).hexdigest()
    assert result["manifest_sha256"] == digest
    return bundle, digest


def members(root):
    return {
        path.relative_to(root): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def finish(folder, active, **kwargs):
    return call(folder, "finish", active, status="done", summary="完成", **kwargs)


def test_resume_reopens_intact_page_and_keeps_regular_attachment(task):
    folder, active, src, work = task
    bundle, digest = publish(src, work)
    before = members(bundle)
    finish(folder, active, manifest_sha256=digest)
    assert not work.exists()
    src.rename(src.with_name("unavailable.sciplot"))
    state = call(folder, "resume")
    assert state["state"] == "done"
    assert state["manuscript"] == dict(directory="整页交接", manifest_sha256=digest)
    base = folder / state["folder"]
    assert (base / "处理结果/说明.md").read_text() == "普通附件"
    release = base / state["manuscript"]["directory"]
    assert members(release) == before
    verified = manuscript.verify_release(
        release, state["manuscript"]["manifest_sha256"]
    )
    assert verified["verified"] == 2 and verified["manifest_pinned"]
    assert dialogue.handle(release, dict(op="open"))["panels"] == ["Fig5a", "Fig5e"]


def test_plain_finish_does_not_require_a_manifest(task):
    folder, active, _, work = task
    (work / "附图.pdf").write_bytes(b"plain attachment")
    finish(folder, active)
    state = call(folder, "resume")
    assert "manuscript" not in state
    assert set(state["files"]["items"]) == {"处理结果/说明.md", "绘图/附图.pdf"}
    assert not work.exists()


@pytest.mark.parametrize(
    "fault",
    [
        "wrong_digest",
        "missing_manifest",
        "missing_project",
        "missing_book",
        "swapped_pdf",
        "linked_pdf",
    ],
)
def test_failed_handoff_keeps_drafts_and_can_retry(task, tmp_path, fault):
    folder, active, src, work = task
    bundle, digest = publish(src, work)
    expected = members(work)
    pdf = bundle / "figures/Fig5.pdf"
    supplied = digest
    if fault == "wrong_digest":
        supplied = "0" * 64
    elif fault == "missing_manifest":
        (bundle / "manifest.json").unlink()
    elif fault == "missing_project":
        (bundle / PROJECT_FILE).unlink()
    elif fault == "missing_book":
        (bundle / "source-data.xlsx").unlink()
    elif fault == "swapped_pdf":
        pdf.write_bytes(b"%PDF-1.7\nreplacement\n%%EOF\n")
    else:
        original = pdf.rename(tmp_path / "outside.pdf")
        pdf.symlink_to(original)
    draft = members(work)
    with pytest.raises(ValueError):
        finish(folder, active, manifest_sha256=supplied)
    assert members(work) == draft
    assert call(folder, "history")["total"] == 0
    if fault == "linked_pdf":
        assert pdf.is_symlink()
        pdf.unlink()
    for name, data in expected.items():
        if not (work / name).exists() or (work / name).read_bytes() != data:
            (work / name).write_bytes(data)
    resumed = call(folder, "resume")
    assert resumed["state"] == "draft" and Path(resumed["workdir"]) == work
    finish(folder, resumed, manifest_sha256=digest)
    assert call(folder, "resume")["manuscript"]["manifest_sha256"] == digest


def test_unpinned_read_keeps_structure_without_inventing_a_pin(task):
    folder, active, src, work = task
    bundle, digest = publish(src, work)
    finish(folder, active)
    state = call(folder, "resume", limit=1)
    info = state["manuscript"]
    assert info == dict(directory="整页交接", manifest_pinned=False)
    path = folder / state["folder"] / info["directory"]
    assert manuscript.verify_release(path, digest)["manifest_pinned"]
    assert not work.exists()


def test_pinned_finish_never_silently_downgrades_to_ordinary(task):
    folder, active, _, work = task
    for digest in [None, "", "a" * 64]:
        with pytest.raises(ValueError):
            finish(folder, active, manifest_sha256=digest)
    assert call(folder, "history")["total"] == 0
    assert (work / "说明.md").read_text() == "普通附件"


def test_bad_paths_cannot_become_manuscript_members(task):
    folder, active, src, work = task
    root, pin = publish(src, work)
    ledger = root / "internal/trace.xlsx"
    ledger.rename(root / ledger.name)
    with pytest.raises(ValueError):
        finish(folder, active, manifest_sha256=pin)
    assert (root / ledger.name).is_file()
    assert call(folder, "history")["total"] == 0
