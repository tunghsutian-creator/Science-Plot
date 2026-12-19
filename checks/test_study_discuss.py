"""Proposal and approval against versioned, synthetic panel assets only."""

import json

import pytest

from sciplot_core.study import INDEX, PAGE, board, handle

ASSET = "收件箱/series.pdf"
SWAP = [dict(label="d", x=0.75), dict(label="e", x=0)]


def read(p, number="5", browser=False, **kw):
    return handle(p, dict(op="discuss", number=number, **kw), browser=browser)


def ask(p, labels=None, number="5", text="对调左右可以吗？", browser=True):
    return read(
        p,
        number,
        action="ask",
        labels=labels if labels is not None else ["d", "e"],
        generation=read(p, number)["generation"],
        text=text,
        browser=browser,
    )


def change(p, d, action="reply", browser=True, **kwargs):
    return read(
        p,
        d["number"],
        browser=browser,
        generation=d["generation"],
        id=d["discussion"]["id"],
        action=action,
        **kwargs,
    )


@pytest.fixture
def project(tmp_path):
    p = tmp_path / "Paper"
    handle(p, dict(op="init", title="Dialogue"))
    (p / ASSET).write_bytes(b"first")
    g = handle(p, dict(op="sync"))["generation"]
    entries = [
        dict(
            kind="figure",
            number="5",
            title="two",
            panels=[dict(label="d", text="A"), dict(label="e", text="B")],
            layout=["de"],
        ),
        dict(kind="figure", number="S1", title="single"),
    ]
    r = handle(p, dict(op="paper", generation=g, entries=entries))
    t = read(p, browser=True)["canvas"]["tiles"]
    t[0].update(w=0.25, asset=ASSET, crop=[0, 0, 0.25, 1])
    t[1].update(x=0.25, w=0.75, asset=ASSET, crop=[0.25, 0, 0.75, 1])
    handle(
        p,
        dict(
            op="canvas",
            number="5",
            reference=ASSET,
            generation=r["generation"],
            aspect=1.64,
            tiles=t,
        ),
    )
    return p


def test_propose_then_apply_atomic(project):
    p = project
    before = read(p, browser=True)
    assert before["discussion"] is None
    a = ask(p, text="</script><img>")
    assert a["discussion"]["status"] == "pending" and a["canvas"] == before["canvas"]
    cli = read(p, id=a["discussion"]["id"])
    assert cli["layout"] == {"d": [0, 0, 0.25, 1], "e": [0.25, 0, 0.75, 1]}
    assert cli["selected"] == {"d": "A", "e": "B"}
    assert "canvas" not in cli and "series.pdf" not in json.dumps(cli)
    assert "basis" not in cli["discussion"] and "reply" in cli["reply_format"]
    html = (p / PAGE).read_text()
    assert "</script><img>" not in html
    payload = json.loads(html.split('id="index">')[1].split("</script>")[0])
    assert payload["paper"][0]["discussion"] == a["discussion"]
    with pytest.raises(board.Conflict):
        ask(p)
    with pytest.raises(board.Conflict):
        change(p, a, "accept")
    proposal = change(p, a, text="左宽右窄", moves=SWAP)
    assert proposal == read(p, browser=True)
    assert proposal["discussion"]["moves"] == SWAP
    assert proposal["discussion"]["status"] == "proposed"
    assert proposal["canvas"] == before["canvas"]
    with pytest.raises(board.Conflict):
        ask(p)
    with pytest.raises(board.Conflict):
        change(p, proposal, text="new")
    with pytest.raises(board.Conflict):
        change(p, a, "accept")
    with pytest.raises(ValueError):
        change(p, proposal, "accept", moves=[])
    actual = change(p, proposal, "accept")
    d = actual["discussion"]
    assert d["status"] == "accepted" and not d["stale"] and d["reply"] == "左宽右窄"
    assert actual["canvas"] == before["canvas"] | dict(
        tiles=[t | m for t, m in zip(before["canvas"]["tiles"], SWAP, strict=True)]
    )
    assert read(p, browser=True) == actual
    with pytest.raises(board.Conflict):
        change(p, actual, "accept")
    assert (p / ASSET).read_bytes() == b"first"


