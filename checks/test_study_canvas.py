"""A draft stores placements and evidence keys, never pixels or external paths."""

from pathlib import Path

import pytest

from sciplot_core.study import handle, board


@pytest.fixture
def project(tmp_path):
    p = tmp_path / "Paper"
    handle(p, dict(op="init", title="Canvas"))
    (p / "收件箱" / "a.png").write_bytes(b"test")
    g = handle(p, dict(op="sync"))["generation"]
    handle(
        p,
        dict(
            op="paper",
            entries=[
                dict(
                    kind="figure",
                    number="1",
                    title="draft",
                    panels=[dict(label="a", text="A"), dict(label="b", text="B")],
                    layout=["ab"],
                )
            ],
            generation=g,
        ),
    )
    return p


def read(p):
    return handle(p, dict(op="canvas", number="1"))


def request(p):
    draft = read(p)
    return {
        k: draft[k] for k in ("aspect", "tiles", "number", "reference", "generation")
    } | dict(op="canvas")


def test_canvas_revision_and_stale(project):
    p = project
    r = request(p)
    assert r["tiles"][1]["x"] == 0.5
    r["tiles"][1].update(w=0.4, asset="收件箱/a.png", crop=[0.5, 0, 0.5, 1])
    g = handle(p, r)["generation"]
    assert g != r["generation"]
    with pytest.raises(board.Conflict):
        handle(p, r)
    assert read(p)["tiles"] == r["tiles"]
    assert not read(p)["outdated"]
    assert "canvas" not in handle(p, dict(op="paper", number="1"))["items"][0]
    (p / "收件箱" / "a.png").write_bytes(b"new")
    assert read(p)["outdated"]
    handle(
        p,
        dict(
            op="paper",
            generation=read(p)["generation"],
            entries=[
                dict(
                    kind="figure",
                    number="1",
                    title="new",
                    panels=[dict(label="c", text="new")],
                )
            ],
        ),
    )
    d = read(p)
    assert (
        d["outdated"] and d["tiles"][0]["asset"] == "" and d["tiles"][0]["label"] == "c"
    )


@pytest.mark.parametrize(
    "change",
    [
        dict(label="b"),
        dict(asset="/tmp/image.jpg"),
        dict(asset="收件箱/../untitled.png"),
        dict(asset="收件箱/unlisted.png"),
        dict(asset="成果/a.pdf"),
        dict(asset="收件箱/a.svg"),
        dict(label=None),
        dict(extra="unknown"),
        dict(w=False),
        dict(w=0),
        dict(x=-1),
        dict(x=0.55),
        dict(h=float("inf")),
        dict(crop=[0, 0.4, 0.7, 0.8]),
    ],
)
def test_invalid_tiles(project, change):
    r = request(project)
    r["tiles"][0].update(change)
    with pytest.raises(ValueError):
        handle(project, r)
    assert read(project)["generation"] == r["generation"]


def test_archived_key(project):
    p = project
    g = read(p)["generation"]
    s = handle(
        p, dict(op="update", generation=g, topic="t", summary="test", sources=[])
    )
    active = handle(
        p, dict(op="begin", generation=s["generation"], topic="t", goal="draw")
    )
    (Path(active["workdir"]) / "01.pdf").write_bytes(b"test")
    handle(
        p,
        dict(
            op="finish", generation=active["generation"], status="done", summary="saved"
        ),
    )
    name = str(next((p / "成果").rglob("*.pdf")).relative_to(p))
    r = request(p)
    r["reference"] = name
    handle(p, r)
    assert read(p)["reference"] == name and not read(p)["outdated"]
