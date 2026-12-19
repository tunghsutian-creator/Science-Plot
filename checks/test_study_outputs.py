"""Managed output lifetimes, with synthetic data and temporary studies only."""

from pathlib import Path

import pytest

from sciplot_core.current import project
from sciplot_core.current.figure import build
from sciplot_core.study import INDEX, archive, chart, handle


def call(folder, op, state=None, **args):
    if state:
        args["generation"] = state["generation"]
    return handle(folder, dict(op=op, **args))


@pytest.fixture
def run(tmp_path):
    folder = tmp_path / "课题"
    call(folder, "init", title="测试")
    raw = folder / "收件箱/原表.csv"
    raw.write_text("x,y\n1,2\n")
    linked = call(
        folder,
        "update",
        call(folder, "inbox"),
        topic="拉伸",
        sources=["收件箱/原表.csv"],
        summary="核对",
    )
    active = call(folder, "begin", linked, topic="拉伸", goal="绘图")
    return folder, active, Path(active["workdir"])


def test_one_published_copy_per_category_and_resume(run):
    folder, active, work = run
    assert work.parent == folder / ".工作区"
    (work / "批次").mkdir()
    # Equal bytes in different categories must not suppress a method, table or plot.
    for name in ("处理.py", "批次/结果.csv", "图.pdf"):
        (work / name).write_bytes(b"result")
    assert call(folder, "resume")["unarchived"]["total"] == 3
    saved = call(folder, "finish", active, summary="已核对", next="复核")
    assert saved["archived"] == 3 and "preserved_drafts" not in saved
    assert not work.exists() and not (folder / "工作区").exists()
    state = call(folder, "resume")
    assert state["state"] == "paused"
    expected = {"处理方法/处理.py", "处理结果/结果.csv", "绘图/图.pdf"}
    assert set(state["files"]["items"]) == expected
    for name in expected:
        dest = folder / state["folder"] / name
        assert dest.read_bytes() == b"result"
        assert list(folder.rglob(dest.name)) == [dest]
    resumed = call(folder, "begin", state, topic="拉伸")
    assert call(folder, "resume")["folder"] == state["folder"]
    second = Path(resumed["workdir"])
    (second / "复核.md").write_text("ok")
    call(folder, "finish", resumed, status="done", summary="通过")
    assert not second.exists()
    assert call(folder, "resume")["previous"] == saved["receipt"]
    assert len(archive.history(folder)) == 2
    assert (folder / "收件箱/原表.csv").read_text() == "x,y\n1,2\n"


def test_archived_project_and_curve_reopen_without_workspace(run):
    folder, active, work = run
    table, script = work / "复核.csv", work / "复核.py"
    table.write_text(
        "Tensile strain (displacement) (%),Tensile stress (MPa)\n"
        "-0.1,1\n-0.1,2\n1.5,3\n1.4,1\n"
    )
    script.write_text("raise AssertionError()")
    data = project.new()
    spec = dict(
        rule_id="tensile_curve",
        source=str(table),
        script=str(script),
        x=0,
        y=1,
        name="拉伸曲线",
        label="试样 A",
    )
    data["figures"].append(build(spec, data, {}))
    generation = project.save(work / "Paper.sciplot", data)
    saved = call(folder, "finish", active, status="done", summary="已核对")
    assert saved["archived"] == 3 and not work.exists()
    preview = chart.preview(folder, archive.history(folder))
    assert preview["points"] == [[-0.1, 1], [-0.1, 2], [1.5, 3], [1.4, 1]]
    assert project.read(folder / preview["project"]) == (data, generation)


