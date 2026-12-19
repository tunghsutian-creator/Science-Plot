"""Only current panel evidence can authorize measurements or a redraw preview."""

import pytest

from sciplot_core.study import handle, panelart, redraw
from test_study_local_redraw import _png, _project
from test_study_local_selection import fingerprint
from test_study_plotdata import run

RAW = "收件箱/observation.csv"
PROCESSED = "收件箱/processed.csv"
BOOK = "收件箱/source.csv"
SIBLING = "收件箱/other-specimen.csv"
DOCUMENT = "收件箱/document.txt"
UNLISTED = "收件箱/unlisted.csv"
EVIDENCE = (RAW, PROCESSED, BOOK)


@pytest.fixture
def study(tmp_path, monkeypatch):
    folder = tmp_path.resolve() / "synthetic"
    _project(folder)
    # These links intentionally do not belong to the table's topic card or
    # figure pins. The registered table itself stays intact throughout.
    for key in (*EVIDENCE, SIBLING, DOCUMENT, UNLISTED):
        (folder / key).write_text("old")
    run(
        folder,
        "link",
        links={
            RAW: dict(
                figure="5C", category="原始数据", specimen="3", related=PROCESSED
            ),
            BOOK: dict(figure="5", category="正文源表"),
            SIBLING: dict(figure="5b", category="原始数据"),
            DOCUMENT: dict(figure="5", category="论文"),
        },
    )
    image = _png("white")
    monkeypatch.setattr(panelart, "render", lambda *args: image)
    return folder


def detail(folder):
    return handle(folder, dict(op="trace", number="5", panel="c", values=True))


def preview(folder, generation, style):
    session = redraw.Session()
    try:
        return handle(
            folder,
            dict(
                op="redraw",
                action="preview",
                number="5",
                label="c",
                generation=generation,
                style=style,
            ),
            browser=True,
            redraws=session,
        )
    finally:
        session.close()


def assert_ready(folder):
    card = detail(folder)
    assert card["status"] == "可重绘"
    assert [g["values"] for g in card["groups"]] == [[22, 32]]
    for style in ("auto", "points", "mean-sd"):
        reply = preview(folder, card["generation"], style)
        assert reply["canAccept"] and reply["digest"]


@pytest.mark.parametrize("key", EVIDENCE, ids=["raw", "processing", "shared"])
@pytest.mark.parametrize("missing", [False, True])
def test_stale_evidence_hides_measurements_until_restored(study, key, missing):
    path = study / key
    if missing:
        path.unlink()
    else:
        path.write_text("new")
    before = fingerprint(study)
    card = detail(study)
    assert card["status"] == "待复核" and card["warning"]
    assert not card["groups"]
    assert not any("preview" in f for f in card["files"])
    overview = handle(study, dict(op="trace", number="5"))
    panel = next(p for p in overview["panels"] if p["target"] == "5c")
    assert panel["status"] == "待复核" and not panel["n"] and not panel["groups"]
    assert fingerprint(study) == before
    path.write_text("old")
    assert_ready(study)


@pytest.mark.parametrize("key", EVIDENCE, ids=["raw", "processing", "shared"])
@pytest.mark.parametrize("style", ["auto", "points", "mean-sd"])
@pytest.mark.parametrize("missing", [False, True])
def test_a_fresh_generation_does_not_make_old_measurements_current(
    study, key, style, missing
):
    if missing:
        (study / key).unlink()
    else:
        (study / key).write_text("new")
    # Use the *new* generation, so a stale-client conflict cannot mask a bypass.
    current = handle(study, dict(op="sync"))
    before = fingerprint(study)
    with pytest.raises(ValueError):
        preview(study, current["generation"], style)
    assert fingerprint(study) == before


@pytest.mark.parametrize("key", [None, SIBLING, DOCUMENT, UNLISTED])
def test_unrelated_changes_do_not_block_this_panel(study, key):
    if key:
        (study / key).write_text("new")
    assert_ready(study)
