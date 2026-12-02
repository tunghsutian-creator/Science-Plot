"""Daily XY creation saves a named editable file without silently guessing science."""
import json
from pathlib import Path

import anyio
import pytest

from sciplot_core.cli import main
from sciplot_core.mcp_server.server import Adapter
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure


def _mcp(request, task_dir):
    async def run():
        result = await Adapter("daily").call("sciplot_task_start", {
            "request": request, "task_dir": str(task_dir),
        })
        return result.is_error, json.loads(result.content[0].text)
    return anyio.run(run)


@pytest.mark.focused
def test_raw_file_target_without_xy_preserves_path_and_requests_coordinates(tmp_path, capsys):
    orig, archive, task = (tmp_path / name for name in ("raw.csv", "New Figure.sciplot", "existing-route"))
    orig.write_text("Time (s),Stress (Pa)\n1,2\n2,3\n")
    original = orig.read_bytes()
    code = main(["task", "create", str(orig), "--project-file", str(archive), "--task-dir", str(task), "--json"])
    cli = json.loads(capsys.readouterr().out)
    assert code == 1 and cli["reason_code"] == "project_file_coordinates_required"
    mcp_error, mcp = _mcp({"version": 1, "action": "create", "source": str(orig),
                           "project_file": str(archive)}, task)
    assert mcp_error and mcp["error"]["code"] == "project_file_coordinates_required"
    assert cli["repair"] == mcp["repair"]
    assert [issue["path"] for issue in cli["repair"]["issues"]] == ["/intent/x/quantity", "/intent/y/quantity"]
    assert cli["repair"]["request_template"] == {"version": 1, "action": "create", "sources": [str(orig)],
        "project_file": str(archive), "intent": {"x": {}, "y": {}}}
    assert orig.read_bytes() == original and set(tmp_path.iterdir()) == {orig}


@pytest.mark.comprehensive
def test_ordinary_cli_and_daily_mcp_share_explicit_archive_separate_from_delivery(tmp_path, capsys):
    raw = tmp_path / "original.csv"
    raw.write_text("Time,Stress\ns,Pa\nControl,Control\n1,1e-8\n2,1.5e-8\n3,2e-8\n4,1.2e-8\n")
    original = raw.read_bytes()
    cli_file, mcp_file = tmp_path / "human.sciplot", tmp_path / "agent.sciplot"
    request = {"version": 1, "action": "create", "sources": [str(raw)],
               "intent": {"x": {"quantity": "time"}, "y": {"quantity": "stress"}}}
    def cli(*args):
        code = main([*map(str, args), "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert code == 0, payload
        return payload

    first = cli("task", "create", raw, "--x", "time", "--y", "stress", "--project-file", cli_file,
                "--task-dir", tmp_path / "human-task")
    failed, other = _mcp({**request, "project_file": str(mcp_file)}, tmp_path / "agent-task")
    assert not failed, other
    assert set(tmp_path.iterdir()) - {tmp_path / ".sciplot_session_locks"} == {raw, cli_file, mcp_file, tmp_path / "human-task", tmp_path / "agent-task"}
    snapshots = {}
    specs = []
    for file, receipt in ((cli_file, first), (mcp_file, other)):
        assert receipt["result"]["status"] == "saved"
        snapshots[file] = file.read_bytes()
        with project_file_figure(file, receipt["result"]["plot_id"]) as (_, _, document):
            spec = figure_spec(document)
            assert spec["domain_semantics"] == "current_view_v2"
            assert [axis["unit"] for axis in spec["scales"]] == ["s", "Pa"]
            specs.append(spec)
    assert specs[0] == specs[1]

    directory = tmp_path / "explicit-delivery"
    packaged = cli("task", "create", raw, "--x", "time", "--y", "stress", "--out", directory,
                   "--task-dir", tmp_path / "packaged-task")
    assert packaged["status"] == "complete" and Path(packaged["project"]).is_dir()
    assert directory.is_dir() and list(directory.rglob("*.zip")) and list(directory.rglob("*.pdf"))
    selected = tmp_path / "selected-delivery"
    failed, formats = _mcp({**request, "out": str(selected), "formats": ["pdf"]}, tmp_path / "selected-task")
    assert not failed and formats["status"] == "complete", formats
    assert [p.suffix for p in selected.iterdir()] == [".pdf"]
    assert raw.read_bytes() == original and {p: p.read_bytes() for p in snapshots} == snapshots
