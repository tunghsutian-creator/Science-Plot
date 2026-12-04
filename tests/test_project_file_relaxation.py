"""Real single-file stress-relaxation creation, review and publication."""

import csv
from hashlib import sha256
import json
from math import exp

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.project_lifecycle import project_file_append
from sciplot_core.project_lifecycle.project_file_curve_trace import read_stress_relaxation_report
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.semantic_sources import stress_relaxation_sources


def _paired(path, *, count):
    names = ("Alpha", "Beta", "Exact", "Right-censored", "Delta", "Flex", "Unselected")
    samples = [[1, .51, .4, .3, .2], [1, .31, .2, .15, .1], [1, exp(-1), .3, .2, .17],
               [1, .93, .81, .71, .69], [1, .8, .55, .42, .37], [1, .82, .7, .6, .42], [1, .7, .6, .5, .4]]
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([f"{name}|{quantity}" for name in names for quantity in ("t_s", "sigma_over_sigma0")])
        for row in range(count):
            writer.writerow([value for sample in samples for value in (row, sample[min(row, 4)])])
    return names


def _instrument(path):
    sections = []
    for i in range(3):
        fraction = i == 1
        sections.extend([f"Test:,Measured-{i}", "Result:,Stress relaxation", "Interval and data points:,1,9",
            "Interval data:,Point No.,Time,Shear Strain,Shear Stress", ",,,,",
            ",,[s],[fraction],[Pa]" if fraction else ",,[s],[%],[Pa]"])
        for number, (raw_strain, stress) in enumerate(zip((0, .25, .60, .90, 1, 1, 1, 1, 1),
                (1000, 800, 600, 400, 100, 80, 60, 40, 25), strict=True), 1):
            strain = raw_strain * .01 if fraction else raw_strain
            if i == 2:
                strain *= .9
            sections.append(f",{number},{number},{strain},{stress * (i + 1)}")
    path.write_text("\n".join(["Project:,Synthesized validation", *sections]) + "\n")


def _selection(path, names, indices, *, scale="linear", normalization=None):
    return {"expected_source_sha256": file_sha256(path), "xscale": scale, "include_original": True,
            "series": [{"index": index, "sample": names[index]} for index in indices],
            **({"normalization": normalization} if normalization is not None else {})}


@pytest.fixture
def run(tmp_path, capsys):
    def cli(*args, ok=True):
        assert main([str(arg) for arg in (*args, "--json")]) == (0 if ok else 1)
        return json.loads(capsys.readouterr().out)

    def wire(name, value):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(value))
        return path

    def task(source, config, archive, key, *, append=None, ok=True):
        target = (("--project-file", archive) if append is None else
                  ("--append-to", archive, "--expected-project-id", append["project_id"],
                   "--expected-generation", append["generation"]))
        result = cli("task", "create", source, "--relaxation", wire(key, config), *target,
                     "--task-dir", tmp_path / (key + "-task"), "--full", ok=ok)
        if ok:
            assert result["status"] == "complete"
            return result["result"]
        assert result["status"] == "blocked"
        return result["blocker"]

    return cli, wire, task


