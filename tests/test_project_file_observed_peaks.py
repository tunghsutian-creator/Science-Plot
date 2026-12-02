"""Measured extrema are a no-render read of one exact archived source and revision."""

from contextlib import closing
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_ir.observed_extrema import PeakInputError, observed_extrema
from sciplot_core.plot_protocol.paths import read_owner
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_append import project_file_create_xy
from sciplot_core.task_semantic_contract import validate_intent
from sciplot_core.task_semantic_creation import build_managed_request, prepare_plan


def _observe(service, path, summary, *, target=None, window=None, polarity="maximum"):
    targets = summary["observed_peak_targets"]
    target = target or next(iter(targets))
    return service.open(path, summary["plot_id"], description={
        "scope": "observed_peaks", "target": target, "expected_project_id": summary["project_id"],
        "expected_revision": summary["revision_token"], "window": window or targets[target]["window"],
        "polarity": polarity})


def _named(path, source, rule):
    x, y = ("temperature", "heat_flow") if rule == "dsc_curve" else ("wavenumber", "transmittance")
    intent = validate_intent({"rule_id": rule, "x": {"quantity": x, **(
        {"direction": "descending"} if rule == "ftir_spectrum" else {})}, "y": {"quantity": y}})
    plan = prepare_plan([source], intent)
    assert not plan["decisions"], plan
    request = build_managed_request({"request": {"intent": intent, "project_file": str(path), **(
        {"curve_display": "raw_overlay"} if rule == "ftir_spectrum" else {})}, "semantic_plan": plan,
        "semantic_choices": {}, "task_dir": str(path.parent / "task"), "intent_revision": 1})
    return project_file_create_xy(path, request, capabilities=COMPATIBILITY_CAPABILITIES)


def test_strict_indices_do_not_join_missing_values_plateaus_or_reversed_order():
    assert list(observed_extrema([0, 1, 2, 3, 4, 5, 6, 7], [9, 4, None, 2, 2, 1, 3, 8],
                                 (0, 7), "maximum")) == []
    assert list(observed_extrema([10, 9, 8, 7, 6], [0, -2, 1, -3, 0], (6, 10), "minimum")) == [1, 3]
    assert list(observed_extrema([10, 9, 8, 7, 6], [0, -2, 1, -3, 0], (8, 9), "maximum")) == [2]
    with pytest.raises(PeakInputError, match="Duplicate"):
        list(observed_extrema([0, 2, 1, 3, 2], [1, 2, 1, 4, 2], (0, 3), "maximum"))
    with pytest.raises(PeakInputError, match="monotonic"):
        list(observed_extrema([0, 2, 1], [1, 2, 1], (0, 2), "maximum"))


@pytest.mark.comprehensive
def test_offline_ftir_descending_and_dsc_exact_peak_neighbors(tmp_path):
    spectra = tmp_path / "measured spectrum.csv"
    spectra.write_text("Wavenumber,Transmittance\ncm^-1,%\nE3,E3\n1500,65\n1400,95\n1300,49\n1200,82\n1100,60\n")
    dsc = tmp_path / "measured calorimetry.csv"
    dsc.write_text("Temperature,Heat Flow\nC,W/g\nCooling,Cooling\n100,0\n112.5,-0.06\n125,0.30\n"
                   "137.5,-0.08\n150,-0.05\n162.5,0.25\n175,-0.03\n187.5,-0.10\n200,0.07\n")
    for source, rule, window, polarity, expected in (
        (spectra, "ftir_spectrum", {"min": 1150, "max": 1450, "unit": "cm^-1"}, "maximum",
         [(1400, 95, 4), (1200, 82, 6)]),
        (dsc, "dsc_curve", {"min": 120, "max": 160, "unit": "C"}, "minimum", [(137.5, -0.08, 6)]),
    ):
        path = tmp_path / f"{rule}.sciplot"
        sha = file_sha256(source)
        made = _named(path, source, rule)
        source.unlink()
        before = file_sha256(path)
        with closing(PlotService()) as service:
            summary = service.open(path, made["plot_id"])
            response = _observe(service, path, summary, window=window, polarity=polarity)
            assert response["revision_token"] == response["current_revision"] == summary["revision_token"]
            assert [item["neighbors"][1]["original"]["y"]["row_index"] for item in response["candidates"]] == [
                item[2] for item in expected]
            assert [(item["x"], item["y"]) for item in response["candidates"]] == [item[:2] for item in expected]
            for index, axis in enumerate(("x", "y")):
                original = response["coordinates"][axis]["original"]
                assert original["sha256"] == sha and original["column_index"] == index
                assert original["table_selection"]["sheet"] is None
            narrow = {**window, "min": window["min"] + 1, "max": window["min"] + 2}
            assert _observe(service, path, summary, window=narrow)["candidates"] == []
            with pytest.raises(EngineError) as wrong_unit:
                _observe(service, path, summary, window={**window, "unit": "Pa"}, polarity=polarity)
            assert wrong_unit.value.reason_code == "unit_mismatch"
        assert file_sha256(path) == before


def _workbook(path, rows):
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Runs"
    for row in (["Frequency", "Modulus", "Reference"], ["Hz", "Pa", "Pa"], *rows):
        sheet.append(row)
    workbook.save(path)


