"""Task snapshots use only synthetic files in the test directory."""

import hashlib
import json
from pathlib import Path

import pytest

from sciplot_core.study import archive


def request(**changes):
    return (
        dict(op="archive", topic="拉伸", summary="已核对单位", generation="g1")
        | changes
    )


def test_archive_round_trip_and_decision(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "研究"
    assert archive.history(folder) == []
    script, plot, data = Path("方法.py"), tmp_path / "图.sciplot", Path("表.csv")
    script.write_text("raise RuntimeError()")
    script.chmod(0o755)
    plot.write_bytes(b"plot")
    data.write_text("x,y\n1,2\n")
    sources = [script, plot, data]
    item = archive.write(
        folder, request(files=list(map(str, sources)), next="复核图例")
    )
    receipt = folder / item["path"]
    assert receipt.name == "回执.md"
    assert receipt.parent.parent == folder / "成果" / "拉伸"
    assert "复核图例" in receipt.read_text()
    assert str(tmp_path) not in (receipt.parent / "记录.json").read_text()
    for src, info, group in zip(
        sources, item["files"], ["处理方法", "绘图", "处理结果"], strict=True
    ):
        copy = folder / info["path"]
        assert copy == receipt.parent / group / src.name
        assert copy.read_bytes() == src.read_bytes()
        assert not copy.stat().st_mode & 0o111
        assert info["sha256"] == hashlib.sha256(src.read_bytes()).hexdigest()
        src.unlink()
    decision = archive.write(folder, request(summary="图例通过"))
    assert decision["files"] == [] and decision["next"] == ""
    assert decision["path"] != item["path"]
    (receipt.parent.parent / ".归档-中断").mkdir()
    (receipt.parent.parent / "无关文件夹").mkdir()
    assert archive.history(folder) == [decision, item]


@pytest.mark.parametrize("topic", ["..", "../x", "/x", ".tmp", "a\\b", "a\nb", ""])
def test_unsafe_topic(tmp_path, topic):
    with pytest.raises(ValueError):
        archive.write(tmp_path, request(topic=topic))
    assert not (tmp_path / "成果").exists()


def test_no_partial_or_overwritten_results(tmp_path):
    source = tmp_path / "1.csv"
    source.write_text("a")
    original = archive.write(tmp_path, request(files=[str(source)]))
    before = set(tmp_path.rglob("*"))
    for other in (source, tmp_path / "missing", tmp_path):
        with pytest.raises(ValueError):
            archive.write(tmp_path, request(files=[str(source), str(other)]))
        assert set(tmp_path.rglob("*")) == before
        assert archive.history(tmp_path) == [original]


@pytest.mark.parametrize("part", ["记录.json", "回执.md", "处理结果/1.csv"])
@pytest.mark.parametrize("change", ["remove", "edit", "symlink"])
def test_untrusted_history(tmp_path, part, change):
    source = tmp_path / "1.csv"
    source.write_text("1,2")
    row = archive.write(tmp_path, request(files=[str(source)]))
    target = (tmp_path / row["path"]).parent / part
    backup = tmp_path / "external"
    target.rename(backup)
    if change == "symlink":
        target.symlink_to(backup)
    if change == "edit":
        if part == "记录.json":
            record = json.loads(backup.read_text())
            record["summary"] = "changed"
            target.write_text(json.dumps(record))
        else:
            target.write_text("changed")
    with pytest.raises(ValueError, match="归档校验失败") as caught:
        archive.history(tmp_path)
    assert part in str(caught.value)
    assert str(tmp_path) not in str(caught.value)
    if change == "remove":
        assert "缺失" in str(caught.value)


@pytest.mark.parametrize(
    "case", ["missing", "modified", "link", "directory", "parent_link"]
)
def test_diagnose_mixed_archive(tmp_path, case):
    source = tmp_path / "Figure_05.pdf"
    table = tmp_path / "Supporting_Tables.json"
    source.write_bytes(b"first")
    table.write_text("{}")
    folder = tmp_path / "study"
    item = archive.write(folder, request(files=[str(source), str(table)]))
    saved = (folder / item["path"]).parent
    alias = saved / "绘图" / source.name
    issue = "无法安全读取"
    if case == "modified":
        alias.write_bytes(b"other")
        issue = "摘要不符"
    elif case == "missing":
        alias = saved / "处理结果" / table.name
        alias.unlink()
        issue = "缺失"
    elif case == "parent_link":
        alias.parent.rename(tmp_path / "secret")
        alias.parent.symlink_to(tmp_path / "secret")
    else:
        alias.unlink()
        if case == "link":
            alias.symlink_to(source)
        else:
            alias.mkdir()
    with pytest.raises(ValueError, match="归档校验失败") as failure:
        archive.history(folder)
    message = str(failure.value)
    assert str(alias.relative_to(folder)) in message and issue in message
    assert str(tmp_path) not in message and "secret" not in message
    assert table.read_text() == "{}" and source.read_bytes() == b"first"


def test_no_symlinked_directories(tmp_path):
    outside = tmp_path / "external"
    outside.mkdir()
    (outside / "file").write_text("1")
    link = tmp_path / "link"
    link.symlink_to(outside)
    with pytest.raises(ValueError):
        archive.write(tmp_path, request(files=[str(link / "file")]))
    assert not (tmp_path / "成果").exists()
    (tmp_path / "成果").mkdir()
    topic = tmp_path / "成果" / "linked"
    topic.symlink_to(outside)
    with pytest.raises(ValueError):
        archive.write(tmp_path, request(topic=topic.name))
    with pytest.raises(ValueError):
        archive.history(tmp_path)
    assert list(outside.iterdir()) == [outside / "file"]


def test_move_study_and_change_timezone(tmp_path, monkeypatch):
    import time

    first, moved = tmp_path / "研究", tmp_path / "副本"
    try:
        with monkeypatch.context() as env:
            env.setenv("TZ", "UTC+12")
            time.tzset()
            row = archive.write(first, request())
            first.rename(moved)
            env.setenv("TZ", "UTC-12")
            time.tzset()
            assert archive.history(moved) == [row]
    finally:
        time.tzset()


def test_failed_first_batch_keeps_study_unchanged(tmp_path):
    source = tmp_path / "ok.py"
    source.write_text("pass")
    with pytest.raises(ValueError):
        archive.write(tmp_path, request(files=[str(source), str(tmp_path / "missing")]))
    assert list(tmp_path.iterdir()) == [source]


def test_conflicting_topic_names_never_damage_history(tmp_path):
    original = archive.write(tmp_path, request(topic="XRD"))
    if (tmp_path / "成果" / "xrd").exists():
        with pytest.raises(ValueError):
            archive.write(tmp_path, request(topic="xrd"))
        assert archive.history(tmp_path) == [original]
    else:
        other = archive.write(tmp_path, request(topic="xrd"))
        assert archive.history(tmp_path) == [other, original]


_WORK = "工作区/0123456789abcdef"


def test_collect_current_workdir_and_classify(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    parent = Path.cwd()
    root = parent / _WORK
    root.mkdir(parents=True)
    assert archive.collect(Path("."), _WORK) == []
    keep = ["报告/最终图.PDF", "方法/处理.py", "结果.csv"]
    ignored = [
        ".DS_Store",
        "报告/.预览/草图.pdf",
        "~$结果.xlsx",
        "笔记.md~",
        "方法/__pycache__/数据",
        "数据.TMP",
        "tmp/备份.xlsx",
        "临时.part",
        "缓存.swp",
        "../aaaaaaaaaaaaaaaa/其他工作.csv",
    ]
    for name in keep + ignored:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
    files = archive.collect(Path("."), _WORK)
    assert files == sorted(str(root / name) for name in keep)
    row = archive.write(parent, request(files=files))
    assert {Path(info["path"]).parent.name for info in row["files"]} == {
        "处理方法",
        "绘图",
        "处理结果",
    }
    assert all((root / name).read_text() == name for name in keep + ignored)
    assert archive.history(parent) == [row]


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "",
        ".",
        "工作区",
        _WORK + "/../other",
        _WORK + "/child",
        "/" + _WORK,
        _WORK.upper(),
        _WORK[:-1],
        _WORK + "a",
        _WORK + "\n",
    ],
)
def test_collect_only_exact_run_paths(tmp_path, bad):
    (tmp_path / _WORK).mkdir(parents=True)
    with pytest.raises(ValueError, match="工作区路径"):
        archive.collect(tmp_path, bad)