@pytest.mark.comprehensive
def test_portable_relaxation_offline_native_and_selected_workbench(tmp_path, monkeypatch, run):
    from PIL import Image
    import pymupdf

    cli, wire, task = run
    source, archive = tmp_path / "Paired original.csv", tmp_path / "Review.sciplot"
    names = _paired(source, count=4097)
    ordered = (3, 2, 1, 0, 4, 5)
    host_reads, parses = [], []
    capture, read = project_file_append.capture_source, stress_relaxation_sources._read_raw_table_normalized

    def observed_capture(path):
        host_reads.append(path)
        return capture(path)

    def observed_read(path):
        parses.append(path)
        return read(path)

    monkeypatch.setattr(project_file_append, "capture_source", observed_capture)
    monkeypatch.setattr(stress_relaxation_sources, "_read_raw_table_normalized", observed_read)
    linear = task(source, _selection(source, names, ordered), archive, "linear")
    selected = (2, 1, 0)
    log = task(source, _selection(source, names, selected, scale="log"), archive, "log", append=linear)
    assert host_reads == [source.resolve(), source.resolve()]
    assert len(parses) == 2 and all(path != source.resolve() for path in parses)
    assert [(entry["sample"], entry["tau_1e"]["status"]) for entry in linear["stress_relaxation"]["series"]] == [
        ("Right-censored", "right_censored"), ("Exact", "exact"), ("Beta", "interpolated"),
        ("Alpha", "interpolated"), ("Delta", "right_censored"), ("Flex", "right_censored")]
    assert linear["stress_relaxation"]["series"][1:4] == log["stress_relaxation"]["series"]
    assert log["stress_relaxation"]["series"][1]["legacy_metrics"][1]["value"] == pytest.approx(.5 / .69)
    original = file_sha256(source)
    source.unlink()
    relocated = archive.rename(tmp_path / "Moved.sciplot")
    archive_bytes = file_sha256(relocated)
    with project_file_figure(relocated, log["plot_id"]) as (session, owner, document):
        report = read_stress_relaxation_report(session, owner, document, layers=["layer:relaxation:1"])
        curve, = report["curves"]
        assert curve["observation_count"] == 4097 and curve["display_count"] == 4096
        assert "observations" not in curve
        workbench = curve["source"]
    sources = cli("project", "sources", relocated)
    assert sources["sources"] == [{"source_id": workbench["source_id"], "sha256": original, "file_name": source.name}]
    selector = wire("workbench", {"source_id": workbench["source_id"], "sha256": original, "sheet": None,
                                "row_start": 1, "row_end": 2})
    raw = cli("project", "sources", relocated, "--query", selector)
    assert raw["table"]["rows"][0] == {"row_index": 1, "cells": ["0", "1"] * len(names)}
    trace = cli("plot", "open", relocated, "--figure", log["plot_id"], "--scope", "curve_trace", "--target-id",
                "layer:relaxation:1", "--point-start", 0, "--point-end", 2, "--direct")
    assert [item["displayed"] for item in trace["points"]] == [False, True]
    assert trace["points"][0]["original"]["x"] == {"row_index": 1, "value": 0.}
    out = tmp_path / "Paper"
    delivery = cli("plot", "export", relocated, "--plot-id", log["plot_id"], "--revision", 0, "--project-id",
                   log["project_id"], "--revision-token", wire("token", log["revision_token"]),
                   "--output-dir", out, "--tiff", "--source-data", "--direct")
    with pymupdf.open(next(out.glob("*.pdf"))) as pdf:
        text = pdf[0].get_text()
        assert "Time" in text and "Beta" in text and "Unselected" not in text and pdf[0].get_drawings()
    with Image.open(next(out.glob("*.tiff"))) as tiff:
        assert tiff.info["dpi"] == (300., 300.)
    with (out / "Source Data.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert {row["sample"] for row in rows} == {names[i] for i in selected}
    assert {row["pdf_sha256"] for row in rows} == {delivery["pdf_sha256"]}
    assert {row["source_sha256"] for row in rows} == {original}
    zero = next(row for row in rows if row["sample"] == "Beta" and row["quantity"] == "x" and row["raw_value"] == "0.0")
    assert not zero["plotted_value"] and "not rendered" in zero["notes"]
    assert len([row for row in rows if row["record"] == "relaxation_1e"]) == 3
    assert file_sha256(relocated) == archive_bytes and not source.exists()


@pytest.mark.comprehensive
def test_measured_relaxation_append_exact_identity_protocol_and_source(tmp_path, run):
    _, _, task = run
    source, archive = tmp_path / "Measured.csv", tmp_path / "Study.sciplot"
    _instrument(source)
    names = ["Measured-" + str(i) for i in range(3)]
    protocol = {"mode": "first_reaches_strain", "target": 1, "unit": "%", "interval": 1}
    original = _selection(source, names, (1, 0), normalization=protocol)
    first = task(source, original, archive, "original")
    one, two = first["stress_relaxation"]["series"]
    for actual, stress, strain in ((one, 200., .01), (two, 100., 1.)):
        assert actual["origin"]["source_time_s"] == 5 and actual["origin"]["source_stress"] == stress
        assert actual["tau_1e"]["elapsed_s"] == pytest.approx(3.2141370588570513)
        assert actual["tau_1e"]["source_time_s"] == pytest.approx(8.214137058857052)
        assert [point["source_stress"] for point in actual["tau_1e"]["observations"]] == [.4 * stress, .25 * stress]
        assert {point["source_strain"] for point in actual["tau_1e"]["observations"]} == {strain}
    archive_bytes = sha256(archive.read_bytes()).hexdigest()
    assert task(source, original, archive, "wrong-id", append={**first, "project_id": "other"}, ok=False)["reason_code"] == (
        "project_file_identity_conflict")
    assert task(source, original, archive, "wrong-generation", append={**first, "generation": "older"}, ok=False)["reason_code"] == (
        "project_file_generation_conflict")
    assert task(source, _selection(source, names, (2,), normalization=protocol), archive, "no-anchor", append=first, ok=False)
    wrong = {**original, "series": [{"index": 1, "sample": names[0]}]}
    assert task(source, wrong, archive, "wrong-sample", append=first, ok=False)["reason_code"] == (
        "stress_relaxation_selection_changed")
    source.write_bytes(source.read_bytes() + b"\n")
    assert task(source, original, archive, "wrong-source", append=first, ok=False)["reason_code"] == (
        "stress_relaxation_original_changed")
    assert file_sha256(archive) == archive_bytes