@pytest.mark.comprehensive
def test_public_exact_peaks_cli_mcp_never_substitutes_the_current_science(tmp_path):
    import anyio
    from mcp import Client

    from sciplot_core._paths import REPO_ROOT
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _call, _parameters
    from test_project_file_source_correction import _request

    source, corrected = tmp_path / "original.xlsx", tmp_path / "same table corrected.xlsx"
    for file, modulus in ((source, 12), (corrected, 14)):
        _workbook(file, [[0, 1, 0], [2, modulus, 1], [4, 3, 4], [6, 8, 5]])
    old_sha, new_sha = file_sha256(source), file_sha256(corrected)
    path = tmp_path / "exact observed offline.sciplot"
    made = project_file_create_xy(path, {**_request(tmp_path, source, "Measured"), "storage": "project_store_v2"},
                                  capabilities=COMPATIBILITY_CAPABILITIES)
    plot_id = made["plot_id"]
    layer = "layer:modulus"
    read_env = {**os.environ, "SCIPLOT_PYTHON": sys.executable}
    without_renderer = {**read_env, "SCIPLOT_VEUSZ_ROOT": str(tmp_path / "no-renderer")}

    def cli(*args, code=0, env=read_env):
        result = subprocess.run([str(REPO_ROOT / "skill/scripts/sciplot"), "plot", *map(str, args), "--direct", "--json"],
                                cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60, check=False)
        assert result.returncode == code, result.stdout + result.stderr
        return json.loads(result.stdout)

    args = ("open", path, "--figure", plot_id)
    old = cli(*args)
    replacement = ("replace-series-source", path, corrected, "--plot-id", plot_id, "--revision", 0,
                   "--expected-generation", old["generation"], "--sheet", "Runs", "--x-column", 0,
                   "--y-column", 1, "--layer-id", layer)
    plan = cli(*replacement)
    ticket = plan["apply_request"]
    saved = cli(*replacement, "--apply", "--plan-id", ticket["plan_id"], "--source-sha256", ticket["source_sha256"])
    assert saved["revision"] == 1
    source.unlink()
    corrected.unlink()
    before = file_sha256(path)
    current = cli(*args, env=without_renderer)
    window = {"min": 0, "max": 6, "unit": "Hz"}
    selection = {"scope": "observed_peaks", "target": layer, "window": window, "polarity": "maximum",
                 "expected_project_id": old["project_id"], "expected_revision": old["revision_token"]}
    flags = ("--scope", "observed_peaks", "--target-id", layer, "--peak-min", 0, "--peak-max", 6,
             "--peak-unit", "Hz", "--polarity", "maximum")
    token = tmp_path / "saved revision.json"
    token.write_text(json.dumps(old["revision_token"]))
    pin_args = ("--project-id", old["project_id"], "--revision-token", token)
    historical = cli(*args, *flags, *pin_args, env=without_renderer)
    previous, = historical["candidates"]
    assert historical["revision_token"] == old["revision_token"]
    assert historical["current_revision"] == current["revision_token"]
    assert [(r["original"]["y"]["row_index"], r["mapped"]["y"]) for r in previous["neighbors"]] == [(2, 1), (3, 12), (4, 3)]
    assert historical["coordinates"]["y"]["original"]["sha256"] == old_sha
    assert historical["coordinates"]["y"]["original"]["table_selection"]["sheet"] == "Runs"
    missing_pin = cli(*args, *flags, code=1, env=without_renderer)
    assert missing_pin["reason_code"] == "invalid_rpc_params"

    with socket_directory(prefix="sp-peaks-", dir="/tmp") as directory:
        socket = Path(directory) / "engine.sock"
        server = _parameters(cli=True, profile="daily")
        server.env = {**(server.env or {}), **without_renderer, "SCIPLOT_ENGINE_SOCKET": str(socket)}

        async def exercise():
            async with Client(server, read_timeout_seconds=60) as client:
                call = {"target": str(path), "figure_id": plot_id}
                exact = await _call(client, "sciplot_project_open", {**call, "description": selection})
                assert exact == historical
                latest = await _call(client, "sciplot_project_open", {**call, "description": {
                    **selection, "expected_revision": current["revision_token"]}})
                next_peak, = latest["candidates"]
                assert next_peak["y"] == 14 and next_peak["candidate_id"] != previous["candidate_id"]
                assert latest["coordinates"]["y"]["original"]["sha256"] == new_sha
                for change in ({"expected_project_id": "different"}, {"expected_revision": {
                        **old["revision_token"], "presentation_hash": "a" * 64}}):
                    result = await client.call_tool("sciplot_project_open", {**call, "description": {**selection, **change}})
                    assert result.is_error and "candidates" not in result.structured_content

        try:
            anyio.run(exercise)
        finally:
            if socket.exists():
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)
    assert file_sha256(path) == before


@pytest.mark.comprehensive
def test_ordinary_original_null_and_duplicate_do_not_invent_peak(tmp_path):
    from test_project_file_source_correction import _request

    cases = (("gap", [[0, 0], [2, 13], [4, None], [6, 1]]),
             ("duplicate", [[0, 0], [2, 5], [2, 13], [6, 1]]))
    with closing(PlotService()) as service:
        for name, rows in cases:
            folder = tmp_path / name
            folder.mkdir()
            source = folder / "original.xlsx"
            _workbook(source, rows)
            path = folder / "ordinary.sciplot"
            made = project_file_create_xy(path, {**_request(folder, source, "Measured"), "storage": "project_store_v2"},
                                          capabilities=COMPATIBILITY_CAPABILITIES)
            source.unlink()
            before = file_sha256(path)
            summary = service.open(path, made["plot_id"])
            if name == "gap":
                assert _observe(service, path, summary)["candidates"] == []
            else:
                with pytest.raises(EngineError, match="Duplicate") as exc:
                    _observe(service, path, summary)
                assert exc.value.reason_code == "ambiguous_anchor"
            assert file_sha256(path) == before
