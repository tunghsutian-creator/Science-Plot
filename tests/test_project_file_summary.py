"""Existing public transports observe the same saved archive without a renderer."""

from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

import pytest

from sciplot_core._paths import REPO_ROOT
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_protocol.paths import read_owner
from sciplot_core.project_lifecycle.project_file import create_project_file
from sciplot_core.project_store.repository import FileProjectStore


@pytest.mark.comprehensive
def test_relocated_project_file_opens_read_only_in_cli_and_daily_mcp(tmp_path):
    import anyio
    from mcp import Client
    from socket_fixture_helpers import socket_directory
    from test_figure_document import request_for_figure
    from test_mcp_stdio import _parameters

    root = tmp_path.resolve()
    original = root / "original"
    original.mkdir()
    project = original / "project"
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    with closing(PlotService()) as service:
        figures = []
        for label in ("甲", "乙"):
            source = original / label
            source.mkdir()
            request = request_for_figure(source)
            axes = request["template_definition"]["figure_spec"]["views"][0]["axes"]
            axes[0]["label"] = f"Frequency {label} (Hz)"
            if figures:
                axes[0]["id"] = "axis:x"
            request["idempotency_key"] = "first" if not figures else "second"
            saved = service.create(request, project=store.root)
            assert saved["ready_to_use"] and saved["revision"] == 0
            figures.append(saved)
    selected = figures[1]
    assert selected["plot_id"] != figures[0]["plot_id"]
    snapshot = store.snapshot()
    archive = original / "模量数据.sciplot"
    receipt = create_project_file(archive, store, expected_generation=snapshot["generation"])
    folder = root / "移入 (测试)"
    folder.mkdir()
    moved = archive.rename(folder / "新料 1.14.sciplot")
    shutil.rmtree(original)

    scratch = root / "scratch"
    scratch.mkdir()
    read_env = {**os.environ, "TMPDIR": str(scratch), "SCIPLOT_PYTHON": sys.executable,
                "MPLCONFIGDIR": str(root / "mpl"),
                "SCIPLOT_VEUSZ_ROOT": str(root / "absent-renderer")}
    expected = {"kind": "sciplot_project_file_summary", "version": 1, "read_only": True,
                "project_file": str(moved), "project_id": snapshot["project_id"],
                "generation": receipt.generation,
                "edit_targets": {
                    "axis:x": {"kind": "axis", "label": "Frequency 乙 (Hz)", "properties": ["axis.label", "axis.ticks"]},
                    "axis:yl": {"kind": "axis", "label": "Modulus (Pa)", "properties": ["axis.label", "axis.ticks"]},
                    "layer:modulus": {"kind": "layer", "label": "Gprime", "properties": ["series.display_label"]},
                },
                **{key: selected[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash")}}

    expected["revision_token"] = {**{key: selected[key] for key in
                                  ("plot_id", "revision", "scientific_hash", "presentation_hash")},
                                  "authority": "managed"}

    def cli(target, *flags, action="open", returncode=0):
        run = subprocess.run(
            [str(REPO_ROOT / "skill/scripts/sciplot"), "plot", action, str(target), "--direct", "--json", *flags],
            env=read_env, cwd=root, capture_output=True, text=True, timeout=60, check=False,
        )
        assert run.returncode == returncode, run.stdout + run.stderr
        assert not list(scratch.iterdir())
        return json.loads(run.stdout)

    summary = cli(moved.relative_to(root), "--scope", "summary", "--figure", selected["plot_id"])
    assert summary == expected
    assert cli(moved, "--figure", figures[0]["plot_id"])["edit_targets"]["axis:xb"]["label"] == "Frequency 甲 (Hz)"
    no_selection = cli(moved, returncode=1)
    assert no_selection["reason_code"] == "project_file_figure_ambiguous"
    bad_selection = cli(moved, "--figure", "plot:unknown", returncode=1)
    assert bad_selection["reason_code"] == "project_file_figure_not_found"
    repair = no_selection["repair"]
    assert bad_selection["repair"] == repair
    assert repair["action"] == "select_figure"
    assert repair["project_file"] == str(moved) and repair["project_id"] == snapshot["project_id"]
    assert repair["generation"] == receipt.generation
    choices = {item["plot_id"]: item for item in repair["figures"]}
    assert set(choices) == {item["plot_id"] for item in figures}
    for created, label in zip(figures, ("甲", "乙"), strict=True):
        assert choices[created["plot_id"]]["label"] == f"Modulus (Pa) vs Frequency {label} (Hz) · Gprime"
    plain = subprocess.run(
        [str(REPO_ROOT / "skill/scripts/sciplot"), "plot", "open", str(moved), "--direct"],
        env=read_env, cwd=root, capture_output=True, text=True, timeout=60, check=False,
    )
    assert plain.returncode == 1 and not plain.stdout
    for choice in choices.values():
        assert f"{choice['label']}  --figure {choice['plot_id']}" in plain.stderr
    selected_arguments = choices[selected["plot_id"]]["open_arguments"]
    assert selected_arguments == {"target": str(moved), "figure_id": selected["plot_id"],
                                  "description": {"scope": "summary"}}
    target, axis = next((target, axis) for target, axis in summary["edit_targets"].items()
                        if axis["label"] == "Frequency 乙 (Hz)")
    plan_request = {"mode": "plan", "plot_id": summary["plot_id"], "base_revision": summary["revision"],
                    "idempotency_key": "selected-axis", "target_id": target, "property": axis["properties"][0],
                    "value": "Revised frequency (Hz)"}
    plan_path = root / "plan.json"
    plan_path.write_text(json.dumps(plan_request))
    plan = cli(summary["project_file"], "--request", str(plan_path), action="intent")
    assert plan["status"] == "ready" and plan["before"] == axis["label"] and plan["saved"] is False
    assert plan["target_context"]["unit"] == "Hz"
    assert plan["apply_request"] == {**plan_request, "mode": "apply", "expected_project_id": summary["project_id"],
                                     "expected_revision": summary["revision_token"]}
    assert str(scratch) not in str(plan) and str(original) not in str(plan)

    aliases = root / "aliases"
    aliases.mkdir()
    alias = aliases / "alias.sciplot"
    alias.symlink_to(moved)
    assert cli(alias, "--figure", selected["plot_id"], returncode=1)["reason_code"] == "project_file_invalid"

    with socket_directory(prefix="sp-file-", dir="/tmp") as directory:
        socket = Path(directory) / "engine.sock"
        parameters = _parameters(cli=True, profile="daily")
        parameters.env = {**(parameters.env or {}), **read_env, "SCIPLOT_ENGINE_SOCKET": str(socket)}

        async def check_mcp():
            async with Client(parameters, read_timeout_seconds=60) as client:
                args = {"target": str(moved), "figure_id": selected["plot_id"]}
                rejected = await client.call_tool("sciplot_project_open", {"target": str(moved),
                                                                          "figure_id": "plot:unknown"})
                assert rejected.is_error and rejected.structured_content["repair"] == repair
                mcp_choice = next(choice for choice in rejected.structured_content["repair"]["figures"]
                                  if choice["plot_id"] == selected["plot_id"])
                assert mcp_choice["label"] == "Modulus (Pa) vs Frequency 乙 (Hz) · Gprime"
                result = await client.call_tool("sciplot_project_open", mcp_choice["open_arguments"])
                assert not result.is_error, result.content
                assert result.structured_content == expected
                planned = await client.call_tool("sciplot_plot_intent",
                                                 {"plot": result.structured_content["project_file"],
                                                  "request": plan_request})
                assert not planned.is_error, planned.content
                assert planned.structured_content == plan
                assert not (await client.list_resources()).resources
                for arguments, code in (
                    ({**args, "figure_id": "plot:unknown"}, "project_file_figure_not_found"),
                    ({**args, "description": {"scope": "edit", "target": "axis:xb", "property": "axis.label"}},
                     "project_file_summary_only"),
                    ({**args, "target": str(alias)}, "project_file_invalid"),
                ):
                    rejected = await client.call_tool("sciplot_project_open", arguments)
                    assert rejected.is_error and rejected.structured_content["error"]["code"] == code
                    assert str(scratch) not in str(rejected.structured_content)
                assert not list(scratch.iterdir())

        try:
            anyio.run(check_mcp)
        finally:
            if socket.exists():
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)

    assert not original.exists()
    assert list(folder.iterdir()) == [moved]
    assert file_sha256(moved) == receipt.sha256


@pytest.mark.comprehensive
def test_exact_historical_curve_observation_reopens_offline_through_cli_and_daily_mcp(tmp_path):
    import anyio
    from mcp import Client
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _parameters
    from test_project_file_source_correction import _request, _workbook

    original, corrected = (tmp_path / name / "study.xlsx" for name in ("original", "corrected"))
    _workbook(original)
    _workbook(corrected, modulus=13)
    old_sha, current_sha = file_sha256(original), file_sha256(corrected)
    project = tmp_path / "build"
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    with closing(PlotService()) as service:
        request_dir = tmp_path / "request"
        request_dir.mkdir()
        made = service.create(_request(request_dir, original, "Measured"), project=project)
        assert made["ready_to_use"], made
    archive = tmp_path / "study.sciplot"
    create_project_file(archive, store, expected_generation=store.snapshot()["generation"])
    plot_id = made["plot_id"]
    cli_path = REPO_ROOT / "skill/scripts/sciplot"
    read_env = {**os.environ, "SCIPLOT_PYTHON": sys.executable}

    def cli(*args, code=0, env=read_env):
        proc = subprocess.run([str(cli_path), "plot", *map(str, args), "--direct", "--json"],
                              env=env, cwd=tmp_path, capture_output=True, text=True, timeout=80, check=False)
        assert proc.returncode == code, proc.stdout + proc.stderr
        return json.loads(proc.stdout)

    old_open = cli("open", archive, "--figure", plot_id)
    project_id = old_open["project_id"]
    replacement = ("replace-series-source", archive, corrected, "--plot-id", plot_id, "--revision", "0",
                   "--expected-generation", old_open["generation"], "--sheet", "Runs", "--x-column", "0",
                   "--y-column", "1", "--layer-id", "layer:modulus")
    approval = cli(*replacement)["apply_request"]
    saved = cli(*replacement, "--apply", "--plan-id", approval["plan_id"], "--source-sha256", approval["source_sha256"])
    assert saved["saved"] and saved["revision"] == 1
    original.unlink()
    corrected.unlink()
    shutil.rmtree(project)
    archive = archive.rename(tmp_path / "moved 测量.sciplot")
    before = file_sha256(archive)
    current_open = cli("open", archive, "--figure", plot_id)
    history_request = tmp_path / "history.json"
    history_request.write_text(json.dumps({"mode": "history", "plot_id": plot_id,
                                           "expected_project_id": project_id}))
    history = cli("rollback", archive, "--request", history_request, env=read_env)
    old_token, = [row["revision_token"] for row in history["history"]]
    current_token = current_open["revision_token"]
    assert old_token == old_open["revision_token"] and history["revision_token"] == current_token
    assert old_token["scientific_hash"] != current_token["scientific_hash"]

    pin = {"expected_project_id": project_id, "expected_revision": old_token}
    selector = {**pin, "scope": "curve_trace", "target": "layer:modulus", "point_start": 0, "point_end": 4}
    token_path = tmp_path / "observed-revision.json"
    token_path.write_text(json.dumps(old_token))
    read_no_renderer = {**read_env, "SCIPLOT_VEUSZ_ROOT": str(tmp_path / "no-renderer")}
    args = ("open", archive, "--figure", plot_id)
    guard = ("--project-id", project_id, "--revision-token", token_path)
    curve = ("--scope", "curve_trace", "--target-id", "layer:modulus", "--point-start", 0, "--point-end", 4)
    old_summary = cli(*args, "--scope", "summary", *guard, env=read_no_renderer)
    assert old_summary["curve_trace_targets"] == {"layer:modulus": {"role": "measurement", "label": "Gprime"}}
    assert "edit_targets" not in old_summary
    old_trace = cli(*args, *curve, *guard, env=read_no_renderer)
    current_trace = cli(*args, *curve, env=read_no_renderer)
    for observation in (old_summary, old_trace):
        assert observation["project_id"] == project_id
        assert observation["generation"] == current_open["generation"]
        assert observation["current_revision"] == current_token
        assert observation["observation_revision"] == old_token and observation["revision"] == 0
    assert current_trace["revision"] == 1 and "observation_revision" not in current_trace
    assert [row["mapped"] for row in old_trace["points"]] == [
        {"x": 0., "y": 11.}, {"x": 5., "y": 5.}, {"x": 5., "y": None}, {"x": 10., "y": 15.}]
    assert [row["original"]["y"] for row in old_trace["points"]] == [
        {"row_index": 2, "value": 11.}, {"row_index": 3, "value": 5.},
        {"row_index": 4, "value": None}, {"row_index": 5, "value": 15.}]
    assert old_trace["coordinates"]["x"]["original"]["unit"] == "Hz"
    assert old_trace["coordinates"]["y"]["original"]["unit"] == "Pa"
    assert old_trace["coordinates"]["y"]["original"]["file_name"] == "study.xlsx"
    assert old_trace["coordinates"]["y"]["original"]["sha256"] == old_sha
    assert current_trace["coordinates"]["y"]["original"]["sha256"] == current_sha
    assert current_trace["first"]["original"]["y"] == {"row_index": 2, "value": 13.}
    assert cli(*args, *curve, "--project-id", project_id, code=1)["reason_code"] == "invalid_rpc_params"

    with socket_directory(prefix="sp-history-", dir="/tmp") as directory:
        socket = Path(directory) / "engine.sock"
        parameters = _parameters(cli=True, profile="daily")
        parameters.env = {**(parameters.env or {}), **read_no_renderer, "SCIPLOT_ENGINE_SOCKET": str(socket)}

        async def scenario():
            async with Client(parameters, read_timeout_seconds=60) as client:
                opened = {"target": str(archive), "figure_id": plot_id}
                result = await client.call_tool("sciplot_project_open", {**opened, "description": selector})
                assert not result.is_error and result.structured_content == old_trace
                chosen_current = await client.call_tool("sciplot_project_open", {
                    **opened, "description": {**selector, "expected_revision": current_token}})
                assert not chosen_current.is_error
                assert chosen_current.structured_content == {**current_trace, "current_revision": current_token,
                                                             "observation_revision": current_token}
                for invalid, reason in (
                    ({"expected_project_id": "another-archive"}, "project_file_identity_conflict"),
                    ({"expected_revision": {**old_token, "plot_id": "plot:another"}}, "project_file_revision_conflict"),
                    ({"expected_revision": {**old_token, "scientific_hash": "0" * 64}}, "project_file_revision_conflict"),
                    ({"expected_revision": {**old_token, "presentation_hash": "0" * 64}}, "project_file_revision_conflict"),
                    ({"expected_revision": {**old_token, "revision": 8}}, "project_file_revision_conflict"),
                    ({"point_end": 101}, "invalid_rpc_params"),
                ):
                    rejected = await client.call_tool("sciplot_project_open", {
                        **opened, "description": {**selector, **invalid}})
                    assert rejected.is_error and rejected.structured_content["error"]["code"] == reason, rejected.content
                no_figure = await client.call_tool("sciplot_project_open", {"target": str(archive), "description": selector})
                assert no_figure.is_error
                assert no_figure.structured_content["error"]["code"] == "project_file_revision_figure_required"

        try:
            anyio.run(scenario)
        finally:
            if (engine := read_owner(socket)) is not None:
                os.kill(engine["pid"], signal.SIGTERM)
    assert file_sha256(archive) == before
