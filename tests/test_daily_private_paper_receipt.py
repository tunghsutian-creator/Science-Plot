from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from sciplot_core import task_papers
from sciplot_core.mcp_server.daily_schema_projection import discovery_tool
from sciplot_core.mcp_server.schemas import tool_definitions
from sciplot_core.mcp_server.services import invoke_owner
from sciplot_core.task_contract import TaskControlError


def test_private_review_selects_one_normalized_checkpoint_and_explicit_path_is_preserved(tmp_path, monkeypatch):
    import platformdirs

    monkeypatch.setattr(platformdirs, "user_state_path", lambda _: tmp_path / "state")
    calls = []
    def normalize(req, **_):
        return {**req, "out": str(tmp_path / Path(req["out"]))}
    monkeypatch.setattr(task_papers, "normalize_archive_paper_request", normalize)
    monkeypatch.setattr(task_papers, "_start_archive_paper", lambda root, req: calls.append((root, req)))
    monkeypatch.chdir(tmp_path)
    request = {"project_file": "sample.sciplot", "out": "deliver", "mode": "review"}
    invoke_owner("sciplot_paper_start", {"request": request}, daily=True)
    invoke_owner("sciplot_paper_start", {"request": {**request, "out": str(tmp_path / "deliver")}}, daily=True)
    assert calls[0] == calls[1]
    assert calls[0][0].parent == tmp_path / "state" / "tasks"
    invoke_owner("sciplot_paper_start", {"request": request, "paper_dir": "explicit"}, daily=True)
    assert calls[-1][0] == tmp_path / "explicit"
    for invalid in ({**request, "mode": "publish"}, {**request, "out": "   "}):
        with pytest.raises(TaskControlError):
            invoke_owner("sciplot_paper_start", {"request": invalid}, daily=True)
    monkeypatch.setattr(platformdirs, "user_state_path", lambda _: Path("relative"))
    with pytest.raises(TaskControlError, match="no absolute app state"):
        invoke_owner("sciplot_paper_start", {"request": request}, daily=True)
    assert len(calls) == 3


def test_daily_discovery_and_execution_allow_only_path_omission():
    for profile in ("daily", "expert"):
        full = next(tool for tool in tool_definitions(profile) if tool.name == "sciplot_paper_start")
        tools = [full, discovery_tool(full)] if profile == "daily" else [full]
        for tool in tools:
            schema = tool.input_schema
            assert ("paper_dir" in schema["required"]) == (profile == "expert")
            path = Draft202012Validator(schema["properties"]["paper_dir"])
            assert not path.is_valid(None)
            assert path.is_valid("explicit relative receipt")
            if profile == "daily":
                assert not path.is_valid("   ")