@pytest.mark.parametrize(
    "target", ["工作区", _WORK, _WORK + "/child", _WORK + "/a.csv"]
)
def test_collect_refuses_symlinks(tmp_path, target):
    outside = tmp_path / "other"
    outside.mkdir()
    file = outside / "a.csv"
    file.write_text("x")
    link = tmp_path / target
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(file if link.suffix else outside)
    with pytest.raises(ValueError, match="符号链接"):
        archive.collect(tmp_path, _WORK)
    assert file.read_text() == "x"


@pytest.mark.parametrize("name", ["表.csv", "表.CSV"])
def test_collect_refuses_duplicate_names(tmp_path, name):
    root = tmp_path / _WORK
    (root / "other").mkdir(parents=True)
    (root / "表.csv").write_text("a")
    (root / "other" / name).write_text("b")
    with pytest.raises(ValueError, match="重名"):
        archive.collect(tmp_path, _WORK)


def test_collect_rejects_overflow_and_missing_directory(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="不存在"):
        archive.collect(tmp_path, _WORK)
    monkeypatch.setattr(archive, "_LIMIT", 2)
    root = tmp_path / _WORK
    root.mkdir(parents=True)
    for name in ["a", "b", "c.tmp"]:
        (root / name).touch()
    assert len(archive.collect(tmp_path, _WORK)) == 2
    (root / "d").touch()
    with pytest.raises(ValueError, match="最多"):
        archive.collect(tmp_path, _WORK)
    assert not (tmp_path / "成果").exists()


