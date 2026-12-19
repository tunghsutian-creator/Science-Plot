"""Exercise relocation through the study API with disposable sources and receipts."""

import hashlib
import json
import os
from pathlib import Path
import shutil

import pytest

from sciplot_core.study import ENTRY, INDEX, PAGE, handle


KEY = "A/批次/数据.csv"
OTHER = "B/批次/数据.csv"
INBOX = "收件箱/补充.csv"
REJECTED = (ValueError, FileExistsError)


@pytest.fixture
def original(tmp_path):
    old = tmp_path / "原位置"
    study = old / "项目"
    for key, value in ((KEY, "12"), (OTHER, "34")):
        (old / key).parent.mkdir(parents=True)
        (old / key).write_text(value)
    handle(
        study,
        dict(
            op="init",
            title="迁移验证",
            inbox=True,
            roots={alias: str(old / alias) for alias in ("A", "B")},
            topics={"拉伸": dict(summary="已核对", sources=[KEY])},
        ),
    )
    (study / INBOX).write_text("56")
    (study / "空目录").mkdir()
    generation = handle(study, dict(op="sync"))["generation"]
    task = handle(
        study, dict(op="begin", generation=generation, topic="拉伸", goal="核对")
    )
    (Path(task["workdir"]) / "结果.csv").write_text("78")
    saved = handle(
        study,
        dict(
            op="finish", generation=task["generation"], summary="已完成", status="done"
        ),
    )
    return study, tmp_path / "迁移包", saved["generation"]


def prepare(study, pack, generation, **kwargs):
    request = dict(
        op="relocate", action="prepare", generation=generation, out=str(pack)
    )
    result = handle(study, request, **kwargs)
    digest = hashlib.sha256((pack / "迁移.json").read_bytes()).hexdigest()
    assert result["manifest_sha256"] == digest
    return digest


def restore(pack, digest, **kwargs):
    request = dict(op="relocate", action="restore", manifest_sha256=digest)
    return handle(pack, request, **kwargs)


@pytest.mark.parametrize("offline", [True, False])
def test_move_and_reopen(original, tmp_path, offline):
    study, pack, _ = original
    before = (study / INDEX).read_bytes()
    digest = prepare(*original)
    assert (study / INDEX).read_bytes() == before
    for name in (INDEX, ENTRY, PAGE):
        assert not (pack / "课题底本" / name).exists()
    moved = shutil.copytree(pack, tmp_path / "异址 副本")
    pack.rename(tmp_path / "停用包")
    if offline:
        study.parent.rename(tmp_path / "离线")
    else:
        (study.parent / KEY).write_text("90")

    result = restore(moved, digest)
    new = moved / "课题"
    sources = moved / "来源"
    state = json.loads((new / INDEX).read_text())
    assert state["config"]["roots"] == {k: str(sources / k) for k in ("A", "B")}
    assert str(new) in (new / ENTRY).read_text() and (new / PAGE).is_file()
    assert (sources / KEY).read_text() == "12" and (sources / OTHER).read_text() == "34"
    assert (new / "空目录").is_dir() and (new / INBOX).read_text() == "56"
    resumed = handle(new, dict(op="resume"))
    assert resumed["generation"] == result["generation"] == state["generation"]
    assert resumed["state"] == "done" and resumed["summary"] == "已完成"
    assert (new / resumed["folder"] / "处理结果/结果.csv").read_text() == "78"
    (sources / KEY).write_text("21")
    assert handle(new, dict(op="resume"))["state"] == "review"


def test_stale_evidence_is_not_reapproved(original):
    study, pack, _ = original
    (study.parent / KEY).write_text("21")
    stale = handle(study, dict(op="resume"))
    assert stale["state"] == "review"
    digest = prepare(study, pack, stale["generation"])
    restore(pack, digest)
    resumed = handle(pack / "课题", dict(op="resume"))
    assert resumed["state"] == "review" and "summary" not in resumed
    assert resumed["sources"]["items"] == [KEY]


@pytest.mark.parametrize(
    "fault",
    [
        "linked",
        "unlinked",
        "missing",
        "added",
        "symlink",
        "hardlink",
        "receipt",
        "inbox",
    ],
)
def test_reject_changed_payload_even_with_old_sources_available(
    original, tmp_path, fault
):
    _, pack, _ = original
    digest = prepare(*original)
    source = pack / "来源" / (KEY if fault == "linked" else OTHER)
    base = pack / "课题底本"
    if fault in ("linked", "unlinked", "inbox"):
        target = base / INBOX if fault == "inbox" else source
        stat = target.stat()
        target.write_bytes(target.read_bytes()[::-1])
        os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    elif fault == "missing":
        source.unlink()
    elif fault == "added":
        source.with_name("新增.csv").touch()
    elif fault == "receipt":
        next(base.rglob("回执.md")).write_text("改写")
    else:
        outside = source.rename(tmp_path / "外部.csv")
        if fault == "symlink":
            source.symlink_to(outside)
        else:
            source.hardlink_to(outside)
    with pytest.raises(REJECTED):
        restore(pack, digest)
    assert not (pack / "课题").exists()


