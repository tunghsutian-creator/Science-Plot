"""Preview checks its own evidence. Acceptance still reconciles the entire study."""

import json
import os

import pytest

from sciplot_core.study import INDEX, board, handle, inventory

OUTLINE = "inputs/set/outline.csv"
RELATED = "inputs/set/table.csv"
ASSET = "收件箱/images/panel.png"


@pytest.fixture
def scene(tmp_path):
    src = tmp_path / "inputs"
    (src / "set").mkdir(parents=True)
    for filename in ("outline.csv", "table.csv", "unrelated.csv"):
        (src / "set" / filename).write_bytes(b"data")
    p = tmp_path / "study"
    handle(
        p,
        dict(
            op="init",
            title="Preview",
            inbox=True,
            roots={"inputs": str(src)},
            topics={
                "test": dict(summary="other", sources=["inputs/set/unrelated.csv"])
            },
            links={OUTLINE: dict(related=RELATED)},
        ),
    )
    (p / ASSET).parent.mkdir()
    (p / ASSET).write_bytes(b"asset")
    g = handle(p, dict(op="sync"))["generation"]
    attachment = tmp_path / "archive.png"
    attachment.write_bytes(b"archived")
    saved = handle(
        p,
        dict(
            op="archive",
            topic="test",
            generation=g,
            files=[str(attachment)],
            summary="test",
        ),
    )
    ref = saved["receipt"]["files"][0]["path"]
    r = handle(
        p,
        dict(
            op="paper",
            generation=saved["generation"],
            entries=[
                dict(
                    kind="figure",
                    number="5",
                    title="figure",
                    refs=[OUTLINE],
                    panels=[dict(label=x, text=x) for x in "de"],
                )
            ],
        ),
    )
    tiles = handle(p, dict(op="canvas", number="5"))["tiles"]
    tiles[0]["asset"] = ASSET
    c = handle(
        p,
        dict(
            op="canvas",
            number="5",
            generation=r["generation"],
            reference=ref,
            aspect=1.5,
            tiles=tiles,
        ),
    )
    query = dict(
        op="selection",
        number="5",
        action="preview",
        generation=c["generation"],
        labels=["d"],
        moves=[dict(label="d", w=0.4)],
    )
    return p, query, p / ref


def test_preview_hashes_only_the_current_sources(scene, monkeypatch):
    p, q, _ = scene
    original = inventory.hash_entry
    visited = []

    def record(parent, name, st):
        visited.append(name)
        return original(parent, name, st)

    monkeypatch.setattr(inventory, "hash_entry", record)
    monkeypatch.setattr(
        inventory, "scan", lambda *_: pytest.fail("scanned the entire inventory")
    )
    before = (p / INDEX).stat().st_mtime_ns
    assert handle(p, q, browser=True)["moves"] == q["moves"]
    assert sorted(visited) == ["outline.csv", "panel.png", "table.csv"]
    assert (p / INDEX).stat().st_mtime_ns == before


def test_unrelated_addition_blocks_acceptance(scene):
    p, q, _ = scene
    (p / "收件箱/new.txt").write_bytes(b"new")
    before = (p / INDEX).read_bytes()
    assert handle(p, q, browser=True)["moves"] == q["moves"]
    with pytest.raises(board.Conflict):
        handle(p, q | dict(action="accept"), browser=True)
    assert (p / INDEX).read_bytes() == before


@pytest.mark.parametrize("key", [OUTLINE, RELATED, ASSET])
def test_refuse_replaced_source_even_at_same_size_and_mtime(scene, key):
    p, q, _ = scene
    path = (p if key == ASSET else p.parent) / key
    stamp = path.stat()
    path.write_bytes(b"x" * stamp.st_size)
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    with pytest.raises(board.Conflict):
        handle(p, q, browser=True)


def test_nested_source_replaced_by_symlink(scene):
    p, q, _ = scene
    path = (p / ASSET).parent
    relocated = path.rename(p / "moved")
    path.symlink_to(relocated, target_is_directory=True)
    with pytest.raises(board.Conflict):
        handle(p, q, browser=True)


@pytest.mark.parametrize("name", ["archive.png", "回执.md", "记录.json"])
def test_archived_reference_must_still_verify(scene, name):
    p, q, asset = scene
    path = asset if name == asset.name else asset.parent.parent / name
    assert path.exists()
    path.write_bytes(b"changed!")
    with pytest.raises(ValueError):
        handle(p, q, browser=True)


def test_generation_is_verified_against_published_layout(scene):
    p, q, _ = scene
    data = json.loads((p / INDEX).read_text())
    data["config"]["canvases"]["5"]["aspect"] = 1.8
    (p / INDEX).write_text(json.dumps(data))
    with pytest.raises(board.Conflict):
        handle(p, q, browser=True)


def test_old_request_after_outline_edit(scene):
    p, q, _ = scene
    handle(
        p,
        dict(
            op="paper",
            generation=q["generation"],
            entries=[dict(kind="figure", number="5", title="changed")],
        ),
    )
    with pytest.raises(board.Conflict):
        handle(p, q, browser=True)
