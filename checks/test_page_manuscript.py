"""A native manuscript page must survive relocation as one editable figure."""

from hashlib import sha256
import json
import sys

from openpyxl import load_workbook
import pytest

from sciplot_core.current import dialogue, manuscript, project, service, study_page
from sciplot_core.current.snapshot import DeliveryError, PROJECT_FILE, open_source
from sciplot_core.study import handle
from test_study_page_project import page as page

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS page output")


def test_page_portable_and_live(page, tmp_path):
    folder, q, src = page
    doc, gen = project.read(src)
    out = tmp_path / "save-page"
    r = manuscript.run(src, publish_to=out, expected_generation=gen)
    digest = r["manifest_sha256"]
    assert r["verified"] == 2 and not r["source_verified"]
    assert r["publication"]["embedded_images"] == 2
    assert r["publication"]["sheets"] == {"Figure 5": ["Fig5a", "Fig5e"]}
    root = out.rename(tmp_path / "moved")
    assert manuscript.run(src, verify=root, manifest_sha256=digest)["verified"] == 2
    src.rename(src.with_name("unavailable.sciplot"))
    assert not manuscript.verify_release(root)["manifest_pinned"]
    result = manuscript.verify_release(root, digest)
    assert result["manifest_pinned"] and result["generation"] == gen
    assert project.read(result["project_file"]) == (doc, gen)
    live = dict(q, check=str(root), manifest_sha256=digest)
    assert handle(folder, live)["delivery_verified"]
    for bad in (None, "", "0" * 64):
        with pytest.raises(ValueError):
            handle(folder, dict(live, manifest_sha256=bad))
    with pytest.raises(ValueError):
        handle(folder, dict(live, delivery={}))
    with pytest.raises(ValueError):
        handle(folder, live, browser=True)
    with pytest.raises(ValueError):
        open_source(root)
    selected = dialogue.handle(root, dict(op="open", panel="Fig5e"))
    out = tmp_path / "edited"
    req = dict(op="adjust", ref=selected["ref"], edits={"y.max": 300})
    with pytest.raises(ValueError):
        dialogue.handle(root, dict(req, out=str(root / "overwrite")))
    assert not (root / "overwrite").exists()
    dialogue.handle(root, dict(req, out=str(out)))
    changed = out / "Paper.sciplot"
    assert project.read(changed)[1] != gen
    with pytest.raises(DeliveryError):
        manuscript.run(changed, verify=root, manifest_sha256=digest)
    assert manuscript.verify_release(root, digest)["generation"] == gen
    with pytest.raises(ValueError):
        service.export(root, tmp_path / "bad", plot_id=doc["figures"][0]["plot_id"])
    assert not (tmp_path / "bad").exists()
    export = tmp_path / "export"
    service.export(root, export, expected_generation=gen, with_data=True)
    assert (export / "figure.data.json").read_bytes() == (
        root / "internal/figure.data.json"
    ).read_bytes()


@pytest.mark.parametrize(
    "member",
    [
        "figures/Fig5.pdf",
        PROJECT_FILE,
        "source-data.xlsx",
        "internal/trace.xlsx",
        "internal/figure.data.json",
    ],
)
def test_members_pinned(page, tmp_path, member):
    _, _, src = page
    root = tmp_path / "release"
    digest = manuscript.run(src, output_dir=root)["manifest_sha256"]
    file = root / member
    original = file.rename(tmp_path / "original")
    file.symlink_to(original)
    with pytest.raises(ValueError):
        manuscript.verify_release(root, digest)
    file.unlink()
    file.write_bytes(b"wrong")
    with pytest.raises(ValueError):
        manuscript.verify_release(root, digest)


def test_publication_fails_closed(page, tmp_path, monkeypatch):
    _, _, src = page
    root = tmp_path / "handoff"
    with pytest.raises(project.Conflict):
        manuscript.run(src, publish_to=root, expected_generation="stale")
    with pytest.raises(ValueError):
        manuscript.run(src, publish_to=root, since=src.parent)
    with pytest.raises(ValueError):
        manuscript.run(src, publish_to=root, manifest_sha256="old")
    assert not root.exists()
    before = manuscript.run(src, publish_to=root)
    with pytest.raises(FileExistsError):
        manuscript.run(src, output_dir=root)
    render = study_page.render

    def mid_edit(*args, **kwargs):
        result = render(*args, **kwargs)
        with (root / "manifest.json").open("ab") as f:
            f.write(b" ")
        return result

    monkeypatch.setattr(study_page, "render", mid_edit)
    for action in (
        lambda dst: manuscript.run(root, publish_to=dst),
        lambda dst: service.export(root, dst),
    ):
        dest = tmp_path / "blocked"
        with pytest.raises(project.Conflict):
            action(dest)
        assert not dest.exists()
    with pytest.raises(DeliveryError):
        manuscript.verify_release(root, before["manifest_sha256"])


def test_rehashed_workbook_not_current(page, tmp_path):
    _, _, src = page
    root = tmp_path / "wrong"
    saved = manuscript.run(src, output_dir=root)
    file = root / "source-data.xlsx"
    book = load_workbook(file)
    book.active["A7"] = "=1+1"
    book.save(file)
    book.close()
    m = root / "manifest.json"
    state = json.loads(m.read_bytes())
    state["files"][file.name] = sha256(file.read_bytes()).hexdigest()
    m.write_bytes(project.encode(state))
    with pytest.raises(DeliveryError):
        manuscript.verify_release(root, saved["manifest_sha256"])
    with pytest.raises(ValueError, match="formula|mismatch"):
        manuscript.verify_release(root)


def test_reject_single_selection_mixed_sources_and_unlisted_files(page, tmp_path):
    _, _, src = page
    doc, _ = project.read(src)
    single = project.new()
    single["figures"] = doc["figures"][:1]
    path = tmp_path / "panel.sciplot"
    project.save(path, single)
    request = tmp_path / "request.json"
    request.write_bytes(
        project.encode(
            dict(
                projects=[
                    dict(file=str(src), project_id=doc["project_id"]),
                    dict(file=str(path), project_id=single["project_id"]),
                ]
            )
        )
    )
    root = tmp_path / "release"
    for source in (path, request):
        with pytest.raises(ValueError):
            manuscript.run(source, output_dir=root)
        assert not root.exists()
    proof = manuscript.run(src, output_dir=root)
    (root / "internal/old.xlsx").write_bytes(b"unlisted")
    with pytest.raises(DeliveryError) as error:
        manuscript.verify_release(root, proof["manifest_sha256"])
    assert error.value.issues == [dict(file="internal/old.xlsx", issue="file_mismatch")]
