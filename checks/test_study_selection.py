"""Browser-only selections are ephemeral until the user accepts them."""

from io import BytesIO
import json
from types import SimpleNamespace

import pytest

from sciplot_core.cli import entrypoint
from sciplot_core.study import ENTRY, INDEX, OPS, PAGE, board, canvas, handle

ASSET = "收件箱/series.pdf"
SWAP = [dict(label="d", x=0.5), dict(label="e", x=0)]


def read(p):
    return handle(p, dict(op="discuss", number="5"), browser=True)


def snapshot(p):
    return {
        k: ((p / k).stat().st_mtime_ns, (p / k).read_bytes())
        for k in (INDEX, ENTRY, PAGE, ASSET)
    }


def request(state, **options):
    return (
        dict(
            op="selection",
            number="5",
            action="preview",
            generation=state["generation"],
            labels=["d", "e"],
            moves=SWAP,
        )
        | options
    )


@pytest.fixture
def project(tmp_path):
    p = tmp_path / "Paper"
    handle(p, dict(op="init", title="Selection"))
    (p / ASSET).write_bytes(b"first")
    g = handle(p, dict(op="sync"))["generation"]
    entries = [
        dict(
            kind="figure",
            number="5",
            title="three panels",
            panels=[dict(label=k, text=k.upper()) for k in "ade"],
            layout=["a", "de"],
        ),
        dict(kind="figure", number="S1", title="single"),
    ]
    r = handle(p, dict(op="paper", generation=g, entries=entries))
    tiles = read(p)["canvas"]["tiles"][::-1]
    tiles[0].update(asset=ASSET, crop=[0.25, 0, 0.75, 1])
    tiles[1].update(asset=ASSET, crop=[0, 0, 0.25, 1])
    handle(
        p,
        dict(
            op="canvas",
            number="5",
            reference=ASSET,
            generation=r["generation"],
            aspect=1.64,
            tiles=tiles,
        ),
    )
    return p


def test_preview_then_accept(project):
    p = project
    before = read(p)
    old = snapshot(p)
    query = request(before, moves=[dict(label="d", x=0.500000001), SWAP[1]])
    preview = handle(p, query, browser=True)
    assert preview == dict(number="5", generation=before["generation"], moves=SWAP)
    assert old == snapshot(p)
    assert read(p) == before
    accept = query | dict(action="accept", moves=preview["moves"])
    saved = handle(p, accept, browser=True)
    assert saved == read(p)
    assert saved["generation"] != before["generation"]
    assert saved["discussion"] is None
    assert "discussions" not in json.loads((p / INDEX).read_text())["config"]
    expected = {"d": SWAP[0], "e": SWAP[1], "a": {}}
    assert saved["canvas"] == before["canvas"] | dict(
        tiles=[t | expected[t["label"]] for t in before["canvas"]["tiles"]]
    )
    assert (p / ASSET).read_bytes() == b"first"
    for r in (query, accept):
        with pytest.raises(board.Conflict):
            handle(p, r, browser=True)


def test_reject_invalid_selection_without_writing(project):
    p = project
    r = request(read(p))
    old = snapshot(p)
    assert "selection" not in OPS
    for action in ("preview", "accept"):
        query = r | dict(action=action)
        with pytest.raises(ValueError, match="Unknown study operation"):
            handle(p, query)
        for key in query.keys() - {"op"}:
            with pytest.raises(ValueError):
                handle(p, {k: v for k, v in query.items() if k != key}, browser=True)
        for bad in (
            dict(action="reply"),
            dict(browser=True),
            dict(id="fake"),
            dict(tiles=[]),
            dict(labels=[]),
            dict(labels=["d", "d"]),
            dict(labels=["d", "z"]),
            dict(labels=["d"]),
            dict(moves=[]),
            dict(moves=[dict(label="a", w=0.9)]),
            dict(moves=[dict(label="d", x=0.000000001)]),
            dict(moves=[dict(label="d", x=0.6)]),
            dict(moves=[dict(label="d", y=0)]),
            dict(moves=[dict(label="d", x=0.25)]),
            dict(moves=[dict(label="d", w=0.4, asset="")]),
            dict(moves=[dict(label="d", w=0.4), dict(label="d", w=0.3)]),
        ):
            with pytest.raises(ValueError):
                handle(p, query | bad, browser=True)
    assert snapshot(p) == old


def test_open_discussion_blocks_both_actions(project):
    p = project
    ask = dict(
        op="discuss",
        number="5",
        action="ask",
        labels=["d", "e"],
        text="swap?",
        generation=read(p)["generation"],
    )
    pending = handle(p, ask, browser=True)
    command = dict(op="discuss", number="5", id=pending["discussion"]["id"])

    def blocked(d):
        old = snapshot(p)
        for action in ("preview", "accept"):
            with pytest.raises(board.Conflict):
                handle(p, request(d, action=action), browser=True)
        assert snapshot(p) == old

    blocked(pending)
    proposal = handle(
        p,
        command
        | dict(
            action="reply", generation=pending["generation"], moves=SWAP, text="yes"
        ),
        browser=True,
    )
    blocked(proposal)
    closed = handle(
        p,
        command | dict(action="dismiss", generation=proposal["generation"]),
        browser=True,
    )
    stored = json.loads((p / INDEX).read_text())["config"]["discussions"]
    result = handle(p, request(closed, action="accept"), browser=True)
    assert result == read(p)
    assert result["discussion"]["status"] == "dismissed"
    assert json.loads((p / INDEX).read_text())["config"]["discussions"] == stored


def test_material_changed_after_preview(project):
    p = project
    query = request(read(p))
    handle(p, query, browser=True)
    (p / ASSET).write_bytes(b"replacement")
    old = snapshot(p)
    current = read(p)
    assert current["canvas"]["outdated"]
    for action in ("preview", "accept"):
        with pytest.raises(board.Conflict):
            handle(p, query | dict(action=action), browser=True)
        with pytest.raises(ValueError, match="素材"):
            handle(p, request(current, action=action), browser=True)
    assert snapshot(p) == old


def test_single_figure_template(project):
    p = project
    req = request(read(p), number="s1", labels=[""], moves=[dict(label="", w=0.75)])
    assert handle(p, req, browser=True)["number"] == "S1"
    saved = handle(p, req | dict(action="accept"), browser=True)
    assert saved["canvas"]["tiles"][0]["w"] == 0.75
    assert saved["discussion"] is None


def test_cli_cannot_dispatch_selection(project, capsys, monkeypatch):
    query = request(read(project), action="accept")
    old = snapshot(project)
    stream = BytesIO(json.dumps(query).encode())
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=stream))
    assert entrypoint.main(["study", str(project), "--json", "--request", "-"]) != 0
    assert not json.loads(capsys.readouterr().out)["ok"]
    assert old == snapshot(project)


def test_material_changed_while_accepting(project, monkeypatch):
    p = project
    before = snapshot(p)
    write = canvas.write

    def change_source(*args):
        write(*args)
        (p / ASSET).write_bytes(b"replacement")

    monkeypatch.setattr(canvas, "write", change_source)
    with pytest.raises(board.Conflict):
        handle(p, request(read(p), action="accept"), browser=True)
    after = snapshot(p)
    for name in (INDEX, ENTRY, PAGE):
        assert before[name] == after[name]
