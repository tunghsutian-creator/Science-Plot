"""Only the two public files of the pinned page may leave a local review copy."""

from hashlib import sha256
import json
import subprocess
import sys

import pytest

from sciplot_core.current import manuscript, project, study_page
from sciplot_core.study import INDEX, handle
from test_study_local_selection import fingerprint
from test_study_page_project import page as page

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS page output")

PDF = "figures/Fig5.pdf"
BOOK = "source-data.xlsx"


def _request(live, action, directory):
    return dict(live, submission=dict(action=action, directory=str(directory)))


def _reject_bad_requests(folder, live, target):
    export = _request(live, "export", target)
    unpinned = export.copy()
    del unpinned["manifest_sha256"]
    for request in (
        unpinned,
        dict(export, manifest_sha256="0" * 64),
        dict(export, generation="stale"),
        dict(export, op="panel_project", label="a"),
        dict(export, delivery={}),
        dict(live, submission=None),
        dict(live, submission="plan"),
        dict(live, submission={"action": "export"}),
        dict(live, submission={"action": "check", "directory": ""}),
        _request(live, "plan", target),
        _request(live, "send", target),
        dict(
            live, submission=dict(export["submission"], files=["internal/trace.xlsx"])
        ),
    ):
        with pytest.raises(ValueError):
            handle(folder, request)
    with pytest.raises(ValueError):
        handle(folder, export, browser=True)
    assert not target.exists()


def _reject_wrong_selection(folder, live, target, review, src):
    check = _request(live, "check", target)
    for extra in (".DS_Store", "figures/.debug", "S6-draft.json", "manifest.json"):
        path = target / extra
        path.write_bytes(b"not for publication")
        with pytest.raises(ValueError):
            handle(folder, check)
        path.unlink()

    # Another genuine rendering of the same data, with a different layout.
    doc, _ = project.read(src)
    doc["study_page"]["split_y"] = ["e"]
    other_pdf, _ = study_page.render(doc)
    trace = (review / "internal/trace.xlsx").read_bytes()
    for name, substitute in ((PDF, other_pdf), (BOOK, trace)):
        path = target / name
        original = path.rename(target.parent / path.name)
        assert original.read_bytes() != substitute
        with pytest.raises(ValueError):
            handle(folder, check)
        path.write_bytes(substitute)
        with pytest.raises(ValueError):
            handle(folder, check)
        path.unlink()
        for link in (path.hardlink_to, path.symlink_to):
            link(original)
            with pytest.raises(ValueError):
                handle(folder, check)
            path.unlink()
        original.rename(path)

    alias = target.parent / "shortcut"
    alias.symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError):
        handle(folder, _request(live, "check", alias))
    figures = target / "figures"
    originals = figures.rename(target.parent / "originals-away")
    figures.symlink_to(originals, target_is_directory=True)
    with pytest.raises(ValueError):
        handle(folder, check)
    figures.unlink()
    originals.rename(figures)
    assert handle(folder, check)["submission"]["verified"] is True


def test_pinned_public_selection(page, tmp_path):
    folder, q, src = page
    # Add an external source to the inbox-only fixture to test both boundaries.
    originals = tmp_path / "Originals"
    originals.mkdir()
    index = folder / INDEX
    data = json.loads(index.read_text())
    data["config"]["roots"]["raw"] = str(originals)
    index.write_text(json.dumps(data))
    generation = handle(folder, dict(op="trace", number="5"))["generation"]
    review = tmp_path / "review"
    pin = manuscript.run(src, output_dir=review)["manifest_sha256"]
    live = dict(q, check=str(review), generation=generation, manifest_sha256=pin)
    expected = {p: sha256((review / p).read_bytes()).hexdigest() for p in (PDF, BOOK)}
    before = fingerprint(folder), fingerprint(review)
    candidate = tmp_path / "candidate"
    moved = tmp_path / "moved"
    for action, req in (
        ("plan", dict(live, submission={"action": "plan"})),
        ("export", _request(live, "export", candidate)),
        ("check", _request(live, "check", moved)),
    ):
        result = handle(folder, req)["submission"]
        assert result["files"] == expected
        assert result["submission_ready"] is False and result["submitted"] is False
        assert str(tmp_path) not in json.dumps(result)
        if action != "plan":
            assert result["verified"] is True
        if action == "export":
            assert {
                p.relative_to(candidate).as_posix() for p in candidate.rglob("*")
            } == {"figures", PDF, BOOK}
            for name in expected:
                assert not (candidate / name).samefile(review / name)
                assert (candidate / name).read_bytes() == (review / name).read_bytes()
            candidate.rename(moved)

    _reject_bad_requests(folder, live, candidate)
    saved = fingerprint(moved)
    with pytest.raises((OSError, ValueError)):
        handle(folder, _request(live, "export", moved))
    assert fingerprint(moved) == saved
    alias = tmp_path / "link"
    alias.symlink_to(tmp_path, target_is_directory=True)
    for parent in (folder, originals, review, alias):
        dest = parent / "forbidden"
        with pytest.raises((OSError, ValueError)):
            handle(folder, _request(live, "export", dest))
        assert not dest.exists()
    case_alias = tmp_path / "ORIGINALS"
    if case_alias.exists() and case_alias.samefile(originals):
        with pytest.raises((OSError, ValueError)):
            handle(folder, _request(live, "export", case_alias / "forbidden"))
    assert not list(originals.iterdir())
    _reject_wrong_selection(folder, live, moved, review, src)
    assert before == (fingerprint(folder), fingerprint(review))


