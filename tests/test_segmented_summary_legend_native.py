"""Public original-data summaries and exact-current native component clearance."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.mapping_contract.source_identity import source_view_id
from sciplot_core.qa.audit_support import _run_veusz_audit
from sciplot_core.studio_core.document_edit_state import run_document_worker
from sciplot_core.studio_core.review_artifacts import _current_layout_issues
from test_segmented_summary_legend import ORIGINAL
from test_task_ordinary_categorical_native import _binding, _cli, _cold_export, _document, _request


def _native_cells(loaded):
    return {name: ((data.data.dtype.str, data.data.shape, data.data.tobytes())
                  if hasattr(data.data, "tobytes") else tuple(data.data))
            for name, data in loaded.data.items()}


@pytest.mark.comprehensive
@pytest.mark.parametrize("mode", ["mean_sample_sd", "mean_sample_sd_n"])
def test_public_original_high_first_summary_exports_clear_native_component_legend(tmp_path, mode, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from sciplot_core.veusz_worker.document_edit import loaded_native_document

    source = tmp_path / "readings.csv"
    source.write_text(ORIGINAL)
    original = file_sha256(source)
    assert original == "0d684ec43017ff7fa28068d6ef35ac4b5b08678ada014afb5e05dbd18b51ee4c"
    binding = _binding(source, mode, category_order=["P", "Q"], condition_order=["dry", "wet"],
        category_aliases={"P": "Control", "Q": "Treated"},
        series_styles=[{"label": "dry", "color": "#215977"}, {"label": "wet", "color": "#B65B43"}])
    created = _cli("task", "start", "--request", _request(tmp_path, source, binding),
        "--task-dir", tmp_path / "task")
    assert created["status"] == "complete", created
    document, spec_path, spec = _document(created)
    groups = spec["categorical"]["groups"]
    assert [group["raw_values"] for group in groups] == [[1.8, 2.2], [3.2, 3.6], [1.3, 1.7, 1.5], [2.1, 2.5]]
    assert [group["bar_mean"] for group in groups] == pytest.approx([2., 3.4, 1.5, 2.3])
    assert [group["bar_error"] for group in groups] == pytest.approx([.2 * 2**.5, .2 * 2**.5, .2, .2 * 2**.5])
    assert [group["replicate_count"] for group in groups] == [2, 2, 3, 2]
    # Creation labels become ID-bound styles; physical factors remain P/Q and dry/wet.
    namespace = str(source.resolve())
    expected_groups = [{"version": 1, "source_namespace": namespace,
        "source_id": source_view_id(namespace, binding["table_selection"], [0, 1, 2],
            selector={"sample": sample, "condition": condition}),
        "sample": sample, "category": sample, "condition": condition}
        for sample in ("P", "Q") for condition in ("dry", "wet")]
    assert len({group["source_id"] for group in expected_groups}) == 4
    assert [item["source_binding"] for item in spec["series"]] == expected_groups
    assert [group["source_binding"] for group in groups] == expected_groups
    assert [item["name"] for item in spec["series"]] == [group["source_id"] for group in expected_groups]
    assert [item["label"] for item in spec["series"]] == [
        "Control || dry", "Control || wet", "Treated || dry", "Treated || wet"]
    assert [item["color"] for item in spec["series"]] == ["#215977", "#B65B43", "#215977", "#B65B43"]
    saved_binding = spec["source_request"]["categorical_binding"]
    assert type(saved_binding["source_identity_version"]) is int
    assert saved_binding == {**binding, "source_identity_version": 1, "source_namespace": namespace,
        # Styles retain the request's condition-major order, independently of draw order.
        "series_styles": [
            {"label": "Control || dry", "color": "#215977", "series_id": expected_groups[0]["source_id"]},
            {"label": "Treated || dry", "color": "#215977", "series_id": expected_groups[2]["source_id"]},
            {"label": "Control || wet", "color": "#B65B43", "series_id": expected_groups[1]["source_id"]},
            {"label": "Treated || wet", "color": "#B65B43", "series_id": expected_groups[3]["source_id"]}]}
    assert spec["axes"]["x"]["category_labels"] == ["Control", "Treated"]
    placement = spec["legend"]["placement_diagnostics"]
    assert placement["axis_reserve"]["side"] == "top" and spec["axes"]["y"]["min"] == 0
    audit, error = _run_veusz_audit([document])
    assert error is None
    actual = audit["documents"][0]
    geometry = actual["segmented_legend_geometry"]
    assert geometry["coverage_complete"] and len(geometry["legends"]) == 6, geometry
    assert min(item["minimum_curve_clearance_mm"] for item in geometry["legends"]) >= placement["required_curve_clearance_mm"]
    issues = _current_layout_issues(spec, document_path=document, native_audit=actual)
    assert not any(item["severity"] == "critical" for item in issues)
    journal = json.loads((Path(created["task_dir"]) / "task.json").read_text())
    manifest = json.loads(Path(journal["result"]["studio_run"]["manifest"]).read_text())
    assert manifest["qa"]["studio_layout"]["status"] == "passed"
    assert manifest["qa"]["publication"]["veusz_document_audit"]["documents"][0]["segmented_legend_geometry"]["coverage_complete"]
    assert run_document_worker("audit-spec-data", document, spec_path)["status"] == "passed"
    cold = _cold_export(tmp_path, created["project"])
    assert cold["status"] == "complete" and all(Path(path).is_file() for path in cold["next_step"]["images"])

    # Recreate the prior colliding viewport through the native API. Raw dataset
    # cells and the complete mean/SD/n source contract remain untouched.
    bad = tmp_path / "colliding_native.vsz"
    with loaded_native_document(document) as loaded:
        from veusz.document import CommandInterface

        before = _native_cells(loaded)
        ci = CommandInterface(loaded)
        ci.Set("/page1/graph1/y/max", 3.7)
        for index, group in enumerate(groups, 1):
            ci.Set(f"/page1/graph1/categorical_bar_fill_{index}/height", [group["bar_mean"] / 3.7])
        ci.Save(str(bad))
        assert _native_cells(loaded) == before
    bad_spec = deepcopy(spec)
    bad_spec["axes"]["y"]["max"] = 3.7
    bad_audit, error = _run_veusz_audit([bad])
    assert error is None
    bad_actual = bad_audit["documents"][0]
    assert bad_actual["segmented_legend_geometry"]["coverage_complete"]
    assert any(item["minimum_curve_clearance_mm"] == 0 for item in bad_actual["segmented_legend_geometry"]["legends"])
    bad_issues = _current_layout_issues(bad_spec, document_path=bad, native_audit=bad_actual)
    assert any(item["id"] == "legend_curve_clearance_below_target" and item["severity"] == "critical" for item in bad_issues)
    assert bad_spec["categorical"] == spec["categorical"] and file_sha256(source) == original
    (tmp_path / "geometry_evidence.json").write_text(json.dumps({"original_source_sha256": original,
        "complete_groups": groups, "final_native_audit": actual, "colliding_native_audit": bad_actual,
        "current_issues": issues, "colliding_issues": bad_issues}, ensure_ascii=False, indent=2))


@pytest.mark.comprehensive
def test_public_dense_component_labels_remain_blocked_in_fixed_frame(tmp_path):
    source = tmp_path / "dense.csv"
    condition = "Very long measurement condition " * 4
    source.write_text("Sample,Condition,Strength (MPa)\n" + "".join(
        f"{sample},{condition}{condition_index},{value}\n"
        for sample in ("P", "Q") for condition_index in (1, 2) for value in (2, 3)))
    original = file_sha256(source)
    binding = _binding(source, "mean_sample_sd", category_order=["P", "Q"])
    result = _cli("task", "start", "--request", _request(tmp_path, source, binding),
        "--task-dir", tmp_path / "task", success=False)
    assert result["status"] == "blocked", result
    assert not (tmp_path / "dense_SciPlot").exists() and file_sha256(source) == original


@pytest.mark.comprehensive
@pytest.mark.parametrize("sample_count", [2, 10])
def test_public_signed_grouped_bars_keep_native_zero_fills_and_sd(tmp_path, sample_count):
    from statistics import fmean, stdev

    import numpy as np
    from PIL import Image
    import pymupdf

    from sciplot_core.veusz_audit.segmented_legend_geometry import _painted_box
    from sciplot_core.veusz_worker.document_edit import loaded_native_document
    from veusz.document.painthelper import PaintHelper

    source = tmp_path / "signed.csv"
    conditions = ["Dry", "Wet"]
    samples = [f"{i:02}" for i in range(sample_count)]
    values = {(sample, condition): [float(index + 1), float(index + 1.2), float(index + 1.4)]
              for index, sample in enumerate(samples) for condition in conditions}
    values[(samples[0], "Dry")] = [.85, .04, 0.]
    values[(samples[1], "Wet")] = [-.85, -.04, 0.]
    source.write_text("Sample,Condition,Strength (MPa)\n" + "".join(
        f"{sample},{condition},{str(value) if value is not None else ''}\n"
        for (sample, condition), assigned in values.items() for value in [*assigned, None]))
    before = file_sha256(source)
    binding = _binding(source, "mean_sample_sd_n", category_order=samples, condition_order=conditions,
                       category_aliases={"00": "Control"})
    out = tmp_path / "published"
    request = _request(tmp_path, source, binding, missing_values="exclude", out=str(out))
    created = _cli("task", "start", "--request", request, "--task-dir", tmp_path / "task", "--full")
    assert created["status"] == "complete", created
    project, spec_path, spec = _document(created)
    groups = spec["categorical"]["groups"]
    assert len(groups) == 2 * sample_count
    assert spec["axes"]["y"]["min"] < 0 < spec["axes"]["y"]["max"]
    target_group = next(group for group in groups if group["sample_label"] == "00" and group["condition_label"] == "Dry")
    assert target_group["bar_mean"] > 0 > target_group["bar_mean"] - target_group["bar_error"]
    negative_group = next(group for group in groups if group["sample_label"] == "01" and group["condition_label"] == "Wet")
    assert negative_group["bar_mean"] < 0 < negative_group["bar_mean"] + negative_group["bar_error"]
    with loaded_native_document(project) as loaded:
        dpi = (72., 72.)
        paint = PaintHelper(loaded, loaded.pageSize(0, dpi=dpi, integer=False), dpi=dpi)
        loaded.paintTo(paint, 0)
        graph = loaded.resolveWidgetPath(None, "/page1/graph1")
        x_axis, y_axis = graph.getChild("x"), graph.getChild("y")
        bounds = paint.widgetBounds(graph)
        data_width = spec["categorical"]["visual_style"]["bar_width_fraction"]
        for index, group in enumerate(groups, start=1):
            original = values[(group["sample_label"], group["condition_label"])]
            expected_mean, expected_sd = fmean(original), stdev(original)
            assert group["bar_mean"] == pytest.approx(expected_mean)
            assert group["bar_error"] == pytest.approx(expected_sd)
            assert group["replicate_count"] == len(original) == 3
            assert group["raw_values"] == original
            fill = graph.getChild(f"categorical_bar_fill_{index}")
            bar = _painted_box(fill, {"helper": paint})
            x_left, x_right = sorted(x_axis.dataToPlotterCoords(bounds,
                np.asarray([group["position"] - data_width/2, group["position"] + data_width/2])))
            y_top, y_bottom = sorted(y_axis.dataToPlotterCoords(bounds, np.asarray([0., expected_mean])))
            assert bar == pytest.approx([value*25.4/72 for value in (x_left, y_top, x_right, y_bottom)], abs=1e-7)
            error = graph.getChild(f"categorical_bar_error_{index}_1")
            [stroke] = paint.getControlGraph(error)
            endpoints = sorted([stroke.line[1], stroke.line[3]])
            target = sorted(y_axis.dataToPlotterCoords(bounds, np.asarray([expected_mean-expected_sd, expected_mean+expected_sd])))
            assert endpoints == pytest.approx(target)
            assert bounds[1] <= endpoints[0] <= endpoints[1] <= bounds[3]
    assert run_document_worker("audit-spec-data", project, spec_path)["status"] == "passed"
    (pdf,) = out.rglob("*.pdf")
    with pymupdf.open(pdf) as document:
        assert not document[0].get_images() and document[0].get_drawings()
        assert "Control" in document[0].get_text() and "MPa" in document[0].get_text()
    (tif,) = out.rglob("*.tiff")
    with Image.open(tif) as image:
        assert tuple(map(float, image.info["dpi"])) == (300., 300.)
        assert image.size == (708 if sample_count == 2 else 2125, 649)
    assert file_sha256(source) == before