@pytest.mark.parametrize("status", ["done", "paused", "abandoned"])
def test_relay_receipt_and_tamper(tmp_path, status):
    relay = dict(
        goal="复核图例",
        status=status,
        decisions=[
            dict(
                key="顺序",
                text="A | B\n<标签>",
                reason="按编号",
                state="active",
                basis="A/表.csv、A/表2.csv",
            ),
            dict(key="单位", text="使用 MPa", reason="实验条件", state="confirmed"),
        ],
        internal="仅限机器的标记",
    )
    row = archive.write(tmp_path, request(relay=relay))
    assert row["relay"] == relay
    assert archive.history(tmp_path) == [row]
    receipt = tmp_path / row["path"]
    text = receipt.read_text()
    for value in (
        "复核图例",
        status,
        "顺序",
        r"A \| B<br>&lt;标签&gt;",
        "按编号",
        "active",
        "A/表.csv",
        "A/表2.csv",
        "使用 MPa",
        "实验条件",
    ):
        assert value in text
    assert relay["internal"] not in text
    record = receipt.with_name("记录.json")
    saved = json.loads(record.read_text())
    assert saved["relay"] == relay
    saved["relay"]["internal"] = "改写"
    record.write_text(json.dumps(saved, ensure_ascii=False, indent=2))
    with pytest.raises(ValueError, match="归档校验失败"):
        archive.history(tmp_path)


def test_pre_relay_snapshot_remains_readable(tmp_path):
    stamp = "2026-01-01T12:00:00.000000+08:00"
    record = dict(
        topic="X", summary="报告", next="", generation="g1", at=stamp, files=[]
    )
    raw = json.dumps(record, ensure_ascii=False, indent=2).encode()
    entry = (
        tmp_path / "成果" / "X" / ("2026-01-01-" + hashlib.sha256(raw).hexdigest()[:16])
    )
    entry.mkdir(parents=True)
    (entry / "记录.json").write_bytes(raw)
    receipt = entry / "回执.md"
    receipt.write_text(
        f"# 任务归档 · `X`\n\n{stamp}\n\n## 本次工作\n\n    报告\n\n## 依据版本\n\n    g1\n"
    )
    assert archive.history(tmp_path) == [
        dict(record, path=str(receipt.relative_to(tmp_path)))
    ]


def test_collect_does_not_open_special_files(tmp_path):
    import os

    root = tmp_path / _WORK
    root.mkdir(parents=True)
    os.mkfifo(root / "stream")
    (root / "__pycache__").touch()
    (root / "旧表.bak").touch()
    assert archive.collect(tmp_path, _WORK) == []


def test_relay_without_decisions_is_valid(tmp_path):
    relay = dict(goal="核对图注", status="done", decisions=[])
    row = archive.write(tmp_path, request(relay=relay))
    text = (tmp_path / row["path"]).read_text()
    assert "核对图注" in text and "决策记录" not in text
    assert archive.history(tmp_path) == [row]