@pytest.mark.parametrize("hardlink", [False, True])
def test_prepare_rejects_links_in_study(original, tmp_path, hardlink):
    study, pack, _ = original
    outside = tmp_path / "私人笔记"
    outside.write_text("原文")
    link = study / "空目录/笔记"
    if hardlink:
        link.hardlink_to(outside)
    else:
        link.symlink_to(outside)
    with pytest.raises(REJECTED):
        prepare(*original)
    assert not pack.exists() and outside.read_text() == "原文"


def test_prepare_requires_current_generation_and_local_caller(original):
    study, pack, generation = original
    with pytest.raises(ValueError):
        prepare(*original, browser=True)
    with pytest.raises(ValueError):
        prepare(study, pack, "0" * len(generation))
    (study.parent / OTHER).write_text("43")
    with pytest.raises(ValueError):
        prepare(*original)
    assert not pack.exists()


def test_restore_requires_external_digest_and_local_caller(original):
    _, pack, _ = original
    digest = prepare(*original)
    with pytest.raises(ValueError):
        restore(pack, digest, browser=True)
    with pytest.raises(ValueError):
        restore(pack, "0" * 64)
    manifest = pack / "迁移.json"
    manifest.write_bytes(manifest.read_bytes() + b" ")
    with pytest.raises(ValueError):
        restore(pack, digest)
    assert not (pack / "课题").exists()


def test_neither_phase_can_replace_existing_directory(original):
    _, pack, _ = original
    digest = prepare(*original)
    with pytest.raises(REJECTED):
        prepare(*original)
    output = pack / "课题"
    output.mkdir()
    marker = output / "笔记"
    marker.write_text("原文")
    with pytest.raises(REJECTED):
        restore(pack, digest)
    assert list(output.iterdir()) == [marker] and marker.read_text() == "原文"


def test_first_page_links_to_final_location(original):
    _, pack, _ = original
    restore(pack, prepare(*original))
    folder = pack / "课题"
    page = (folder / PAGE).read_text()
    payload = json.loads(page.split('id="index">')[1].split("</script>")[0])
    receipt = payload["history"][0]
    for row in [receipt, *receipt["files"], *payload["files"]]:
        path = Path(row["location"]["path"])
        assert path.is_file()
        assert path.is_relative_to(folder) or path.is_relative_to(pack / "来源")
        assert row["location"]["url"] == path.as_uri()
    assert payload["inbox"] == str(folder / "收件箱")
    assert str(folder / ENTRY) in page


@pytest.mark.parametrize("action", ["prepare", "restore"])
def test_failure_before_publication_can_retry(original, action, monkeypatch):
    from sciplot_core.study import relocation

    study, pack, _ = original
    baseline = (study / INDEX).read_bytes()
    if action == "prepare":

        def run():
            return prepare(*original)

        target = pack
    else:
        pin = prepare(*original)

        def run():
            return restore(pack, pin)

        target = pack / "课题"
    before = set(target.parent.iterdir())

    def interrupted(*args):
        raise OSError("interrupted")

    with monkeypatch.context() as m:
        m.setattr(relocation, "install_new_delivery", interrupted)
        with pytest.raises(OSError, match="interrupted"):
            run()
    assert not target.exists() and set(target.parent.iterdir()) == before
    assert (study / INDEX).read_bytes() == baseline
    run()
    assert target.is_dir()


def test_source_parent_is_not_rebound_through_a_link(original, tmp_path):
    study, pack, _ = original
    # Redirect one audited alias after init. Neither location may be copied.
    path = study.parent / "A"
    target = path.rename(tmp_path / "outside")
    path.symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError):
        prepare(*original)
    assert not pack.exists()


def test_no_nested_output_or_loss_of_local_edits(original):
    study, pack, gen = original
    for target in [study / "搬迁", study.parent / "A/批次/搬迁"]:
        with pytest.raises(ValueError):
            prepare(study, target, gen)
        assert not target.exists()
    (study / ENTRY).write_text("local edit")
    with pytest.raises(ValueError):
        prepare(*original)
    assert (study / ENTRY).read_text() == "local edit"
    assert not pack.exists()