def test_single_and_followup(project):
    p = project
    for i in range(6):
        a = ask(p, [""], "s1", text=f"q{i}", browser=False)
        assert a["selected"] == {"": "single"} and a["number"] == "S1"
        reply = change(p, a, text="A" * 200)
        assert reply["discussion"]["status"] == "answered"
        if not i:
            first = reply["discussion"]["id"]
    assert [h["text"] for h in reply["discussion"]["history"]] == ["q4", "q3", "q2"]
    h = read(p, "S1")["discussion"]["history"]
    assert len(h) == 2 and h[0]["reply"].endswith("…")
    assert read(p)["discussion"] is None
    with pytest.raises(board.Conflict):
        read(p, "s1", id=first)
    with pytest.raises(board.Conflict):
        change(p, reply, "accept")


def test_cli_reply_receipt_does_not_repeat_conversation(project):
    a = ask(project)
    change(project, a, text="已记录")
    b = ask(project, text="第二轮提问")
    result = change(project, b, browser=False, text="建议调换", moves=SWAP)
    assert result["discussion"] == {"id": b["discussion"]["id"], "status": "proposed"}
    assert read(project)["discussion"]["reply"] == "建议调换"


def test_dismiss_after_stale_and_query_is_read_only(project):
    p = project
    proposal = change(p, ask(p), text="consider", moves=SWAP)
    (p / ASSET).write_bytes(b"changed")
    path = p / INDEX
    prior = path.read_bytes()
    stale = read(p, browser=True)
    assert stale["discussion"]["stale"] and path.read_bytes() == prior
    with pytest.raises(board.Conflict):
        change(p, stale, "accept")
    result = change(p, stale, "dismiss")
    assert result["discussion"]["status"] == "dismissed"
    assert result["canvas"]["tiles"] == proposal["canvas"]["tiles"]
    with pytest.raises(ValueError):
        ask(p)


def test_revision_conflict_and_other_figure(project):
    p = project
    q = ask(p)
    unrelated = handle(
        p,
        dict(
            op="canvas",
            number="S1",
            moves=[dict(label="", w=0.2)],
            generation=q["generation"],
        ),
    )
    assert not read(p)["discussion"]["stale"]
    with pytest.raises(board.Conflict):
        change(p, q, text="test")
    g = unrelated["generation"]
    for w in (0.21, 0.25):
        saved = handle(
            p,
            dict(op="canvas", number="5", generation=g, moves=[dict(label="d", w=w)]),
            browser=True,
        )
        g = saved["generation"]
        assert saved["discussion"]["stale"] and saved["canvas"]["tiles"][0]["w"] == w
    with pytest.raises(board.Conflict):
        change(p, read(p), text="late")
    withdrawn = change(p, read(p), "dismiss")
    with pytest.raises(board.Conflict):
        change(p, withdrawn, text="late")
    current = ask(p)
    assert current["discussion"]["id"] != q["discussion"]["id"]
    with pytest.raises(board.Conflict):
        read(p, id=q["discussion"]["id"])


@pytest.mark.parametrize(
    "fields",
    [
        dict(labels=[]),
        dict(labels=123),
        dict(labels=["z"]),
        dict(labels=["d", "d"]),
        dict(labels=[[]]),
        dict(text="x" * 501),
        dict(text="  "),
        dict(text=3),
        dict(text="a\0"),
        dict(text="abc", labels=[""]),
    ],
)
def test_bad_question(project, fields):
    before = read(project)
    with pytest.raises(ValueError):
        ask(project, **fields)
    assert read(project) == before


@pytest.mark.parametrize(
    "moves",
    [
        [dict(label="e", x=0.1)],
        [dict(label="d", x=0.1)],
        [dict(label="d", y=-0.1)],
        [dict(label="d", w=0.3)],
        [dict(label="d", x=0.9)],
        [dict(label="d", x=True)],
        [dict(label="d", w=0.15), dict(label="d", x=0)],
        [dict(label="d", w=0.2, crop=[])],
        [dict(label="d", asset=ASSET)],
        [],
        None,
        42,
    ],
)
def test_reject_invalid_or_outside_selection(project, moves):
    a = ask(project, ["d"])
    with pytest.raises(ValueError):
        change(project, a, text="proposed", moves=moves)
    assert read(project, browser=True) == a


def test_denied_fields_and_id(project):
    p = project
    d = ask(p)
    for req in [
        dict(labels=["d"]),
        dict(action="other"),
        dict(browser=True, action="reply"),
        dict(action="accept", moves=SWAP),
        dict(action="reply", text="wrong", id="expired"),
        dict(action="reply", text=" "),
    ]:
        with pytest.raises(ValueError):
            handle(
                p,
                dict(
                    op="discuss",
                    number="5",
                    generation=d["generation"],
                    id=d["discussion"]["id"],
                )
                | req,
            )
    assert read(p, browser=True) == d
