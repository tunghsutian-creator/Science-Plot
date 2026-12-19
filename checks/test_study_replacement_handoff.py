"""An intact table from a former batch can block results without hiding new work."""

import pytest

from sciplot_core.study import handle
from test_study_local_redraw import _project
from test_study_plotdata import FULL, SPEC, commit, run, start, tables

EXPORT = "收件箱/更正导出.csv"
NEW = FULL.replace("22", "24")


def pause(folder, topic="拉伸", goal="更正图 5c", todo="按新导出重制 A 表"):
    run(folder, "begin", topic=topic, goal=goal)
    saved = run(folder, "finish", status="paused", summary="待复算", next=todo)
    return dict(goal=goal, next=todo, receipt=saved["receipt"])


def review(folder, op="resume", **kwargs):
    result = handle(folder, dict(op=op, **kwargs))
    assert result["state"] == "review"
    assert not {"summary", "next", "latest", "decisions", "goal"} & result.keys()
    assert result["plot_data"][0]["outdated"]
    return result


@pytest.fixture
def switched(tmp_path):
    folder = tmp_path / "study"
    _project(folder)
    (folder / EXPORT).write_text(NEW)
    run(folder, "update", topic="拉伸", summary="更正批次", sources=[EXPORT])
    return folder


def test_resume_only_returns_latest_paused_task_in_current_context(switched):
    old = tables(switched)[0]["path"]
    pause(switched, goal="检查单位", todo="核对 MPa")
    latest = pause(switched)
    assert "replacement" not in review(switched, "handoff", topic="拉伸")
    result = review(switched)
    assert result["sources"]["items"] == [old]
    assert result["replacement"] == latest
    assert (switched / old).read_text() == FULL


def test_other_topic_cannot_supply_or_hide_a_replacement(switched):
    expected = pause(switched)
    run(switched, "update", topic="弯曲", summary="独立主题", sources=[])
    other = pause(switched, "弯曲", "检查图 6", "确认单位")
    current = handle(switched, dict(op="resume"))
    assert current["state"] == "paused" and current["next"] == other["next"]
    assert "replacement" not in current
    assert review(switched, topic="拉伸")["replacement"] == expected


@pytest.mark.parametrize("status", ["done", "abandoned"])
def test_closed_work_does_not_revive_earlier_pause(switched, status):
    pause(switched)
    run(switched, "begin", topic="拉伸")
    run(switched, "finish", status=status, summary="结束")
    assert "replacement" not in review(switched)


def test_previous_context_pause_is_not_a_new_task(tmp_path):
    folder = tmp_path / "study"
    _project(folder)
    saved = pause(folder, goal="检查旧表", todo="核对原导出")
    before = handle(folder, dict(op="resume"))
    assert before["state"] == "paused" and before["next"] == saved["next"]
    assert "replacement" not in before
    (folder / EXPORT).write_text(NEW)
    run(folder, "update", topic="拉伸", summary="更正批次", sources=[EXPORT])
    assert "replacement" not in review(folder)


@pytest.mark.parametrize("fault", ["table", "source", "panel"])
def test_additional_failure_blocks_replacement(switched, fault):
    panel = "收件箱/辅助.csv"
    if fault == "panel":
        (switched / panel).write_text("original")
        run(switched, "link", links={panel: dict(figure="5c", category="处理表")})
    pause(switched)
    key = dict(table=tables(switched)[0]["path"], source=EXPORT, panel=panel)[fault]
    (switched / key).write_text("tampered")
    result = review(switched)
    assert key in result["sources"]["items"]
    assert "replacement" not in result


def test_preserve_draft_then_resume_normally_after_new_publication(switched):
    pause(switched)
    old = tables(switched)[0]["path"]
    draft = start(switched, NEW)
    active = review(switched)
    assert "replacement" not in active
    assert (switched / active["draft"]).resolve() == draft.parent.resolve()
    assert draft.read_text() == NEW
    commit(switched)
    result = handle(switched, dict(op="resume"))
    assert result["state"] == "done" and result["summary"] == "已整理"
    assert "replacement" not in result
    [table] = result["plot_data"]
    assert not table["outdated"] and (switched / table["path"]).read_text() == NEW
    assert (switched / old).read_text() == FULL


def test_later_decision_prevents_stale_task_instructions(switched):
    pause(switched)
    run(
        switched,
        "decide",
        topic="拉伸",
        decisions=[dict(key="更正", state="open", text="重新核对", reason="范围待定")],
    )
    assert "replacement" not in review(switched)


def test_missing_or_corrupt_table_beyond_preview_blocks_replacement(tmp_path):
    folder = tmp_path / "study"
    _project(folder)
    draft = start(folder)
    specs = []
    for series in "BCDE":
        name = series + ".csv"
        draft.with_name(name).write_text(FULL.replace("22", str(ord(series))))
        specs.append(dict(SPEC, file=name, series=series))
    run(folder, "finish", status="done", summary="旧表", plot_data=specs)
    (folder / EXPORT).write_text(NEW)
    run(folder, "update", topic="拉伸", summary="更正批次", sources=[EXPORT])
    expected = pause(folder)
    assert review(folder)["replacement"] == expected
    path = folder / tables(folder)[-1]["path"]
    original = path.read_bytes()
    path.unlink()
    assert "replacement" not in review(folder)
    path.write_text("tampered")
    assert "replacement" not in review(folder)
    path.write_bytes(original)
    assert review(folder)["replacement"] == expected
