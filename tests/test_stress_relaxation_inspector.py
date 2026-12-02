"""Real native figure → one curve's archived science → independent CLI and Daily MCP."""

import csv
from hashlib import sha256
import json
from math import e
from pathlib import Path
import subprocess

import pytest


@pytest.mark.comprehensive
def test_native_relaxation_inspector_and_offline_peers_read_the_same_sealed_curve(tmp_path, monkeypatch):
    import anyio
    from mcp import Client
    from PIL import Image
    import pymupdf
    from PyQt6 import QtCore, QtWidgets
    from test_mcp_stdio import _call, _parameters

    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_editor import PlotEditor
    from sciplot_core.plot_editor_relaxation import RelaxationReport

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / "cache"))
    clock = tmp_path / "Paired observation.csv"
    clock.write_text("Alpha|t_s,Alpha|sigma_over_sigma0,Beta|t_s,Beta|sigma_over_sigma0,Slow|t_s,Slow|sigma_over_sigma0\n"
                     "0,1,0,1,0,1\n1,0.51,1,0.31,1,0.94\n"
                     "2,0.40,2,0.20,2,0.88\n3,0.30,3,0.15,3,0.82\n4,0.20,4,0.11,4,0.71\n5,0.1,5,0.06,5,0.67\n")
    clock_bytes = clock.read_bytes()
    clock_sha = sha256(clock_bytes).hexdigest()
    raw = tmp_path / "Measured control.csv"
    raw.write_text("Project:,Synthetic measurement\nTest:,Measured control\nResult:,Stress relaxation\n"
                   "Interval and data points:,1,9\nInterval data:,Point No.,Time,Shear Strain,Shear Stress\n"
                   ",,,,\n,,[s],[%],[Pa]\n" +
                   "".join(f",{index},{index},{strain},{stress}\n" for index, (strain, stress) in enumerate(
                   [(0, 1000), (.25, 800), (.6, 600), (.9, 400), (1, 100), (1, 80), (1, 60), (1, 40), (1, 25)], 1)))
    raw_bytes = raw.read_bytes()
    raw_sha = sha256(raw_bytes).hexdigest()
    initial = tmp_path / "Carried relaxation.sciplot"
    root = Path(__file__).resolve().parents[1]

    def cli(*args, success=True):
        call = subprocess.run([str(root / "skill/scripts/sciplot"), *map(str, args), "--json"],
                              text=True, capture_output=True, timeout=85)
        assert (call.returncode == 0) is success, (call.stdout, call.stderr)
        return json.loads(call.stdout or call.stderr)

    def save(source, names, destination, key, **fields):
        request = tmp_path / (key + ".json")
        request.write_text(json.dumps({"version": 1, "action": "create", "source": str(source), **destination,
            "relaxation": {"expected_source_sha256": sha256(source.read_bytes()).hexdigest(), "include_original": True,
                           "xscale": "log", "series": [{"index": index, "sample": name} for index, name in enumerate(names)],
                           **fields}}))
        return cli("task", "start", "--request", request, "--task-dir", tmp_path / (key + "-task"), "--full")["result"]

    paired = save(clock, ("Alpha", "Beta", "Slow"), {"project_file": str(initial)}, "paired")
    measured = save(raw, ("Measured control",), {"append_to": str(initial), "expected_project_id": paired["project_id"],
                                                "expected_generation": paired["generation"]}, "measured",
                    normalization={"mode": "first_reaches_strain", "target": 1, "unit": "%", "interval": 1})
    assert clock.read_bytes() == clock_bytes and raw.read_bytes() == raw_bytes
    for original in (clock, raw):
        original.unlink()
    archive = initial.rename(tmp_path / "Offline relaxation.sciplot")
    frozen = archive.read_bytes()

    def plot_summary(figure):
        return cli("plot", "open", archive, "--figure", figure, "--scope", "summary", "--direct")

    paired_summary = plot_summary(paired["plot_id"])
    measured_summary = plot_summary(measured["plot_id"])
    assert paired_summary["generation"] == measured_summary["generation"]
    expected_project = measured_summary["project_id"]
    expected_generation = measured_summary["generation"]
    discovery = paired_summary["stress_relaxation_report"]
    by_sample = {row["sample"]: key for key, row in discovery["targets"].items()}
    assert set(by_sample) == {"Alpha", "Beta", "Slow"}
    [(control_id, _)] = measured_summary["stress_relaxation_report"]["targets"].items()

    def open_report(figure, target, project=expected_project, generation=expected_generation, success=True):
        return cli("plot", "open", archive, "--direct", "--figure", figure, "--scope", "stress_relaxation",
                   "--target-id", target, "--project-id", project, "--expected-generation", generation, success=success)

    beta, slow = (open_report(paired["plot_id"], by_sample[name]) for name in ("Beta", "Slow"))
    control = open_report(measured["plot_id"], control_id)
    [sample_beta], [sample_slow], [sample_control] = beta["series"], slow["series"], control["series"]
    [beta_data], [control_data] = beta["curves"], control["curves"]
    assert beta_data["source"]["sha256"] == sample_beta["source_sha256"] == clock_sha
    assert control_data["source"]["sha256"] == sample_control["source_sha256"] == raw_sha
    assert beta_data["observation_count"] == 6 and beta_data["display_count"] == 5
    assert "observations" not in beta_data and "observations" not in control_data
    tau_beta, tau_slow, tau_control = [sample["tau_1e"] for sample in (sample_beta, sample_slow, sample_control)]
    assert tau_beta["status"] == "interpolated" and tau_beta["elapsed_s"] == pytest.approx((1 - 1/e) / .69)
    assert tau_beta["observations"][0]["source_time_s"] == 0  # Scientific support was not in the log display.
    assert tau_slow["status"] == "right_censored" and tau_slow["lower_bound_s"] == 5 and tau_slow["elapsed_s"] is None
    assert tau_control["elapsed_s"] == pytest.approx(3 + (.4 - 1/e) / (.4 - .25))
    assert sample_control["origin"]["source_time_s"] == 5 and sample_control["origin"]["source_stress"] == 100
    assert [point["source_stress"] for point in tau_control["observations"]] == [40, 25]
    assert len(json.dumps(beta)) < 12_000 and "Alpha" not in json.dumps(beta) and "Slow" not in json.dumps(beta)
    assert archive.read_bytes() == frozen

    stale = open_report(paired["plot_id"], by_sample["Beta"], generation="a" * 64, success=False)
    assert stale["reason_code"] == "project_file_relaxation_report_stale"
    wrong = open_report(paired["plot_id"], by_sample["Beta"], project="sentinel", success=False)
    assert wrong["reason_code"] == "project_file_identity_conflict"

    async def peer():
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=60) as client:
            listing = await client.list_tools()
            assert not any("relaxation" in entry.name for entry in listing.tools)
            common = {"target": str(archive), "figure_id": measured["plot_id"]}
            seen = await _call(client, "sciplot_project_open", {**common, "description": {"scope": "summary"}})
            assert seen["stress_relaxation_report"] == measured_summary["stress_relaxation_report"]
            description = {**seen["stress_relaxation_report"]["selector"], "target": control_id}
            actual = await _call(client, "sciplot_project_open", {**common, "description": description})
            trace = await _call(client, "sciplot_project_open", {**common, "description": {
                "scope": "curve_trace", "target": control_id, "point_start": 0, "point_end": 2}})
            first, last = [point["physical_row"] for point in tau_control["observations"]]
            source = actual["curves"][0]["source"]
            raw_window = await _call(client, "sciplot_project_file_sources", {"target": str(archive), "query": {
                **{key: source[key] for key in ("source_id", "sha256")}, "sheet": None,
                "expected_project_id": expected_project, "expected_generation": expected_generation,
                "windows": [{"row_start": first, "row_end": last + 1, "column_start": 3, "column_end": 5}]}})
            wrong_figure = await client.call_tool("sciplot_project_open",
                {**common, "description": {**description, "unexpected": True}})
            assert wrong_figure.is_error
            return actual, trace, raw_window["windows"][0]["rows"]

    actual, trace, raw_window = anyio.run(peer)
    assert actual == control and trace["points"]
    assert [row["row_index"] for row in raw_window] == [point["physical_row"] for point in tau_control["observations"]]
    assert [[float(v) for v in row["cells"]] for row in raw_window] == [[1, 40], [1, 25]]
    assert archive.read_bytes() == frozen

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window = PlotEditor(archive, socket_path=None, timeout=75, figure_id=paired["plot_id"])
    control_window = PlotEditor(archive, socket_path=None, timeout=75, figure_id=measured["plot_id"])
    for native in (window, control_window):
        native.show()
        assert native.viewer is not None

    def analysis_action(native):
        [menu] = [action for action in native.menuBar().actions() if action.text() == "分析"]
        assert menu.isVisible()
        [action] = menu.menu().actions()
        return action
    orig_render, native_calls = ManagedVeuszCompiler._run, []

    def observe_render(compiler, args):
        native_calls.append(args[0])
        return orig_render(compiler, args)

    monkeypatch.setattr(ManagedVeuszCompiler, "_run", observe_render)
    failures = []

    def inspect():
        modal = app.activeModalWidget()
        try:
            assert isinstance(modal, RelaxationReport)
            assert modal.curves.currentIndex() == -1 and modal.report is None
            modal.curves.setCurrentIndex(modal.curves.findData(by_sample["Beta"]))
            assert modal.report == beta
            detail = modal.details.toPlainText()
            assert clock_sha in detail and str(tau_beta["elapsed_s"]) in detail and "相邻实测点插值" in detail
            assert "保留观测：6 个；参与图形显示：5 个" in detail
            modal.curves.setCurrentIndex(modal.curves.findData(by_sample["Slow"]))
            assert modal.report == slow and "仅有下界" in modal.details.toPlainText()
            assert "相对基准时间下界：5" in modal.details.toPlainText()
        except Exception as exc:
            failures.append(exc)
        finally:
            modal.reject()

    def inspect_control():
        modal = app.activeModalWidget()
        try:
            assert isinstance(modal, RelaxationReport) and modal.report == control
            detail = modal.details.toPlainText()
            assert raw_sha in detail and "首次实测达到指定应变" in detail and "原时间 5.0 s" in detail
            assert str(tau_control["elapsed_s"]) in detail and "原应力 100.0" in detail
        except Exception as exc:
            failures.append(exc)
        finally:
            modal.reject()

    try:
        QtCore.QTimer.singleShot(0, inspect)
        analysis_action(window).trigger()
        if failures:
            raise failures[0]
        QtCore.QTimer.singleShot(0, inspect_control)
        analysis_action(control_window).trigger()
        if failures:
            raise failures[0]
    finally:
        window.close()
        control_window.close()
        app.processEvents()
    assert not native_calls and archive.read_bytes() == frozen

    output = tmp_path / "Measured delivery"
    token = tmp_path / "selected revision.json"
    token.write_text(json.dumps(measured_summary["revision_token"]))
    cli("plot", "export", archive, "--direct", "--output-dir", output, "--plot-id", measured["plot_id"],
        "--revision", measured_summary["revision"], "--project-id", expected_project, "--revision-token", token,
        "--source-data", "--tiff")
    [pdf], [tiff], [csv_path] = list(output.glob("*.pdf")), list(output.glob("*.tiff")), list(output.glob("*.csv"))
    with pymupdf.open(pdf) as document:
        page = document[0]
        assert page.get_text().strip() and len(page.get_drawings()) > 5 and not page.get_images()
    with Image.open(tiff) as rendered:
        assert rendered.info["dpi"] == (300, 300)
    with csv_path.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 16 and {row["pdf_sha256"] for row in rows} == {sha256(pdf.read_bytes()).hexdigest()}
    assert {row["source_sha256"] for row in rows} == {raw_sha}
    [estimate] = [row for row in rows if row["record"] == "relaxation_1e"]
    assert float(estimate["statistic_value"]) == tau_control["elapsed_s"]
    assert json.loads(estimate["operation"])["observations"] == tau_control["observations"]
    assert archive.read_bytes() == frozen
