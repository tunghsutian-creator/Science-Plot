"""Figure input is shared by people and agents, never discovered in raw sources."""

from pathlib import Path

import pytest
from sciplot_core.study import archive, handle, local

FULL = "Specimen,Strength (MPa)\n1,22\n3,32\n"
DROP = "Specimen,Strength (MPa)\n3,32\n"
SPEC = dict(
    figure="5c",
    series="A",
    file="5c.csv",
    specimen_column="Specimen",
    included=["1", "3"],
)
EXCLUDED = [dict(specimen="1", reason="研究者明确指定")]
ONE = SPEC | dict(included=["3"], excluded=EXCLUDED)


@pytest.fixture
def study(tmp_path):
    root = tmp_path.resolve() / "study"
    handle(root, dict(op="init", title="Test"))
    (root / "收件箱" / "raw.csv").write_text("raw")
    run(root, "update", topic="拉伸", summary="待核", sources=["收件箱/raw.csv"])
    return root


def run(root, op, **args):
    g = handle(root, dict(op="resume"))["generation"]
    return handle(root, dict(op=op, generation=g, **args))


def start(root, content=FULL):
    active = run(root, "begin", topic="拉伸", goal="test")
    f = Path(active["workdir"]) / "5c.csv"
    f.write_text(content)
    return f


def commit(root, spec=SPEC, **kwargs):
    return run(
        root, "finish", status="done", summary="已整理", plot_data=[spec], **kwargs
    )


def tables(root, **kwargs):
    return handle(root, dict(op="plot_data", **kwargs))["items"]


def test_figure_entry(study):
    f = start(study)
    (f.parent / "code.py").write_text("method")
    rec = commit(study, topic_summary="研究者已说明")
    assert rec["archived"] == 2 and not f.exists()
    assert rec["plot_data"][0]["path"] == "绘图数据/5c.csv"
    [t] = tables(study, figure="图 5C", topic="拉伸", series="A")
    assert t["included"] == ["1", "3"] and t["current"] and not t["outdated"]
    assert t["path"] in (study / rec["receipt"]).read_text()
    assert not list((study / "成果").rglob("*.csv"))
    assert (study / t["path"]).read_text() == FULL
    assert handle(study, dict(op="find"))["total"] == 1
    handoff = handle(study, dict(op="handoff", topic="拉伸"))
    assert handoff["summary"] == "研究者已说明"
    assert (
        handoff["plot_data"]
        == rec["plot_data"]
        == handle(study, dict(op="resume"))["plot_data"]
    )
    info = local._index(study)
    assert local._document(study, info, "archive", t["path"])[0] == study / t["path"]
    (study / t["path"]).write_text("unverified")
    assert tables(study)[0]["outdated"]
    with pytest.raises(ValueError):
        local._document(study, info, "archive", t["path"])
    (study / t["path"]).write_text(FULL)
    assert not tables(study)[0]["outdated"]
    (study / "收件箱" / "raw.csv").write_text("changed")
    assert tables(study)[0]["outdated"]
    assert handle(study, dict(op="handoff", topic="拉伸"))["state"] == "review"


def test_versions(study):
    start(study)
    commit(study)
    f = start(study, DROP)
    with pytest.raises(ValueError, match="编号和理由"):
        commit(study, ONE | dict(excluded=[]))
    with pytest.raises(ValueError, match="新版本须保留"):
        commit(study, dict(figure="5c", file="5c.csv", series="A"))
    f.write_text(FULL)
    with pytest.raises(ValueError, match="仍含已排除"):
        commit(study, ONE)
    f.write_text(DROP)
    commit(study, ONE)
    [now, old] = tables(study, history=True)
    assert now["current"] and not old["current"]
    assert (study / old["path"]).read_text() == FULL
    assert (study / now["path"]).read_text() == DROP
    assert tables(study) == [now]
    start(study)
    commit(study)
    assert tables(study)[0]["path"] == old["path"]
    start(study, DROP)
    commit(study, ONE | dict(series="", excluded=[]))
    assert len(tables(study)) == 2
    assert tables(study, series="")[0]["included"] == ["3"]
    assert len(list((study / "绘图数据").glob("*.csv"))) == 2
    assert (study / "收件箱" / "raw.csv").read_text() == "raw"


@pytest.mark.parametrize(
    "change",
    [
        dict(figure="图"),
        dict(figure="../"),
        dict(file="../raw.csv"),
        dict(file="missing.csv"),
        dict(included=["1", "3", "3"]),
        dict(excluded=EXCLUDED),
        dict(excluded=[dict(specimen="4")]),
        dict(specimen_column=None),
        dict(included=[]),
        dict(file="bin.exe"),
    ],
)
def test_failures_preserve_workspace(study, change):
    f = start(study)
    with pytest.raises(ValueError):
        commit(study, SPEC | change)
    assert f.read_text() == FULL and not tables(study)


@pytest.mark.parametrize("landed", [True, False])
def test_receipt_boundary(study, monkeypatch, landed):
    f = start(study)
    original = archive.write

    def interrupted(*a):
        if landed:
            original(*a)
        raise RuntimeError("interrupt")

    monkeypatch.setattr(archive, "write", interrupted)
    with pytest.raises(RuntimeError):
        commit(study)
    assert f.exists()
    assert (study / "绘图数据" / "5c.csv").exists() == landed
    assert bool(tables(study)) == landed


def test_no_links_or_overwriting(study):
    f = start(study)
    root = study / "绘图数据"
    root.symlink_to(study / "收件箱")
    with pytest.raises(ValueError):
        commit(study)
    assert f.exists()
    root.unlink()
    root.mkdir()
    existing = root / "5c.csv"
    existing.write_text("mine")
    commit(study)
    assert existing.read_text() == "mine"
    table = study / tables(study)[0]["path"]
    assert table.name == "5c · v2.csv"
    table.unlink()
    table.symlink_to(study / "收件箱" / "raw.csv")
    assert tables(study)[0]["outdated"]
    with pytest.raises(ValueError):
        local._document(study, local._index(study), "archive", "绘图数据/5c.csv")
