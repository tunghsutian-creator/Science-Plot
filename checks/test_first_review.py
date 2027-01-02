"""First review is per study. Auto-open and local onboarding have separate lifetimes."""

import json
from pathlib import Path

import pytest

from sciplot_core.study import daemon, handle, mcp, mcp_results
from test_entrypoint_parity import stdio, study
from test_workbench_daemon import create

pytestmark = pytest.mark.usefixtures("study_home")


def test_first_pending_and_after_removing_everything(tmp_path):
    body = create(tmp_path)
    assert "first_review_guide" not in study(tmp_path, op="open_workbench")
    first, opened = stdio(tmp_path, [("study_propose", body), ("open_workbench", {})])
    for reply in (first, opened):
        data = reply["structuredContent"]
        assert data["first_review_guide"] is True and "workbench_url" not in data
        assert "first_review_guide" in reply["content"][0]["text"]
    key = first["structuredContent"]["proposal_id"]
    assert (
        "first_review_guide"
        not in (tmp_path / ".sciplot/proposals" / key / "proposal.json").read_text()
    )
    study(tmp_path, op="accept", proposal_id=key)
    removed = study(tmp_path, op="propose", kind="remove", panels=["Fig1a"])
    assert "first_review_guide" not in removed
    study(tmp_path, op="accept", proposal_id=removed["proposal_id"])
    again = study(tmp_path, op="propose", **body)
    assert "first_review_guide" not in again
    assert "first_review_guide" not in study(tmp_path, op="open_workbench")


def test_workbench_link_and_truthful_open_state(tmp_path, persistent_papers, monkeypatch):
    body = create(tmp_path)
    monkeypatch.delenv("SCIPLOT_NO_DAEMON")
    link = "http://127.0.0.1:50001/?paper=example&proposal="
    monkeypatch.setattr(
        daemon,
        "ensure_running",
        lambda *args, **kw: dict(started=True, first=True, workbench_url=link + kw["proposal_id"]),
    )
    first = handle(tmp_path, dict(op="propose", **body))
    url = link + first["proposal_id"]
    assert first["workbench_url"] == url and first["workbench_opened"] is False
    monkeypatch.delenv("SCIPLOT_NO_BROWSER")
    for success in (True, False):
        monkeypatch.setattr("webbrowser.open", lambda target, ok=success: target == url and ok)
        reply = mcp.call(tmp_path, None, dict(name="sciplot_open_workbench", arguments={}))
        data = reply["structuredContent"]
        assert data["first_review_guide"] and data["workbench_url"] == url
        assert data["workbench_opened"] is success and url in reply["content"][0]["text"]
    proposed = mcp.call(
        tmp_path,
        None,
        dict(name="sciplot_study_propose", arguments=dict(body, return_preview=True)),
    )
    assert [block["type"] for block in proposed["content"]] == ["text", "image"]
    data = proposed["structuredContent"]
    assert data["workbench_url"] == link + data["proposal_id"] and data["first_review_guide"]
    assert json.loads(proposed["content"][0]["text"])["workbench_opened"] is False


@pytest.mark.parametrize("op", ["propose", "workbench"])
def test_bounded_first_receipt(op, monkeypatch):
    monkeypatch.setattr(mcp_results, "BUDGET", 1500)
    guide = dict(
        first_review_guide=True, workbench_url="http://127.0.0.1:50001/", workbench_opened=True
    )
    data = dict(**guide, app=dict(paper="test"), title="x" * 1800)
    result = mcp_results.bounded(mcp_results.answer(data), op, None, paper="test")
    assert guide.items() <= result["structuredContent"].items()


def test_guide_contract():
    skill = Path(__file__).resolve().parents[1] / "skill"
    for path in (skill / "SKILL.md", skill / "references/study-workflow.md"):
        text = path.read_text()
        for term in (
            "workbench_url",
            "first_review_guide",
            "三行中文",
            "sciplot_open_workbench",
            "workbench_opened",
            "候选图",
            "采纳",
            "Box-Pin",
            "复制 AI 返修指令",
            "1:1",
            "投稿",
        ):
            assert term in text
        # Inline proof accompanies the normal Workbench handoff, including on the first proposal.
        assert "chat_first" not in text and "return_preview=true" in text
        assert "measure=true" in text and "只读" in text
    assert all(word in text for word in ("Shift", "色卡"))
    root = (skill / "SKILL.md").read_text()
    guide = root.split("三行中文介绍工作台。")[1].split("\n\n不得")[0].strip().splitlines()
    assert "卷帘" not in "".join(guide) and "proposal_id" in text
    assert len(guide) == 3 and all(len(line) < 50 for line in guide)
