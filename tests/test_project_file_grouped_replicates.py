"""Bounded exact grouped observation from a sealed categorical study."""

from contextlib import closing
import csv
import json
import os
from pathlib import Path
import signal
from statistics import mean, stdev
import subprocess
import sys

import pytest

from sciplot_core._paths import REPO_ROOT
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.task_control import start_task

_SMALL, _SCALE = (2, 4), (10, 120)


def _create(tmp_path, size):
    samples, cells = size
    source = tmp_path / "Original measurements.csv"
    path = tmp_path / "Grouped study.sciplot"
    sample_ids = [f"{i:02d}" for i in range(samples)]
    conditions = ["Dry", "Wet"]
    selected_group = []
    with source.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Sample", "Condition", "Strength (MPa)", "Ancillary notes"])
        physical_row = 1
        for i in range(cells):
            for n, sample in enumerate([*sample_ids, "Omit"]):
                for k, condition in enumerate(conditions):
                    value = None if i == 1 else i * 2 + n / 10 + k / 100
                    if sample == "Omit":
                        value = 4029
                    writer.writerow([sample, condition, value, "unselected-column-sentinel"])
                    if n == k == 0:
                        selected_group.append((physical_row, value))
                    physical_row += 1
    sha = file_sha256(source)
    saved = start_task({
        "version": 1, "action": "create", "source": str(source), "project_file": str(path),
        "categorical": {"source_sha256": sha, "mode": "mean_sample_sd_n", "sample_column": 0,
            "condition_column": 1, "value_columns": [{"column_index": 2}], "include_categories": sample_ids,
            "category_order": sample_ids, "category_aliases": {"00": "Control"}, "condition_order": conditions,
            "table_selection": {"sheet": None, "header_rows": [0], "data_start_row": 1, "data_end_row": physical_row}},
        "missing_values": "exclude",
    }, task_dir=tmp_path / "task")
    assert saved["status"] == "complete", saved
    return path, source, sha, saved["result"]["plot_id"], selected_group


def _select(summary):
    report = summary["grouped_replicate_report"]
    target = next(key for key, member in report["targets"].items()
                  if member["sample"] == "00" and member["label"] == "Dry")
    return {**report["selector"], "target": target}


def _group(resp, sha, selected_group):
    observed = [x for _, x in selected_group if x is not None]
    average, sd = mean(observed), stdev(observed)
    assert resp["read_only"] is True and resp["point_count"] == len(selected_group)
    assert resp["source"]["sha256"] == sha and resp["source"]["sheet"] is None
    assert resp["group"] == {
        "label": "Dry", "sample": "00", "category_label": "Control", "condition": "Dry",
        "quantity": "Strength (MPa)", "unit": "MPa",
        "n": len(observed), "missing_n": 1, "ddof": 1,
        "mean": pytest.approx(average), "sample_sd": pytest.approx(sd),
        "plotted": pytest.approx({"mean": average, "low": average-sd, "high": average+sd}),
    }


def _points(resp, selected_group, start, end):
    assert resp["points"] == [
        {"point_index": i, "row_index": row, "column_index": 2, "value": val,
         "status": "excluded_missing" if val is None else "measured"}
        for i, (row, val) in enumerate(selected_group[start:end], start)
    ]
    assert "unselected-column-sentinel" not in json.dumps(resp) and "4029" not in repr(resp["points"])


@pytest.mark.comprehensive
@pytest.mark.parametrize("size", [_SMALL, _SCALE], ids=["small", "scale"])
def test_grouped_replicates_query_is_projected_only_for_one_exact_group(tmp_path, monkeypatch, size):
    from sciplot_core.project_lifecycle.project_file_grouped_replicates import read_grouped_replicates
    from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
    from sciplot_core.project_store.repository import FileProjectStore

    path, source, sha, plot, rows = _create(tmp_path, size)
    source.unlink()
    before = file_sha256(path)

    def unexpected_snapshot(*args, **kwargs):
        raise AssertionError("a logical operation must not ask for a full working projection")

    monkeypatch.setattr(FileProjectStore, "snapshot", unexpected_snapshot)
    monkeypatch.setenv("SCIPLOT_VEUSZ_ROOT", str(tmp_path / "no_renderer"))
    with closing(PlotService()) as service:
        summary = service.open(path, plot)
        selector = _select(summary)
        pure = service.open(path, plot, description=selector)
        _group(pure, sha, rows)
        assert "points" not in pure
        assert pure["revision_token"] == pure["observation_revision"] == pure["current_revision"] == summary["revision_token"]
        points = service.open(path, plot, description={**selector, "point_start": 0, "point_end": 4})
        _points(points, rows, 0, 4)
        with pytest.raises(EngineError) as wrong_range:
            service.open(path, plot, description={**selector, "point_start": len(rows)-1, "point_end": len(rows)+1})
        assert wrong_range.value.reason_code == "project_file_grouped_replicates_range_invalid"
        with pytest.raises(EngineError):
            service.open(path, plot, description={**selector, "target": "Control"})
    with project_file_figure(path, plot, logical=True) as (session, owner, document):
        held = read_grouped_replicates(session, owner, document, {**selector, "point_start": len(rows)-1}, page_size=20)
        _points(held, rows, len(rows)-1, len(rows))
    assert file_sha256(path) == before


