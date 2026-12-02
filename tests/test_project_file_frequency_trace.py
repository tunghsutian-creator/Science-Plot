"""The portable studio exports retain the true per-metric experiment witnesses."""
import json
import math
from pathlib import Path
import shutil
import sys

import anyio
import pytest
from mcp import ClientSession
from mcp.client.stdio import stdio_client

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from test_mcp_stdio import _call, _parameters
from test_rheology_mean_suite_publication import _mean_input


def _selective_inputs(root):
    raw, (a, b) = _mean_input(root)
    lines = b.read_text(encoding="utf-16").splitlines()
    for index, line in enumerate(lines):
        cells = line.split("\t")
        if cells[0] == "Interval data:":
            cells[11] = "Complex Viscosity"  # a measured magnitude, unlike A's Im column
        elif len(cells) == 12 and cells[0] == "" and cells[1].isdigit():
            cells[11] = "20000"  # deliberately distinct from reconstructed magnitude
            if index == 25:
                cells[6] = ""  # physically missing tan δ at shared ω = 6.25
            if index == 24:
                cells[3] = "7.0"  # a distinct actual x; no nearest/interpolation
        lines[index] = "\t".join(cells)
    b.write_text("\n".join(lines), encoding="utf-16")
    return raw, {p.name: file_sha256(p) for p in (a, b)}


