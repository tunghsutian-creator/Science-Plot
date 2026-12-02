"""One source-time measurement produces trustworthy 1/e evidence and legacy metrics."""

import csv
from dataclasses import replace
from hashlib import sha256
from math import exp

import pytest

from sciplot_core.materials_rules.mechanical_metrics import stress_relaxation_analysis
from sciplot_core.semantic_sources.models import (
    CurveSeriesPayload, StressRelaxationMeasurement, StressRelaxationObservation,
)

ONE_OVER_E = exp(-1.0)


def _series(points, *, origin=0., anchor=None, first_row=8, gaps=(), column=2, protocol=None, displayed=None):
    observed = tuple(StressRelaxationObservation(
        row_index=first_row + index, time_s=x, normalized_stress=y,
        source_stress=y * 100 if protocol else None, source_strain=1. if protocol else None,
        adjacent_to_previous=index > 0 and index not in gaps,
    ) for index, (x, y) in enumerate(points))
    display = tuple(range(len(points))) if displayed is None else displayed
    metadata = {"source_x_column_index": column, "source_y_column_index": column + 1,
                **({"normalization_protocol": protocol, "baseline_response_unit": "Pa", "control_signal_unit": "%"}
                   if protocol is not None else {})}
    return CurveSeriesPayload(sample="Alpha", x_label="Time", x_unit="s", y_label="Normalized stress", y_unit="sigma/sigma0",
        points=tuple(points[i] for i in display), diagnostics=metadata,
        relaxation_measurement=StressRelaxationMeasurement(
            points=observed, origin_s=origin, time_reference="first_reaches_strain" if protocol else "supplied_clock_zero",
            display_indices=display, anchor_index=anchor,
        ))


def test_measured_start_reports_first_1e_by_linear_physical_time_and_exact_rows():
    protocol = {"mode": "first_reaches_strain", "target": 1.0, "unit": "%", "interval": 1}
    source = _series([(3., 9.), (5., 1.), (6., .8), (7., .6), (8., .4), (9., .25)],
                     origin=5., anchor=1, first_row=34, protocol=protocol)
    report = stress_relaxation_analysis([source], source_sha256="a" * 64)
    [record] = report["series"]
    assert report["kind"] == "sciplot_stress_relaxation_analysis"
    assert record["source_sha256"] == "a" * 64 and record["display_clock"] == "source_time_s"
    assert record["normalization"] == {**protocol, "source_stress_unit": "Pa", "source_strain_unit": "%"}
    assert record["origin"] == {"physical_row": 35, "source_time_s": 5., "source_stress": 100.,
                                "time_reference": "first_reaches_strain"}
    threshold = record["tau_1e"]
    assert threshold["status"] == "interpolated" and threshold["threshold"] == ONE_OVER_E
    assert threshold["elapsed_s"] == pytest.approx(3.214137058856884)
    assert threshold["source_time_s"] == pytest.approx(8.214137058856884)
    assert threshold["recross_count"] == 0 and threshold["unit"] == "s"
    assert threshold["observations"] == [
        {"physical_row": 38, "source_time_s": 8., "normalized_value": .4, "source_stress": 40., "source_strain": 1.},
        {"physical_row": 39, "source_time_s": 9., "normalized_value": .25, "source_stress": 25., "source_strain": 1.},
    ]
    assert [(row["metric"], row["value"]) for row in record["legacy_metrics"]] == [
        ("final_normalized_value", .25), ("t50_s", 7.5)]


@pytest.mark.parametrize("points,options,expected,rows", [
    ([(0., 1.), (1., ONE_OVER_E), (2., .3), (3., .6), (4., .2), (5., .5)], {},
     {"status": "exact", "elapsed_s": 1., "recross_count": 2}, [9]),
    ([(0., 1.), (1., .8), (2., .7)], {},
     {"status": "right_censored", "elapsed_s": None, "lower_bound_s": 2.}, [10]),
    ([(2., .3), (4., .2)], {},
     {"status": "left_censored", "elapsed_s": None, "upper_bound_s": 2.}, [8]),
    ([(0., .8), (1., .2), (2., .8), (3., .2)], {"gaps": (1,)},
     {"status": "indeterminate", "elapsed_s": None, "lower_bound_s": 0., "upper_bound_s": 1.}, [8, 9]),
    ([(0., 1.), (1., .8), (1., .2), (2., -.2)], {},
     {"status": "indeterminate", "reason": "conflicting_observations_at_same_time"}, [9, 10]),
    ([(0., 1.), (2., .8), (1., .7), (3., .2)], {},
     {"status": "indeterminate", "reason": "nonmonotonic_source_clock"}, [9, 10]),
    ([(0., 1.), (1., .8), (1., .8), (2., -.2)], {},
     {"status": "interpolated", "elapsed_s": 1.0 + (.8 - ONE_OVER_E), "recross_count": 0}, [10, 11]),
    ([(0., 1.), (1., float("nan"))], {},
     {"status": "indeterminate", "reason": "nonfinite_observation"}, []),
    ([], {}, {"status": "indeterminate", "reason": "no_observations_after_origin"}, []),
])
def test_first_reach_distinguishes_exact_censoring_gaps_and_ambiguous_clock(points, options, expected, rows):
    [record] = stress_relaxation_analysis([_series(points, **options)], source_sha256="b" * 64)["series"]
    threshold = record["tau_1e"]
    assert {key: threshold[key] for key in expected} == expected
    assert [row["physical_row"] for row in threshold["observations"]] == rows


