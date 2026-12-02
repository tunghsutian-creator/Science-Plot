"""The lowest finite G′ report observes the original saved science, not the display or renderer."""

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
from sciplot_core.materials_rules.analysis import frequency_terminal_analysis
from sciplot_core.materials_rules.curve_peak_metrics import terminal_observation_index, terminal_y_metrics_from_series
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_protocol.paths import read_owner
from sciplot_core.project_store import FileProjectStore
from test_rheology_mean_suite_publication import _mean_input


def test_terminal_observation_matches_legacy_finite_pair_and_stable_tie(tmp_path):
    x = [15., float("inf"), float("nan"), 6.25, .125, 6.25, 15., None]
    y = [280., 90., 8., 171., None, 169., 300., 99.]
    pairs = [("sample", x, y)]
    assert terminal_observation_index(x, y) == 3
    assert terminal_observation_index(x, y, x_boundary="highest") == 6
    assert terminal_observation_index([None, float("inf")], [12., 14.]) is None
    assert terminal_y_metrics_from_series(pairs, metric_name="bound", y_unit="Pa", x_boundary="highest") == [
        {"metric": "bound", "value": 300., "unit": "Pa", "status": "ok",
         "reason": "Storage modulus at the highest finite frequency."}]
    result = tmp_path / "terminal.csv"
    frequency_terminal_analysis(pairs, semantic={"axis_plan": {"y": {"canonical_unit": "Pa"}}}, output=result)
    assert result.read_bytes() == (b"metric,value,unit,status,reason\r\n"
                                   b"terminal_modulus,171.0,Pa,ok,Storage modulus at the lowest finite frequency.\r\n")