@pytest.mark.comprehensive
def test_public_grouped_replicates_cli_and_daily_preserve_historical_revision(tmp_path):
    import anyio
    from mcp import Client

    from sciplot_core.plot_protocol.paths import read_owner
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _call, _parameters

    path, source, sha, plot, rows = _create(tmp_path, _SMALL)
    env = {**os.environ, "SCIPLOT_PYTHON": sys.executable}
    no_render = {**env, "SCIPLOT_VEUSZ_ROOT": str(tmp_path / "no_renderer")}

    def cli(*args, code=0, environment=env):
        done = subprocess.run([str(REPO_ROOT / "skill/scripts/sciplot"), "plot", *map(str, args), "--direct", "--json"],
                              env=environment, cwd=tmp_path, capture_output=True, text=True, timeout=60, check=False)
        assert done.returncode == code, done.stdout + done.stderr
        return json.loads(done.stdout)

    before = cli("open", path, "--figure", plot)
    source.unlink()
    receipt = tmp_path / "axis.json"
    receipt.write_text(json.dumps({"mode": "apply", "plot_id": plot, "base_revision": 0, "idempotency_key": "new-axis",
        "target_id": "axis:y", "property": "axis.label", "value": "Strength (MPa) revised"}))
    saved = cli("intent", path, "--request", receipt)
    latest = cli("open", path, "--figure", plot)
    assert saved["status"] == "saved" and saved["revision"] == 1
    assert latest["scientific_hash"] == before["scientific_hash"]
    selector = {**_select(before), "point_start": 0, "point_end": 4}
    token = tmp_path / "original revision.json"
    token.write_text(json.dumps(before["revision_token"]))
    historical = cli("open", path, "--figure", plot, "--scope", "grouped_replicates", "--target-id", selector["target"],
                     "--project-id", before["project_id"], "--revision-token", token, "--point-start", 0, "--point-end", 4,
                     environment=no_render)
    _group(historical, sha, rows)
    _points(historical, rows, 0, 4)
    digest = file_sha256(path)
    assert historical["observation_revision"] == before["revision_token"]
    assert historical["current_revision"] == latest["revision_token"]
    with socket_directory(prefix="sp-group-", dir="/tmp") as directory:
        socket = Path(directory) / "engine.sock"
        server = _parameters(cli=True, profile="daily")
        server.env = {**(server.env or {}), **no_render, "SCIPLOT_ENGINE_SOCKET": str(socket)}

        async def exercise():
            async with Client(server, read_timeout_seconds=60) as client:
                call = {"target": str(path), "figure_id": plot}
                exact = await _call(client, "sciplot_project_open", {**call, "description": selector})
                assert exact == historical
                current = await _call(client, "sciplot_project_open", {**call, "description": {
                    **selector, "expected_revision": latest["revision_token"]}})
                assert current["revision_token"] == latest["revision_token"]
                assert current["points"] == historical["points"]
                for change in ({"expected_project_id": "different"},
                               {"expected_revision": {**before["revision_token"], "presentation_hash": "a" * 64}},
                               {"point_end": 101}, {"point_start": True}):
                    result = await client.call_tool("sciplot_project_open", {**call, "description": {**selector, **change}})
                    assert result.is_error and "group" not in result.structured_content
                missing = {key: val for key, val in selector.items() if key not in
                           {"expected_project_id", "expected_revision"}}
                denied = await client.call_tool("sciplot_project_open", {**call, "description": missing})
                assert denied.is_error and "group" not in denied.structured_content

        try:
            anyio.run(exercise)
        finally:
            if socket.exists():
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)
    assert file_sha256(path) == digest