@pytest.mark.comprehensive
def test_standard_frequency_curves_keep_offline_contributors_for_each_metric_and_revision(tmp_path, capsys, monkeypatch):
    root = tmp_path.resolve()
    raw, shas = _selective_inputs(root)
    metrics = ("storage_modulus", "loss_modulus", "loss_factor", "complex_viscosity")

    def call(*args, ok=True):
        result = main([*map(str, args), "--json"])
        reply = json.loads(capsys.readouterr().out)
        assert result == (0 if ok else 1), reply
        return reply

    def wire(name, payload):
        path = root / f"{name}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    # Deliberately use the original public directory creation + generic bundle;
    # this archive predates any R14-specific format or direct creator.
    start = call("task", "create", raw, "--rule", "rheology_frequency_sweep", "--out", root / "Exports",
                 "--task-dir", root / "task", "--full")
    assert start["status"] == "complete"
    project_dir = Path(start["project"])
    current_archive = root / "Native study.sciplot"
    call("project", "bundle-export", project_dir, "--single-file", "--out", current_archive)
    figures = {entry["figure_id"].removesuffix("_vs_frequency"): entry["plot_id"]
               for entry in call("project", "catalog", current_archive)["items"]}
    assert set(figures) == set(metrics)
    original = call("plot", "open", current_archive, "--figure", figures["storage_modulus"], "--direct")
    assert original["curve_trace_targets"]["layer:response:0"]["frequency_sweep"] is True
    intent = {"mode": "plan", "plot_id": original["plot_id"], "base_revision": original["revision"],
              "expected_project_id": original["project_id"],
              "expected_revision": original["revision_token"], "idempotency_key": "frequency-label-review",
              "property": "axis.label", "target_id": "axis:x", "value": "Angular frequency (rad/s)"}
    review = call("plot", "intent", current_archive, "--request", wire("intent", intent), "--direct")
    saved = call("plot", "intent", current_archive, "--request", wire("intent", review["apply_request"]), "--direct")
    assert saved["status"] == "saved" and saved["revision"] == 1
    pin_file = wire("revision", original["revision_token"])

    relocated = root / "offline" / current_archive.name
    relocated.parent.mkdir()
    current_archive.rename(relocated)
    shutil.rmtree(raw)
    shutil.rmtree(root / "Exports")
    if project_dir.exists():
        shutil.rmtree(project_dir)
    fence = file_sha256(relocated), relocated.stat().st_ino

    def never_render(*args, **kwargs):
        pytest.fail("Curve evidence is not a renderer or a second science computation.")

    monkeypatch.setattr(ManagedVeuszCompiler, "compile_ir", never_render)
    monkeypatch.setattr(ManagedVeuszCompiler, "export_ir", never_render)

    def read(metric, layer=0, *, pinned=False, end=3, ok=True):
        select = ["--project-id", original["project_id"], "--revision-token", pin_file] if pinned else []
        return call("plot", "open", relocated, "--figure", figures[metric], "--scope", "curve_trace",
                    "--target-id", f"layer:response:{layer}", "--point-start", "0", "--point-end", end,
                    *select, "--direct", ok=ok)

    reports = {metric: read(metric) for metric in metrics}
    for metric, report in reports.items():
        assert report["frequency_sweep"] == {"metric": metric, "mode": "pooled"}
        assert report["point_count"] == 17
        assert "original" not in report["coordinates"]["x"]  # not one original pair
        assert report["first"]["mapped"]["x"] == 6.25
        assert report["first"]["point_index"] == 0
        assert [row["row_index"] for row in report["first"]["contributors"]] == [25, 25]
        for name, row in zip(("A.csv", "B.csv"), report["first"]["contributors"], strict=True):
            assert (row["file_name"], row["sha256"], row["table_id"], row["block_id"]) == (name, shas[name], "table:0", "block:0")
            assert row["table_selection"]["header_rows"] == [7]
            assert row["inputs"]["angular_frequency"] == {"column_index": 3, "column_label": "Angular Frequency",
                                                           "unit": "[rad/s]", "value": 6.25}
        singleton = read(metric, 1)
        assert singleton["frequency_sweep"] == {"metric": metric, "mode": "singleton"}
        assert singleton["first"]["mapped"]["x"] == 100
        assert singleton["first"]["contributors"][0]["row_index"] == 33
        assert singleton["points"][1]["mapped"]["x"] == 50  # original descending
        assert singleton["last"]["mapped"]["x"] == 6.25

    gp = reports["storage_modulus"]
    assert gp["first"]["mapped"]["y"] == 565 and gp["first"]["contributor_count"] == 2
    assert [row["inputs"]["storage_modulus"]["value"] for row in gp["first"]["contributors"]] == [515, 615]
    assert [point["contributor_count"] for point in gp["points"]] == [2, 1, 1]
    assert [point["mapped"]["x"] for point in gp["points"]] == [6.25, 100/15, 7.]
    assert reports["loss_modulus"]["first"]["mapped"]["y"] == 45
    missing = reports["loss_factor"]["first"]
    assert missing["contributor_count"] == 1 and missing["mapped"]["y"] == 45/515
    assert missing["contributors"][0]["inputs"]["loss_factor"]["column_index"] == 6
    assert missing["contributors"][1]["inputs"]["loss_factor"]["value"] is None
    assert missing["contributors"][1]["contributes"] is False
    eta = reports["complex_viscosity"]["first"]
    derived, measured = eta["contributors"]
    assert derived["operation"] == "derived_complex_viscosity"
    assert [value["column_index"] for value in derived["inputs"].values()] == [3, 4, 5]
    assert measured["operation"] == "measured"
    assert measured["inputs"]["complex_viscosity"]["column_index"] == 11
    assert measured["inputs"]["complex_viscosity"]["value"] == 20000
    assert eta["mapped"]["y"] == pytest.approx((math.hypot(515, 45)/6.25*1000 + 20000)/2)
    assert read("storage_modulus", end=100, ok=False)["reason_code"] == "project_file_curve_trace_range_invalid"
    historic = read("storage_modulus", pinned=True)
    assert historic["revision"] == historic["observation_revision"]["revision"] == 0
    assert historic["current_revision"]["revision"] == gp["revision"] == 1 and historic["points"] == gp["points"]
    forged = {**original["revision_token"], "scientific_hash": "0" * 64}
    assert call("plot", "open", relocated, "--figure", original["plot_id"], "--scope", "curve_trace",
                "--target-id", "layer:response:0", "--project-id", original["project_id"],
                "--revision-token", wire("forged", forged), "--direct", ok=False)["reason_code"]
    assert (file_sha256(relocated), relocated.stat().st_ino) == fence

    async def sealed_mcp():
        async with stdio_client(_parameters(cli=True, profile="daily"), errlog=sys.__stderr__) as (read, write):
            async with ClientSession(read, write, read_timeout_seconds=60) as client:
                await client.initialize()
                exact = await _call(client, "sciplot_project_open", {"target": str(relocated), "figure_id": original["plot_id"],
                    "description": {"scope": "curve_trace", "target": "layer:response:0", "point_start": 0, "point_end": 3,
                                    "expected_project_id": original["project_id"], "expected_revision": original["revision_token"]}})
                assert exact == historic

    anyio.run(sealed_mcp)
    assert (file_sha256(relocated), relocated.stat().st_ino) == fence