def test_resume_after_publication_interruption_does_not_archive_again(run, monkeypatch):
    folder, active, work = run
    (work / "图.pdf").write_text("ready")
    with monkeypatch.context() as patch:

        def interrupt(*args):
            raise OSError("interrupted")

        patch.setattr("sciplot_core.study._publish", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            call(folder, "finish", active, status="done", summary="完成")
    assert not work.exists()
    state = call(folder, "resume")
    assert state["state"] == "done" and state["files"]["items"] == ["绘图/图.pdf"]
    with pytest.raises(ValueError, match="generation"):
        call(folder, "finish", active, status="done", summary="重试")
    assert len(archive.history(folder)) == 1


@pytest.mark.parametrize("status", ["paused", "done"])
def test_duplicate_content_refused_before_commit_and_correctable(run, status):
    folder, active, work = run
    (work / "a.csv").write_bytes(b"sample")
    (work / "b.csv").write_bytes(b"sample")
    before = (folder / INDEX).read_bytes()
    fields = dict(status=status, summary="核对", next="复核")
    with pytest.raises(ValueError, match=r"a.csv.*b.csv.*内容重复.*finish"):
        call(folder, "finish", active, **fields)
    assert (folder / INDEX).read_bytes() == before
    assert not (folder / "成果").exists() and not list(folder.glob(".归档-*"))
    assert call(folder, "resume")["unarchived"]["items"] == ["a.csv", "b.csv"]
    (work / "b.csv").write_bytes(b"another sample")
    saved = call(folder, "finish", active, **fields)
    assert saved["archived"] == 2 and not work.exists()


def test_abandon_and_unpublished_files_stay_put(run):
    folder, active, work = run
    draft = work / "待核.csv"
    draft.write_text("draft")
    saved = call(folder, "finish", active, status="abandoned", summary="重做")
    assert saved["archived"] == 0 and draft.read_text() == "draft"
    other = call(folder, "begin", saved, topic="拉伸", goal="重画")
    second = Path(other["workdir"])
    (second / ".记录").write_text("user")
    (second / "临时.tmp").write_text("draft")
    (second / "图.pdf").write_text("ready")
    call(folder, "finish", other, status="done", summary="完成")
    assert draft.read_text() == "draft"
    assert (second / ".记录").read_text() == "user"
    assert (second / "临时.tmp").read_text() == "draft"
    assert not (second / "图.pdf").exists()


@pytest.mark.parametrize("change", ["edit", "replace", "symlink", "parent", "hardlink"])
def test_changes_at_publication_are_never_removed(run, monkeypatch, change):
    folder, active, work = run
    src = work / "批次/表.csv"
    src.parent.mkdir()
    src.write_bytes(b"first")
    write = archive.write
    outside = folder.parent / "external"
    outside.mkdir()
    external = outside / src.name
    external.write_bytes(b"first")

    def interrupt(*args, **kwargs):
        row = write(*args, **kwargs)
        if change == "parent":
            src.parent.rename(work / "saved")
            src.parent.symlink_to(outside)
        elif change == "symlink":
            src.rename(work / "saved")
            src.symlink_to(external)
        elif change == "replace":
            src.rename(work / "saved")
            src.write_bytes(b"first")
        elif change == "hardlink":
            (work / "another").hardlink_to(src)
        else:
            src.write_bytes(b"later")
        (work / "late.csv").write_bytes(b"new")
        return row

    monkeypatch.setattr(archive, "write", interrupt)
    saved = call(folder, "finish", active, status="done", summary="归档")
    assert saved["preserved_drafts"] == [str(src.relative_to(folder))]
    assert src.read_bytes() == (b"later" if change == "edit" else b"first")
    assert external.read_bytes() == b"first"
    assert (work / "late.csv").read_bytes() == b"new"
    output = archive.history(folder)[0]["files"][0]
    assert (folder / output["path"]).read_bytes() == b"first"


def test_corrupt_publication_keeps_all_drafts(run, monkeypatch):
    folder, active, work = run
    for name in ("a.csv", "b.csv"):
        (work / name).write_text(name)
    write = archive.write

    def interrupt(*args, **kwargs):
        row = write(*args, **kwargs)
        (folder / row["files"][-1]["path"]).write_text("corrupt")
        return row

    monkeypatch.setattr(archive, "write", interrupt)
    with pytest.raises(ValueError, match="摘要"):
        call(folder, "finish", active, status="done", summary="归档")
    for name in ("a.csv", "b.csv"):
        assert (work / name).read_text() == name


def test_enabling_inbox_does_not_adopt_an_older_draft(tmp_path):
    folder, source = tmp_path / "课题", tmp_path / "数据"
    source.mkdir()
    first = call(
        folder,
        "init",
        title="旧工程",
        roots={"旧数据": str(source)},
        topics={"旧主题": dict(summary="资料", sources=[])},
    )
    old = call(folder, "begin", first, topic="旧主题", goal="核对")
    original = Path(old["workdir"]) / "表.csv"
    original.write_text("old")
    upgraded = call(folder, "enable_inbox", old)
    assert call(folder, "resume")["workdir"] == old["workdir"]
    saved = call(folder, "finish", upgraded, status="done", summary="保留")
    assert original.read_text() == "old" and saved["archived"] == 1
    new = call(folder, "begin", saved, topic="旧主题", goal="继续")
    assert Path(new["workdir"]).parent == folder / ".工作区"


def test_managed_pair_has_matching_titles_and_no_extra_outputs(run):
    folder, active, work = run
    data = project.new()
    src = work / "拉伸.csv"
    src.write_text("Tensile strain (%),Tensile stress (MPa)\n1,3\n2,4\n")
    method = work / "核对.py"
    method.write_text("# sample")
    spec = dict(
        rule_id="tensile_curve",
        source=str(src),
        script=str(method),
        x=0,
        y=1,
        name="拉伸曲线",
        label="A",
    )
    data["figures"].append(build(spec, data, {}))
    generation = project.save(work / "Paper.sciplot", data)
    (work / "01.pdf").write_bytes(b"%PDF-1.7\n")
    (work / "01.png").write_bytes(b"preview")
    (work / "图例.txt").write_text("A")
    call(folder, "finish", active, status="done", summary="通过")
    result = chart.preview(folder, archive.history(folder))
    assert result and result["pdf"]
    path = folder / result["project"]
    assert path.name.startswith("拉伸 · ")
    assert path.with_suffix(".pdf") == folder / result["pdf"]
    assert path.with_suffix(".png").read_bytes() == b"preview"
    assert project.read(path) == (data, generation)
    assert not work.exists()
    assert len(list(folder.rglob("图例.txt"))) == 1
    assert len(list(folder.rglob("*.pdf"))) == 1
    assert len(list(folder.rglob("*.sciplot"))) == 1
    assert not list(folder.rglob("Paper.sciplot"))
    assert any(n.endswith(path.name) for n in call(folder, "resume")["files"]["items"])
