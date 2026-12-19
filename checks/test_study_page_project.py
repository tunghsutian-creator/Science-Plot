"""Move a whole page without losing neighboring panels or silently changing inputs."""

import json
import sys

import pytest

from sciplot_core.current import project, dialogue, service
from sciplot_core.study import handle
from test_study_curve_http import BOOK, _rows, _study
from test_study_local_selection import fingerprint

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS PDF output")


@pytest.fixture
def page(tmp_path):
    folder = _study(tmp_path, _rows())
    before = fingerprint(folder)
    query = dict(
        op="page_project",
        number="5",
        generation=handle(folder, dict(op="trace", number="5"))["generation"],
    )
    out = tmp_path / "save"
    handle(folder, dict(query, out=str(out)))
    assert fingerprint(folder) == before
    other = tmp_path / "copy"
    other.mkdir()
    src = out.rename(other / "moved") / "Paper.sciplot"
    return folder, query, src


def test_page_roundtrip(page, tmp_path):
    folder, q, src = page
    start = dialogue.handle(src, dict(op="open"))
    assert start["panels"] == ["Fig5a", "Fig5e"]
    assert handle(folder, dict(q, check=str(src)))["verified"]
    with pytest.raises(ValueError):
        handle(folder, dict(q, op="panel_project", label="a", check=str(src)))
    with pytest.raises(ValueError):
        handle(folder, dict(q, check=str(src)), browser=True)
    with pytest.raises(ValueError):
        handle(folder, dict(q, generation="old", check=str(src)))
    original = project.read(src)
    ref = dialogue.handle(src, dict(op="open", panel="Fig5e"))["ref"]
    file = src
    for i, edits in enumerate(
        [
            {"tile": {"x": 0.55, "w": 0.4}, "y.max": 300, "y.split": True},
            {"tile": "auto", "y.max": "auto", "y.split": "auto"},
        ]
    ):
        out = tmp_path / str(i)
        r = dialogue.handle(file, dict(op="adjust", ref=ref, edits=edits, out=str(out)))
        file = out / "Paper.sciplot"
        with pytest.raises(project.Conflict):
            dialogue.handle(file, dict(op="get", ref=ref, fields=["y.max"]))
        ref = r["ref"]
        doc, gen = project.read(file)
        assert doc["figures"][0] == original[0]["figures"][0]
        assert r["page"]["split_y"] == (["e"] if not i else [])
        assert r["page"]["tiles"][1]["x"] == (0.55 if not i else 0.5)
        assert handle(folder, dict(q, check=str(file)))["verified"]
        assert r["project_generation"] == gen
    assert doc["study_page"] == original[0]["study_page"]
    assert doc["figures"][1]["spec"] == original[0]["figures"][1]["spec"]
    dst = tmp_path / "export"
    service.export(file, dst, expected_generation=gen, tiff=True, with_data=True)
    assert len(json.loads((dst / "figure.data.json").read_text())["figures"]) == 2
    assert (dst / "figure.tiff").is_file()
    assert original == project.read(src)


@pytest.mark.parametrize(
    "edit",
    [
        {"tile": {"x": 0.49}},
        {"tile": {"h": 2}},
        {"tile": {"label": "a"}},
        {"tile": {}},
        {"y.split": 1},
        {"y.max": 19},
    ],
)
def test_failed_page_edit_is_private(page, tmp_path, edit):
    _, _, src = page
    dest = tmp_path / "reject"
    ref = dialogue.handle(src, dict(op="open", panel="Fig5e"))["ref"]
    with pytest.raises(ValueError):
        dialogue.handle(src, dict(op="adjust", ref=ref, edits=edit, out=str(dest)))
    assert not dest.exists()


@pytest.mark.parametrize(
    "field", ["missing", "moved", "duplicate", "source", "binding", "extra"]
)
def test_integrity(page, field):
    _, _, src = page
    doc, _ = project.read(src)
    meta = doc["study_page"]
    if field == "missing":
        doc["figures"].pop()
    if field == "moved":
        meta["baseline"][0]["w"] = 0.35
    if field == "duplicate":
        meta["tiles"][1]["label"] = "a"
    if field == "source":
        doc["figures"][1]["datasets"]["source:0"]["columns"]["y"]["values"][0] += 1
    if field == "binding":
        meta["binding"] = "0" * 64
    if field == "extra":
        meta["custom"] = True
    with pytest.raises(ValueError):
        project.unpack(project.pack(doc)[0])


def test_modified_source_rejected(page, tmp_path):
    folder, q, src = page
    with (folder / BOOK).open("ab") as f:
        f.write(b"changed")
    with pytest.raises(ValueError):
        handle(folder, dict(q, check=str(src)))
    dest = tmp_path / "reject"
    with pytest.raises(ValueError):
        handle(folder, dict(q, out=str(dest)))
    assert not dest.exists()


@pytest.mark.parametrize(
    "edits",
    [
        {"tile": {"x": 0.55, "w": 0.4}},
        {"y.split": True},
        {"legend.visible": False},
        {"y.max": 300},
    ],
)
def test_selected_hash_skips_only_its_own_appearance(page, tmp_path, edits):
    _, _, src = page
    first = dialogue.handle(src, dict(op="open", panel="Fig5a"))
    selected = dialogue.handle(src, dict(op="open", panel="Fig5e"))
    dest = tmp_path / "change"
    reply = dialogue.handle(
        src, dict(op="adjust", ref=selected["ref"], edits=edits, out=str(dest))
    )
    new = dest / "Paper.sciplot"
    again = dialogue.handle(new, dict(op="open", ref=reply["ref"]))
    peer = dialogue.handle(new, dict(op="open", panel="Fig5a"))
    assert (
        selected["scientific_hash"]
        == again["scientific_hash"]
        == reply["scientific_hash"]
    )
    assert reply["other_panels_unchanged"] is True
    assert (
        selected["other_panels_hash"]
        == again["other_panels_hash"]
        == reply["other_panels_hash"]
    )
    assert first["other_panels_hash"] != peer["other_panels_hash"]
    assert first["scientific_hash"] == peer["scientific_hash"]
    assert again["split_y"] == ("y.split" in edits)
    assert again["tile"]["x"] == (0.55 if "tile" in edits else 0.5)
    assert "datasets" not in again
    assert all("presentation_hash" in item for item in service.inspect(new)["figures"])


def test_hash_reflects_position_and_split_without_relying_on_revision(page):
    from copy import deepcopy
    from sciplot_core.current.study_page import other_panels_hash

    _, _, src = page
    doc, _ = project.read(src)
    a, e = doc["figures"]
    before = other_panels_hash(doc, a)
    for change in ("tile", "split"):
        copy = deepcopy(doc)
        if change == "tile":
            copy["study_page"]["tiles"][1]["w"] = 0.4
        else:
            copy["study_page"]["split_y"] = ["e"]
        reread, _ = project.unpack(project.pack(copy)[0])
        assert before != other_panels_hash(reread, a)
        assert other_panels_hash(reread, e) == other_panels_hash(doc, e)
