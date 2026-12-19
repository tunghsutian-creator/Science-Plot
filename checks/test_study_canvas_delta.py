"""Generation-checked, label-specific adjustments on synthetic projects."""

import json

import pytest

from sciplot_core.study import board, handle


def read(p, **args):
    return handle(p, dict(op="canvas", number="5", **args))


def move(p, generation, moves, **kwargs):
    return handle(
        p, dict(op="canvas", number="5", generation=generation, moves=moves, **kwargs)
    )


@pytest.fixture
def project(tmp_path):
    p = tmp_path / "test"
    handle(p, dict(op="init", title="Test"))
    (p / "收件箱" / "ref.png").write_bytes(b"original")
    g = handle(p, dict(op="sync"))["generation"]
    entry = dict(
        kind="figure",
        title="two",
        number="5",
        panels=[dict(label="d", text="left"), dict(label="e", text="right")],
        layout=["de"],
    )
    handle(p, dict(op="paper", entries=[entry], generation=g))
    return p


@pytest.fixture
def saved(project):
    d = read(project)
    asset = "收件箱/ref.png"
    left, right = d["tiles"]
    left.update(asset=asset, w=0.3245, crop=[0, 0.5057, 0.3245, 0.4943])
    right.update(asset=asset, x=0.3245, w=0.6755, crop=[0.3245, 0.5057, 0.6755, 0.4943])
    handle(
        project,
        dict(
            op="canvas",
            number="5",
            generation=d["generation"],
            tiles=[right, left],
            aspect=1.4,
            reference=asset,
        ),
    )
    return project


def test_preserve_attachments_and_order(saved):
    before = read(saved)
    compact = read(saved, compact=True)
    assert set(compact) == {"number", "generation", "tiles", "aspect", "outdated"}
    assert all(set(t) == {"label", "x", "y", "w", "h"} for t in compact["tiles"])
    assert compact["generation"] == before[
        "generation"
    ] and "ref.png" not in json.dumps(compact)
    assert before["tiles"][0]["crop"][-1] == 0.4943
    changes = [dict(label="d", x=0.6755), dict(label="e", x=0)]
    r = move(saved, compact["generation"], changes)
    assert r["saved"] and r["generation"] != before["generation"]
    after = read(saved, compact=False)
    right, left = before["tiles"]
    assert after == dict(
        before,
        generation=r["generation"],
        tiles=[right | changes[1], left | changes[0]],
    )
    assert move(saved, r["generation"], changes) == r
    with pytest.raises(board.Conflict):
        move(saved, compact["generation"], changes)
    assert read(saved) == after


def test_template(project):
    before = read(project)
    move(project, before["generation"], [dict(label="d", w=0.4, h=0.8, y=0.2)])
    after = read(project)
    assert after["tiles"][1] == before["tiles"][1]
    assert after["tiles"][0] == before["tiles"][0] | dict(w=0.4, h=0.8, y=0.2)


def test_requires_current_source(saved):
    (saved / "收件箱" / "ref.png").write_bytes(b"new")
    d = read(saved, compact=True)
    assert d["outdated"]
    with pytest.raises(ValueError, match="复核"):
        move(saved, d["generation"], [dict(label="e", x=0)])
    assert read(saved, compact=True) == d


@pytest.mark.parametrize(
    "bad",
    [
        dict(label="x", x=0),
        dict(label="d"),
        dict(x=0.1),
        dict(label=[], w=0.1),
        dict(label="d", x=0.6755001),
        dict(label="d", y=0.5),
        dict(label="d", w=True),
        dict(label="d", w=float("nan")),
        dict(label="d", h=0),
        dict(label="d", x=-0.5),
        dict(label="d", x=0, asset=""),
        dict(label="d", crop=[0, 0, 1, 1]),
        dict(label="e", x=0),
    ],
)
def test_atomic_failure(saved, bad):
    d = read(saved)
    with pytest.raises(ValueError):
        move(saved, d["generation"], [dict(label="e", x=0), bad])
    assert read(saved) == d


@pytest.mark.parametrize(
    "kw",
    [
        dict(compact="true"),
        dict(moves=[]),
        dict(moves={}),
        dict(moves=[dict(label="e", w=0.2)], reference=""),
        dict(moves=[dict(label="e", x=0)], tiles=[]),
        dict(moves=[dict(label="e", x=0)], compact=True),
    ],
)
def test_invalid_fields(saved, kw):
    d = read(saved)
    with pytest.raises(ValueError):
        read(saved, generation=d["generation"], **kw)
    assert read(saved) == d
