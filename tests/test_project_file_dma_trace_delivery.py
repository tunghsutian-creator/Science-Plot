"""Measured DMA is read and published from a moved archive, not from a host table."""
from contextlib import closing
import csv
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image
import pymupdf
import pytest

from sciplot_core.cli import main
from sciplot_core.dma_temperature_contract import DMA_TEMPERATURE_RULE_ID
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process import PersistentWorker
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle import project_file_curve_trace
from sciplot_core.veusz_worker.document_edit import loaded_native_document


def _write_original(path, samples, points):
    labels = ["00", "0", *(f"{i:02d}" for i in range(2, samples))]
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([header for i, sample in enumerate(labels) for header in (
            f"Temperature ({'K' if i % 2 == 0 else '°C'})",
            f"DMA {sample} Storage Modulus ({'kPa' if i % 2 == 0 else 'GPa'})")] + ["Inactive actuator (N)"])
        rows = {}
        for index in range(points):
            elapsed = (index - (index == points // 3 + 1)) * 60 / (points - 1)
            measured = [((273.15 + elapsed if i % 2 == 0 else elapsed),
                         (None if i == 0 and index == points // 3 else
                          (0. if index == 0 else -3.611 if index == points - 2 else
                           1000. * math.exp(-elapsed / 12.) * (1 + i * .02)) * (1 if i % 2 == 0 else 1e-6)))
                        for i in range(samples)]
            rows[index + 1] = measured
            writer.writerow([value for pair in measured for value in pair] + [100001])
    return rows


def _rows(path):
    with Path(path).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples, points", [(2, 13), (10, 501)])
def test_moved_dma_trace_paper_source_and_independent_native_share_bound_coordinates(tmp_path, capfd, monkeypatch, samples, points):
    def run(*args, code=0):
        status = main([*map(str, args), "--json"])
        result = json.loads(capfd.readouterr().out)
        assert status == code, result
        return result

    def wire(name, payload):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    raw, start = tmp_path / "Instrument original.csv", tmp_path / "Before.sciplot"
    original = _write_original(raw, samples, points)
    input_hash = file_sha256(raw)
    task = tmp_path / "Reviewed task"
    review = run("task", "create", raw, "--rule", DMA_TEMPERATURE_RULE_ID, "--x", "temperature", "--x-unit", "°C",
                 "--y", "storage_modulus", "--y-unit", "MPa", "--project-file", start, "--task-dir", task, "--full")
    assert review["status"] == "needs_input" and not start.exists()
    assert review["question"]["field"] == "semantic_plan"
    saved = run("task", "resume", task, "--response", wire("approval", {
        "expected_question_id": review["question"]["question_id"], "confirm_plan": True}), "--full")["result"]
    archive = start.rename(tmp_path / "Moved DMA.sciplot")
    raw.unlink()
    before = (archive.stat().st_ino, file_sha256(archive))
    summary = run("plot", "open", archive, "--figure", saved["plot_id"], "--direct")
    assert summary["revision_token"] == saved["revision_token"]
    targets = summary["curve_trace_targets"]
    assert len(targets) == samples and len({item["sample"] for item in targets.values()}) == samples
    token = wire("exact", summary["revision_token"])
    pinned = ["--project-id", summary["project_id"], "--revision-token", token]
    plot = summary["plot_id"]

    events = []
    old_run = PersistentWorker.run

    def observe(worker, command, **kwargs):
        events.append(command[3])
        return old_run(worker, command, **kwargs)

    monkeypatch.setattr(PersistentWorker, "run", observe)

    def trace(layer, *pin, code=0):
        around = points // 3
        return run("plot", "open", archive, "--figure", plot, "--scope", "curve_trace", "--target-id", layer,
                   "--point-start", around - 1, "--point-end", around + 2, *pin, "--direct", code=code)

    traces = {layer: trace(layer, *pinned) for layer in targets}
    by_x_column = {report["coordinates"]["x"]["original"]["column_index"]: report for report in traces.values()}
    assert set(by_x_column) == set(range(0, 2 * samples, 2)) and not events
    for index in range(samples):
        observed = by_x_column[2 * index]
        coord = observed["coordinates"]
        assert observed["point_count"] == points
        assert coord["x"]["original"]["column_index"] == 2 * index and coord["y"]["original"]["column_index"] == 2 * index + 1
        assert {coord[axis]["original"]["sha256"] for axis in ("x", "y")} == {input_hash}
        assert coord["x"]["original"]["source_id"] == coord["y"]["original"]["source_id"]
        assert [coord[axis]["original"]["unit"] for axis in ("x", "y")] == (
            ["K", "kPa"] if index % 2 == 0 else ["°C", "GPa"])
        assert [coord[axis]["mapped"]["unit"] for axis in ("x", "y")] == ["°C", "MPa"]
        assert observed["first"]["mapped"] == {"x": pytest.approx(0.), "y": pytest.approx(0.)}
        assert observed["points"][1]["mapped"]["x"] == observed["points"][2]["mapped"]["x"]
        for point in observed["points"]:
            row = point["point_index"] + 1
            raw_x, raw_y = original[row][index]
            assert point["original"]["x"] == {"row_index": row, "value": pytest.approx(raw_x)}
            assert point["original"]["y"] == {"row_index": row, "value": None if raw_y is None else pytest.approx(raw_y)}
            if raw_y is None:
                assert point["mapped"]["y"] is None and point["missing_coordinates"] == ["y"]
            else:
                assert "missing_coordinates" not in point
                assert point["mapped"]["y"] == pytest.approx(raw_y * (.001 if index % 2 == 0 else 1000))
    layer = by_x_column[0]["layer_id"]
    assert trace(layer, "--project-id", summary["project_id"], "--revision-token", wire("forged", {
        **summary["revision_token"], "scientific_hash": "0" * 64}), code=1)["reason_code"] == "project_file_revision_conflict"
    assert not events

    no_artifact = ["plot", "export", archive, "--plot-id", plot, "--revision", 0, "--direct", *pinned]
    plotted = run(*no_artifact, "--plotted-csv", "--output-dir", tmp_path / "Plotted only")
    assert plotted["data_authority"] == "sealed_plot_ir" and len(plotted["exports"]) == samples and not events

    captured = []
    resolve = project_file_curve_trace.resolve_provenance_value

    def observe_read(root, document, key):
        captured.append(key)
        return resolve(root, document, key)

    monkeypatch.setattr(project_file_curve_trace, "resolve_provenance_value", observe_read)
    out = tmp_path / "Ordered paper"
    formats = ["pdf", "tiff_300", "plotted_csv", "source_data", "editable_vsz"]
    order = {"version": 1, "title": "Exact observed DMA", "out": str(out), "project_file": str(archive),
             "expected_project_id": summary["project_id"], "items": [{
                 "plot_id": plot, "label": "DMA", "expected_revision": summary["revision_token"], "formats": formats}]}
    delivery = run("task", "paper", "start", "--request", wire("order", order), "--paper-dir", tmp_path / "Checkpoint")
    assert delivery["status"] == "complete" and delivery["ready_to_use"], delivery
    assert [item for item in events if item in {"compile-plot-ir", "inspect-plot-ir", "export-document"}] == [
        "compile-plot-ir", "export-document"]
    assert captured == ["datasets", "binding"], "one selected retained table resolution, not one per plotted series"
    item, = delivery["result"]["items"]
    files = {file["format"]: Path(file["path"]) for file in item["exports"]}
    assert set(files) == set(formats) and item["managed_project_included"] is False
    assert len(list(out.iterdir())) == samples + 4
    assert all(file_sha256(Path(file["path"])) == file["sha256"] for file in item["exports"])
    for direct, ordered in zip(plotted["exports"], (f for f in item["exports"] if f["format"] == "plotted_csv"), strict=True):
        assert direct["sha256"] == ordered["sha256"]
    rows = _rows(files["source_data"])
    assert item["pdf_sha256"] == file_sha256(files["pdf"])
    assert {row["pdf_sha256"] for row in rows} == {item["pdf_sha256"]}
    assert len(rows) == item["data_rows"] == 2 * samples * points
    assert {row["source_sha256"] for row in rows} == {input_hash}
    assert {row["presentation_hash"] for row in rows} == {summary["presentation_hash"]}
    assert {row["layer_id"] for row in rows} == set(targets)
    assert all(row["source_id"] and row["source_label"] != "Inactive actuator (N)" and row["raw_value"] != "100001" for row in rows)
    assert str(raw) not in files["source_data"].read_text()
    missing, = (row for row in rows if not row["raw_value"])
    assert (missing["row_0"], missing["column_0"], missing["raw_unit"], missing["mapped_value"]) == (
        str(points // 3 + 1), "1", "kPa", "")
    assert "Missing source value" in missing["notes"]
    same_gap, = (row for row in rows if row["row_0"] == missing["row_0"] and row["column_0"] == "0")
    assert same_gap["raw_value"] and same_gap["mapped_value"] and same_gap["plotted_value"] == ""
    assert "observed gap" in same_gap["notes"]
    with pymupdf.open(files["pdf"]) as document, Image.open(files["tiff_300"]) as tiff:
        page, = document
        assert page.get_drawings() and not page.get_images()
        assert "temperature (°c)" in page.get_text().casefold() and "storage modulus (mpa)" in page.get_text().casefold()
        assert tiff.info["dpi"] == (300., 300.)
        assert [pixel * 72 / 300 for pixel in tiff.size] == pytest.approx((page.rect.width, page.rect.height), abs=1)
        if samples == 2:
            # The first house-style curve paints two disjoint native vector
            # areas, not one polygon joining across the missing E′ value.
            intervals = sorted((path["rect"].x0, path["rect"].x1) for path in page.get_drawings()
                               if path["fill"] == pytest.approx((34 / 255,) * 3)
                               and len(path["items"]) > 10 and path["rect"].width > 20)
            assert len(intervals) == 2 and intervals[0][1] < intervals[1][0]
    exported = out.rename(tmp_path / "Sent")
    with loaded_native_document(exported / files["editable_vsz"].name) as native:
        assert all(dataset.linked is None for dataset in native.data.values())
        def walk(widget):
            yield widget
            for child in widget.children:
                yield from walk(child)

        widgets = list(walk(native.basewidget))
        response_data = {widget.settings.yData for widget in widgets if widget.typename == "xy"
                         and isinstance(widget.settings.yData, str) and not widget.settings.PlotLine.hide}
        assert len(response_data) == samples
        gapped, = [native.data[name].data for name in response_data if np.isnan(native.data[name].data).any()]
        assert gapped.shape == (points,) and np.flatnonzero(np.isnan(gapped)).tolist() == [points // 3]
        assert gapped[0] == 0 and gapped[-2] == pytest.approx(-.003611)
        y_axis, = [widget for widget in widgets if widget.typename == "axis"
                   and "storage modulus" in widget.settings.label.casefold()]
        assert y_axis.settings.min < gapped[-2] < 0
    assert (archive.stat().st_ino, file_sha256(archive)) == before

    if samples == 2:
        with closing(PlotService()) as service:
            changed = service.intent(archive, {"mode": "apply", "plot_id": plot, "base_revision": 0, "property": "axis.label",
                "expected_project_id": summary["project_id"], "expected_revision": summary["revision_token"],
                "target_id": "axis:x", "value": "Measured temperature (°C)", "idempotency_key": "dma-later-presentation"})
        assert changed["saved"] and changed["revision"] == 1
        edited_fence = archive.stat().st_ino, file_sha256(archive)
        historical = trace(layer, *pinned)
        assert historical["revision"] == 0 and historical["current_revision"]["revision"] == 1
        assert historical["points"] == traces[layer]["points"]
        attempt = tmp_path / "Stale should not publish"
        assert run(*no_artifact, "--source-data", "--tiff", "--output-dir", attempt, code=1)[
            "reason_code"] == "figure_handoff_revision_conflict"
        assert not attempt.exists()
        old = run(*no_artifact, "--saved-revision", "--source-data", "--tiff", "--output-dir", tmp_path / "Old exact evidence")
        hist = next(envelope for envelope in old["exports"] if envelope["format"] == "source_data")
        previous = _rows(hist["path"])
        assert [{**row, "pdf_sha256": ""} for row in previous] == [{**row, "pdf_sha256": ""} for row in rows]
        assert (archive.stat().st_ino, file_sha256(archive)) == edited_fence