@pytest.mark.parametrize(
    "bad",
    [
        r"C:\Users\x\file.csv",
        "file%3A%2F%2F%2FUsers%2Fx",
        "/Volumes/disk/file",
        "~/notes",
        r"\\Mac\share\data",
        "待补数据",
        "../review.csv",
        "/Library/notes.pdf",
        "S6_TBD",
        "TBD",
        "internal/trace.xlsx",
    ],
)
def test_review_labels(bad):
    from sciplot_core.current.public_content import _label

    with pytest.raises(ValueError):
        _label(bad)
    _label("Stress (N/mm²)")


def test_private_information_precedes_the_pin(page, tmp_path):
    """A correct receipt can cover an unsafe workbook or a PDF with extra metadata."""
    from zipfile import ZipFile
    from sciplot_core.current.snapshot import DeliveryError

    folder, q, src = page
    review = tmp_path / "review"
    manuscript.run(src, output_dir=review)
    manifest = review / "manifest.json"
    original = json.loads(manifest.read_bytes())
    for name in (BOOK, PDF):
        path = review / name
        saved = path.read_bytes()
        marker = b"/Users/example/review"
        if name == PDF:
            path.write_bytes(saved + b"\n% " + marker + b"\n")
        else:
            with ZipFile(path, "a") as z:
                z.comment = marker
        state = dict(
            original,
            files={**original["files"], name: sha256(path.read_bytes()).hexdigest()},
        )
        if name == PDF:
            state["pdf_sha256"] = state["files"][name]
        manifest.write_text(json.dumps(state))
        pin = sha256(manifest.read_bytes()).hexdigest()
        live = dict(q, check=str(review), manifest_sha256=pin)
        assert handle(folder, live)["delivery_verified"]
        with pytest.raises(DeliveryError) as err:
            handle(folder, _request(live, "export", tmp_path / "bad"))
        assert err.value.issues[0]["file"] == name
        assert err.value.issues[0]["issue"].startswith("non_public_")
        assert not (tmp_path / "bad").exists()
        path.write_bytes(saved)


def test_edit_during_reproduction(page, tmp_path, monkeypatch):
    from sciplot_core.current import public_content

    folder, q, src = page
    review = tmp_path / "review"
    pin = manuscript.run(src, output_dir=review)["manifest_sha256"]
    live = dict(q, check=str(review), manifest_sha256=pin)
    verify = public_content.verify

    def replace_book(*args):
        verify(*args)
        (review / BOOK).write_bytes(b"replaced during preflight")

    monkeypatch.setattr(public_content, "verify", replace_book)
    with pytest.raises(ValueError):
        handle(folder, _request(live, "export", tmp_path / "out"))
    assert not (tmp_path / "out").exists()
    assert not list(tmp_path.glob(".sciplot-candidate-*"))


def test_finder_metadata_and_unfinished_outline(page, tmp_path):
    folder, q, src = page
    review = tmp_path / "review"
    pin = manuscript.run(src, output_dir=review)["manifest_sha256"]
    live = dict(q, check=str(review), manifest_sha256=pin)
    dest = tmp_path / "external"
    handle(folder, _request(live, "export", dest))
    for path in (dest, dest / "figures", dest / BOOK):
        attr = "org.sciplot.private"
        subprocess.run(
            ["/usr/bin/xattr", "-w", attr, "/Users/example/notes", path], check=True
        )
        with pytest.raises(ValueError):
            handle(folder, _request(live, "check", dest))
        subprocess.run(["/usr/bin/xattr", "-d", attr, path], check=True)
    index = folder / INDEX
    current = json.loads(index.read_bytes())
    current["config"]["paper"][0]["note"] = "仅供内审，统计方法待补"
    index.write_text(json.dumps(current))
    live["generation"] = handle(folder, dict(op="trace", number="5"))["generation"]
    work = tmp_path / "draft"
    handle(folder, dict(q, generation=live["generation"], out=str(work)))
    review = tmp_path / "draft_review"
    pin = manuscript.run(work / "Paper.sciplot", output_dir=review)["manifest_sha256"]
    live.update(manifest_sha256=pin, check=str(review))
    assert handle(folder, live)["delivery_verified"]
    with pytest.raises(ValueError, match="提纲"):
        handle(folder, _request(live, "export", tmp_path / "held"))
    assert not (tmp_path / "held").exists()