@pytest.mark.comprehensive
def test_legacy_bundled_frequency_report_current_and_historical_cli_daily(tmp_path):
    import anyio
    from mcp import Client

    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _call, _parameters

    source, originals = _mean_input(tmp_path)
    sha = {path.name: file_sha256(path) for path in originals}
    env = {**os.environ, "SCIPLOT_PYTHON": sys.executable}
    without_renderer = {**env, "SCIPLOT_VEUSZ_ROOT": str(tmp_path / "no-veusz")}

    def cli(*args, code=0, use_renderer=False):
        result = subprocess.run([str(REPO_ROOT / "skill/scripts/sciplot"), *map(str, args)], cwd=tmp_path,
                                env=env if use_renderer else without_renderer, capture_output=True, text=True,
                                timeout=90, check=False)
        assert result.returncode == code, result.stdout + result.stderr
        return json.loads(result.stdout)

    task = tmp_path / "legacy-task"
    result = cli("task", "create", source, "--rule", "rheology_frequency_sweep",
                 "--out", task, "--full", "--json", use_renderer=True)
    managed = result["result"]
    storage, loss, *_ = managed["figures"]
    store = FileProjectStore(Path(managed["project_dir"]))
    legacy_metrics = json.loads(store.read_bytes("analysis/analysis_metrics.json"))
    assert [row["value"] for row in legacy_metrics] == [565., 171., 515.]
    original = tmp_path / "old single file.sciplot"
    cli("project", "bundle-export", managed["project_dir"], "--single-file", "--out", original, "--json")
    assert sha == {path.name: file_sha256(path) for path in originals}
    new_dir = tmp_path / "moves without original data"
    new_dir.mkdir()
    archive = original.rename(new_dir / original.name)
    before = file_sha256(archive)
    shutil.rmtree(source)

    old = cli("plot", "open", archive, "--figure", storage["figure_id"], "--direct", "--json")
    plot = old["plot_id"]
    open_args = ("plot", "open", archive, "--figure", plot)
    discovery = old["frequency_terminal_report"]
    pooled, tied, third = discovery["targets"]
    assert [discovery["targets"][key]["sample"].split(" · ")[1] for key in (pooled, tied, third)] == [
        "210 °C", "150 °C", "170 °C"]
    loss_summary = cli("plot", "open", archive, "--figure", loss["figure_id"], "--direct", "--json")
    assert "frequency_terminal_report" not in loss_summary
    assert file_sha256(archive) == before
    token = tmp_path / "saved-revision.json"

    def terminal(summary, layer, *, code=0, plot_id=plot):
        token.write_text(json.dumps(summary["revision_token"]))
        return cli("plot", "open", archive, "--figure", plot_id, "--scope", "frequency_terminal", "--target-id", layer,
                   "--project-id", summary["project_id"], "--revision-token", token, "--direct", "--json", code=code)

    first = terminal(old, pooled)
    assert first["method"] == "lowest_finite_frequency"
    assert first["status"] == "ok" and first["metric"] == "terminal_modulus"
    point = first["endpoint"]
    assert (point["x"], point["y"], point["x_unit"], point["y_unit"], point["n"]) == (6.25, 565, "rad/s", "Pa", 2)
    assert [member["value"] for member in point["members"] if member["contributes"]] == [515., 615.]
    assert {member["file_name"]: member["sha256"] for member in point["members"]} == sha
    singleton = terminal(old, tied)
    endpoint = singleton["endpoint"]
    assert (endpoint["point_index"], endpoint["x"], endpoint["y"], endpoint["n"]) == (14, 6.25, 171., 1)
    assert endpoint["members"][0]["value"] == 171. and endpoint["members"][0]["sha256"] == sha["A.csv"]
    assert terminal(old, third)["endpoint"]["y"] == 515.
    assert file_sha256(archive) == before

    # Give an ordinary presentation alias the same text as a different quantity.
    # It cannot change the exact storage endpoint or select another plot's science.
    change = tmp_path / "display-only.json"
    change.write_text(json.dumps({"mode": "apply", "idempotency_key": "frequency-terminal-alias",
        "plot_id": plot, "base_revision": 0, "target_id": tied, "property": "series.display_label",
        "value": "Loss modulus?"}))
    assert cli("plot", "intent", archive, "--request", change, "--direct", "--json",
               use_renderer=True)["revision"] == 1
    current = cli(*open_args, "--direct", "--json")
    digest = file_sha256(archive)
    assert current["scientific_hash"] == old["scientific_hash"]
    assert current["frequency_terminal_report"]["targets"][tied]["label"] == "Loss modulus?"
    assert current["frequency_terminal_report"]["targets"][tied]["sample"] == singleton["sample"]

    # Deny use of the rendering owner in the in-process read as well.
    with closing(PlotService()) as service:
        old_summary = service.open(archive, plot, description={**discovery["selector"], "scope": "summary"})
        assert old_summary["frequency_terminal_report"] == discovery
        with pytest.MonkeyPatch.context() as patch:
            def no_render(*args, **kwargs):
                pytest.fail("sealed terminal observation must not dispatch native compilation")

            patch.setattr("sciplot_core.plot_backends.managed.ManagedVeuszCompiler.compile_ir", no_render)
            assert service.open(archive, plot, description={
                **discovery["selector"], "target": pooled})["endpoint"] == point

    actual = terminal(current, tied)
    historical = terminal(old, tied)
    assert actual["endpoint"] == historical["endpoint"] == endpoint
    assert historical["revision_token"] == old["revision_token"] and historical["current_revision"] == current["revision_token"]
    assert terminal(loss_summary, tied, code=1, plot_id=loss_summary["plot_id"])[
        "reason_code"] == "project_file_frequency_terminal_unsupported"
    assert "endpoint" not in terminal({**old, "revision_token": {**old["revision_token"],
        "scientific_hash": "f" * 64}}, tied, code=1)

    with socket_directory(prefix="sp-terminal-", dir="/tmp") as directory:
        socket = Path(directory) / "engine.sock"
        server = _parameters(cli=True, profile="daily")
        server.env = {**(server.env or {}), **without_renderer, "SCIPLOT_ENGINE_SOCKET": str(socket)}

        async def exercise():
            async with Client(server, read_timeout_seconds=60) as client:
                args = {"target": str(archive), "figure_id": plot}
                for summary, expected in ((old, historical), (current, actual)):
                    desc = {**summary["frequency_terminal_report"]["selector"], "target": tied}
                    assert await _call(client, "sciplot_project_open", {**args, "description": desc}) == expected
                    for extra in ({"window": {"min": 1, "max": 10, "unit": "rad/s"}}, {"point_start": 0}):
                        failed = await client.call_tool("sciplot_project_open", {**args, "description": {**desc, **extra}})
                        assert failed.is_error
                    desc.pop("expected_revision")
                    assert (await client.call_tool("sciplot_project_open", {**args, "description": desc})).is_error

        try:
            anyio.run(exercise)
        finally:
            if socket.exists():
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)
    assert file_sha256(archive) == digest
