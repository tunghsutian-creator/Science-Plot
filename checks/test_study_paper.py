"""Paper-driven lookup keeps project intake optional and figures distinct from tables."""

from pathlib import Path
import json
import pytest
from sciplot_core.study import handle, PAGE

FIG = dict(
    kind="figure",
    number="1",
    title="形态",
    panels=[dict(label="a", text="截面"), dict(label="b", text="表面")],
    layout=["ab"],
)
TAB = dict(kind="table", number="1", title="样品")
SI = dict(kind="figure", number="s1", title="附图")


@pytest.fixture
def project(tmp_path):
    project = tmp_path / "Paper"
    src = tmp_path / "raw"
    src.mkdir()
    (src / "notes.md").write_text("old")
    (src / "image.png").write_text("img")
    handle(
        project,
        dict(
            op="init",
            title="project",
            roots={"D": str(src)},
            inbox=True,
            topics={"SEM": {"summary": "ok", "sources": []}},
            links={"D/image.png": {"figure": "1a"}},
        ),
    )
    return project


def paper(p, **kwargs):
    return handle(p, dict(op="paper", **kwargs))


def save(p, *entries):
    return paper(p, entries=list(entries), generation=paper(p)["generation"])


def test_draft_and_incoming(project):
    p = project
    assert paper(p)["total"] == 0
    old = paper(p)["generation"]
    e = FIG | dict(note="</script><img>", refs=["D/notes.md"])
    s = save(p, TAB, SI, e)
    assert (s["updated"], s["total"]) == (3, 3)
    assert save(p, e)["generation"] == s["generation"]
    with pytest.raises(ValueError, match="changed"):
        paper(p, entries=[FIG], generation=old)
    rows = paper(p)
    assert [r["title"] for r in rows["items"]] == ["形态", "样品", "附图"]
    assert all("panels" not in r for r in rows["items"])
    assert paper(p, limit=2)["offset"] == 2
    [card] = paper(p, kind="figure", number="1")["items"]
    assert card["panels"][0]["sources"] == 1 and not card["outdated"]
    assert card["panels"][1]["sources"] == 0
    text = (p / PAGE).read_text()
    assert e["note"] not in text
    payload = json.loads(text.split('id="index">')[1].split("</script>")[0])
    assert payload["paper"][0].pop("canvas")["tiles"][0]["label"] == "a"
    assert payload["paper"][0] == card
    assert (
        paper(p, kind="table", number="1")["items"][0]["panels"][0]["target"] == "表1"
    )
    assert paper(p, kind="figure", number="S1")["items"][0]["number"] == "S1"
    (p.parent / "raw" / "notes.md").write_text("updated")
    assert paper(p, kind="figure", number="1")["items"][0]["outdated"]
    save(p, TAB | dict(title="方案"))
    assert paper(p, kind="figure", number="1")["items"][0]["outdated"]
    (p / "收件箱" / "1a.csv").write_text("x,y\n1,3\n")
    assert handle(p, dict(op="inbox"))["total"] == 1
    assert paper(p, number="1", panel="a")["items"][0]["panels"][0]["sources"] == 1
    assert paper(p, kind="table")["items"][0]["title"] == "方案"
    assert (p / "收件箱" / "1a.csv").exists()


def test_table_link_by_exact_target(project):
    p = project
    s = save(p, FIG, TAB)
    active = handle(
        p, dict(op="begin", topic="SEM", goal="test", generation=s["generation"])
    )
    run = Path(active["workdir"])
    (run / "panel.csv").write_text("x,y\n1,2\n")
    (run / "table.csv").write_text("x,y\n3,4\n")
    handle(
        p,
        dict(
            op="finish",
            summary="OK",
            status="done",
            generation=active["generation"],
            plot_data=[
                dict(figure="1a", file="panel.csv"),
                dict(figure="表1", file="table.csv"),
            ],
        ),
    )

    def read():
        return paper(p, number="1", panel="a")["items"][0]["panels"][0]

    assert read()["tables"] == 1 and read()["inputs"][0]["path"] == "绘图数据/panel.csv"
    assert (
        paper(p, kind="table", number="1")["items"][0]["panels"][0]["inputs"][0]["path"]
        == "绘图数据/table.csv"
    )
    assert paper(p, number="1", panel="b")["items"][0]["panels"][0]["tables"] == 0
    (p / "绘图数据" / "panel.csv").unlink()
    assert read()["tables"] == 0 and read()["review"] == 1
    assert read()["inputs"][0]["outdated"]


@pytest.mark.parametrize(
    "e",
    [
        dict(layout=["ab", "a"]),
        dict(layout=["a"]),
        dict(layout=["abc"]),
        dict(layout=[""]),
        dict(number="1a"),
        dict(kind="table"),
        dict(refs=["missing"]),
        dict(panels=[dict(label="a", text="x")] * 2),
        dict(unexpected=1),
    ],
)
def test_invalid_request_is_atomic(project, e):
    save(project, SI)
    prior = paper(project)
    with pytest.raises(ValueError):
        save(project, TAB, FIG | e)
    assert paper(project) == prior
