"""Synthetic study inputs only. No renderer, browser, or live project is needed."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
from io import BytesIO
import os

import pytest

from sciplot_core.study import inbox, inventory as inv


@pytest.fixture
def study(tmp_path):
    folder = tmp_path / "课题"
    config = dict(inbox=True, roots={}, rules=[], links={}, topics={})
    assert inv.scan(folder, config, {}) == {} and not folder.exists()
    folder.mkdir()
    box = inbox.ensure(folder)
    assert inbox.ensure(folder) == box == folder / "收件箱"
    return folder, box, config


def test_external_roots_stay_separate(study):
    folder, box, config = study
    source = folder.parent / "资料"
    source.mkdir()
    (source / "data.csv").write_bytes(b"outside")
    (box / "data.csv").write_bytes(b"inside")
    for roots in (
        {"收件箱": str(source)},
        {"D": str(folder)},
        {"D": str(box)},
        {"D": str(folder.parent)},
        {"D": str(source), "B": str(source)},
    ):
        with pytest.raises(ValueError):
            inv.scan(folder, dict(config, roots=roots), {})
    with pytest.raises(ValueError):
        inv.scan(folder, dict(config, inbox=False), {})
    external = {"D": str(source)}
    old = dict(config, roots=external, inbox=False)
    previous = inv.scan(folder, old, {})
    assert list(previous) == ["D/data.csv"]
    assert "sha256" not in previous["D/data.csv"]
    mixed = inv.scan(folder, dict(config, roots=external), previous)
    assert set(mixed) == {"收件箱/data.csv", "D/data.csv"}
    assert not inbox.queue(old, mixed)


def test_nested_finder_drops_and_explicit_classification(study):
    folder, box, config = study
    (folder / "AGENTS.md").write_text("not a source")
    outside = folder / "工作区"
    outside.mkdir()
    (outside / "draft.png").write_bytes(b"draft")
    batch = box / "批次"
    batch.mkdir()
    key = "收件箱/批次/3号-E4.CSV"
    raw = folder / key
    raw.write_bytes(b"a,b")
    (box / "photo.TIFF").write_bytes(b"pixels")
    (box / "instrument.unknown").write_bytes(b"signal")
    (batch / ".hidden").touch()
    (batch / "~$sheet.xlsx").touch()
    (box / "alias").symlink_to(outside)
    (box / "link").symlink_to(outside / "draft.png")
    (box / "hard").hardlink_to(outside / "draft.png")
    os.mkfifo(batch / "fifo")
    config["rules"] = [
        dict(pattern="收件箱/批次/*.csv", category="读数", experiment="拉伸")
    ]
    files = inv.scan(folder, config, {})
    assert set(files) == {key, "收件箱/photo.TIFF", "收件箱/instrument.unknown"}
    st = raw.stat()
    assert files[key] == dict(
        category="读数",
        experiment="拉伸",
        size=3,
        mtime_ns=st.st_mtime_ns,
        ctime_ns=st.st_ctime_ns,
        sha256=hashlib.sha256(b"a,b").hexdigest(),
    )
    assert files["收件箱/photo.TIFF"]["category"] == "图像"
    assert files["收件箱/instrument.unknown"]["category"] == "未分类"
    row = next(r for r in inbox.queue(config, files) if r["key"] == key)
    assert row == dict(key=key, size=3, category="读数", experiment="拉伸")
    inv.bind(config, {key: {"category": "复核表", "sample": "B"}}, files)
    inv.project(config, files)
    assert files[key]["category"] == "复核表"
    assert key not in {r["key"] for r in inbox.queue(config, files)}
    assert raw.read_bytes() == b"a,b"


def test_queue_uses_live_pins_and_never_transfers_identity(study):
    folder, box, config = study
    raw, sheet, copy, photo = [
        "收件箱/" + n for n in ("a.csv", "b.xlsx", "c.csv", "d.png")
    ]
    for key, data, stamp in (
        (raw, b"a", 1),
        (sheet, b"b", 3),
        (copy, b"a", 3),
        (photo, b"d", 4),
    ):
        (folder / key).write_bytes(data)
        os.utime(folder / key, (stamp, stamp))
    files = inv.scan(folder, config, {})
    rows = inbox.queue(config, files)
    assert [r["key"] for r in rows] == [photo, sheet, copy, raw]
    assert rows[2]["duplicate_of"] == raw and "duplicate_of" not in rows[3]
    inv.bind(config, {raw: {"related": sheet, "sample": "A"}}, files)
    config["topics"]["记录"] = inv.card("已检查", [photo, raw], files)
    assert [r["key"] for r in inbox.queue(config, files)] == [sheet, copy]
    (folder / sheet).write_bytes(b"z")
    (folder / photo).write_bytes(b"y")
    os.utime(folder / photo, (4, 4))
    refreshed = inv.scan(folder, config, files)
    topics, pending = inv.project(config, refreshed)
    assert set(topics["记录"]["stale"]) == {sheet, photo}
    assert pending == [raw] and "sample" not in refreshed[raw]
    assert {r["key"] for r in inbox.queue(config, refreshed)} == {
        raw,
        sheet,
        copy,
        photo,
    }
    inv.relink(config, {raw: {}}, refreshed)
    assert raw in {r["key"] for r in inbox.queue(config, refreshed)}


def test_upload_is_bounded_atomic_and_deduplicates_across_folders(study):
    folder, box, config = study
    (box / "data.csv").write_bytes(b"old")
    (box / "批次").mkdir()
    (box / "批次" / "x.csv").write_bytes(b"dup")
    assert inbox.ingest(folder, "copy.csv", BytesIO(b"dup"), 3) == {
        "key": "收件箱/批次/x.csv",
        "duplicate": True,
    }
    body = BytesIO(b"newnext request")
    result = inbox.ingest(folder, "data.csv", body, 3)
    assert body.read() == b"next request"
    assert result == {"key": "收件箱/data (2).csv", "duplicate": False}
    assert (box / "data.csv").read_bytes() == b"old"
    target = folder / result["key"]
    assert target.read_bytes() == b"new" and target.stat().st_nlink == 1
    assert not target.stat().st_mode & 0o111
    assert len(inv.scan(folder, config, {})) == 3


@pytest.mark.parametrize(
    "name",
    [
        "../outside.csv",
        "/abs.csv",
        "path/file.csv",
        "path\\file.csv",
        ".hidden.csv",
        "~$sheet.xlsx",
        "a\x00.csv",
        "file\n.csv",
        "a.csv.command",
        "run.py",
        "go.app",
        "file.html",
        "data.csv ",
        "bad:name.csv",
        "a" * 256 + ".csv",
    ],
)
def test_unsafe_upload_names(study, name):
    folder, box, _ = study
    with pytest.raises(ValueError):
        inbox.ingest(folder, name, BytesIO(b"ok"), 2)
    assert list(box.iterdir()) == []


def test_incomplete_body_and_publication_failures_are_clean(study, monkeypatch):
    folder, box, _ = study
    for length in (True, -1, 0, inbox.MAX_BYTES + 1, 6):
        with pytest.raises(ValueError):
            inbox.ingest(folder, "x.csv", BytesIO(b"short"), length)

    def fail(*args, **kwargs):
        raise OSError("no space")

    monkeypatch.setattr(os, "link", fail)
    with pytest.raises(OSError, match="no space"):
        inbox.ingest(folder, "x.csv", BytesIO(b"ok"), 2)
    assert list(box.iterdir()) == []


def test_replaced_root_cannot_redirect_upload_or_scan(study):
    folder, box, config = study
    moved, other = folder / "原目录", folder / "其他目录"
    other.mkdir()

    class ReplacingStream(BytesIO):
        def read(self, size):
            box.rename(moved)
            box.symlink_to(other)
            return super().read(size)

    with pytest.raises(ValueError, match="替换"):
        inbox.ingest(folder, "x.csv", ReplacingStream(b"ok"), 2)
    with pytest.raises((ValueError, OSError)):
        inbox.ensure(folder)
    with pytest.raises((ValueError, OSError)):
        inbox.ingest(folder, "x.csv", BytesIO(b"ok"), 2)
    with pytest.raises((ValueError, OSError)):
        inv.scan(folder, config, {})
    assert list(moved.iterdir()) == list(other.iterdir()) == []


def test_move_at_publication_does_not_leave_an_unreported_copy(study, monkeypatch):
    folder, box, _ = study
    moved = folder / "旧目录"
    link = os.link

    def move_and_link(*args, **kwargs):
        box.rename(moved)
        box.mkdir()
        (box / "data.csv").write_bytes(b"existing")
        link(*args, **kwargs)

    monkeypatch.setattr(os, "link", move_and_link)
    with pytest.raises(ValueError, match="替换"):
        inbox.ingest(folder, "data.csv", BytesIO(b"new"), 3)
    assert list(moved.iterdir()) == []
    assert (box / "data.csv").read_bytes() == b"existing"


def test_concurrent_uploads_keep_one_copy_per_content(study):
    folder, box, _ = study

    def upload(data):
        return inbox.ingest(folder, "测量.csv", BytesIO(data), len(data))

    with ThreadPoolExecutor(max_workers=4) as pool:
        replies = list(pool.map(upload, [b"a", b"b"] * 4))
    assert sum(not r["duplicate"] for r in replies) == 2
    assert sorted(p.read_bytes() for p in box.iterdir()) == [b"a", b"b"]