def test_source_bound_series_identity_is_not_a_display_sample_or_axis():
    points = [(0., 1.), (1., .31), (2., .2)]
    first = _series(points, column=0)
    second = _series(points, column=2, displayed=(1, 2))
    report = stress_relaxation_analysis([first, second], source_sha256="c" * 64)
    records = report["series"]
    assert records[0]["series_id"] != records[1]["series_id"] and records[0]["sample"] == records[1]["sample"]
    [renamed] = stress_relaxation_analysis([replace(first, sample="visual alias", points=first.points[1:])],
                                          source_sha256="c" * 64)["series"]
    assert renamed["series_id"] == records[0]["series_id"] and renamed["tau_1e"] == records[0]["tau_1e"]
    assert records[0]["tau_1e"]["elapsed_s"] == pytest.approx((1.0 - ONE_OVER_E) / .69)
    assert records[0]["legacy_metrics"] == records[1]["legacy_metrics"]


@pytest.mark.comprehensive
def test_live_native_linear_log_use_same_complete_measurements_without_rereading_display_csv(tmp_path, monkeypatch, capsys):
    import json
    from pathlib import Path

    import pymupdf
    from PIL import Image

    from sciplot_core.cli import main
    from sciplot_core.materials_rules import analysis
    from sciplot_core.semantic_sources.stress_relaxation_transform import resolve_stress_relaxation_transform

    source = tmp_path / "raw-relaxation.csv"
    source.write_text("Alpha|t_s,Alpha|sigma_over_sigma0,Beta|t_s,Beta|sigma_over_sigma0\n"
                      "0,1,0,1\n0.5,.88,1,.31\n1.5,.3,2,.20\n2,.2,3,.15\n")
    raw_sha = sha256(source.read_bytes()).hexdigest()

    def read_never(*args, **kwargs):
        raise AssertionError("The live task already holds complete normalized observations; do not read the plotted CSV.")

    monkeypatch.setattr(analysis, "_stress_relaxation_metrics", read_never)
    values = {}
    proof = {}
    points = {}
    for scale in ("linear", "log"):
        out = tmp_path / f"exports-{scale}"
        args = ["task", "create", str(source), "--rule", "rheology_stress_relaxation", "--x", "time",
                "--xscale", scale, "--y", "normalized_stress", "--task-dir", str(tmp_path / f"task-{scale}"),
                "--out", str(out), "--full", "--json"]
        assert main(args) == 0, capsys.readouterr()
        result = json.loads(capsys.readouterr().out)
        assert result["status"] == "complete" and result["ready_to_use"]
        publication = result["next_step"]["publication"]
        metrics = Path(publication["manifest"]).parent / "tables" / "analysis_metrics.csv"
        with metrics.open(newline="") as handle:
            reader = csv.DictReader(handle)
            assert reader.fieldnames == ["metric", "value", "unit", "status", "reason"]
            values[scale] = {row["metric"]: row["value"] for row in reader}
        [figure] = publication["figures"]
        pdf = next(Path(row["path"]) for row in figure["exports"] if row["format"] == "pdf")
        tiff = next(Path(row["path"]) for row in figure["exports"] if row["format"] == "tiff")
        with pymupdf.open(pdf) as actual, Image.open(tiff) as raster:
            assert actual[0].get_drawings() and not actual[0].get_images()
            assert "Alpha" in actual[0].get_text() and "Beta" in actual[0].get_text()
            assert raster.info["dpi"] == (300., 300.)
        transform = resolve_stress_relaxation_transform(source, xscale=scale)
        proof[scale] = stress_relaxation_analysis(transform.series, source_sha256=raw_sha)
        points[scale] = transform.series[1].points
    assert values["linear"] == values["log"]
    assert float(values["log"]["t50_s[Beta]"]) == pytest.approx(.5 / .69)
    assert proof["linear"] == proof["log"]
    assert points["linear"][0] == (0., 1.) and points["log"][0] == (1., .31)
    assert sha256(source.read_bytes()).hexdigest() == raw_sha
