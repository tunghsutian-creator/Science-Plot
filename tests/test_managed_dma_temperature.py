"""Public generated DMA control through the explicit Managed entrypoint."""
import math
from pathlib import Path
from sys import float_info

import pytest


@pytest.mark.comprehensive
def test_dma_managed_composes_canonical_pressure_steps_without_clipping_observations(tmp_path, monkeypatch):
    import pymupdf

    from sciplot_core.native_process import PersistentWorker
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.plot_engine.storage import load_head, read
    from sciplot_core.semantic_sources.dma_temperature_transform import resolve_dma_temperature_transform
    from sciplot_core.task_semantic_creation import build_managed_request
    from sciplot_core.task_semantic_plan import prepare_plan

    source = tmp_path / "Sample A.csv"
    raw_pressures = (1000., -5., 570., 3.611, -3.611, .000001, 1e6, 0.)
    source.write_text("Temperature (K),Sample A Storage Modulus (kPa)\n" + "".join(
        f"{273.15 + 10 * index!r},{pressure!r}\n" for index, pressure in enumerate(raw_pressures)))
    original = source.read_bytes()
    old = resolve_dma_temperature_transform(source).series[0]
    intent = {
        "rule_id": "dma_temperature_sweep",
        "x": {"quantity": "temperature", "header": "Temperature (K)", "unit": "°C"},
        "y": {"quantity": "storage_modulus", "header": "Sample A Storage Modulus (kPa)", "unit": "MPa"},
    }
    plan = prepare_plan([source], intent)
    assert not plan["decisions"]
    managed = build_managed_request({"request": {"intent": intent}, "semantic_plan": plan,
                                     "semantic_choices": {}, "intent_revision": 1, "task_dir": str(tmp_path / "task")})
    binding = managed["data_binding"]
    steps = [item["parameters"] for item in binding["transforms"] if item["kind"] == "convert_unit"]
    assert [(step["from_unit"], step["to_unit"]) for step in steps] == [("K", "°C"), ("kPa", "Pa"), ("Pa", "MPa")]
    service = PlotService()
    compiler = ManagedVeuszCompiler(warm=False)
    commands = []
    dispatch = PersistentWorker.run

    def observe(worker, command, **kwargs):
        commands.append(command[3])
        return dispatch(worker, command, **kwargs)

    monkeypatch.setattr(PersistentWorker, "run", observe)
    try:
        result = service.create(managed)
        assert result["ready_to_use"], result
        assert commands == ["compile-plot-ir", "export-document"]
        head = load_head(Path(result["plot"]))
        ir = read(Path(head["binding"]["ir_path"]))
        layer = ir["views"][0]["layers"][0]
        assert all(scale["transform"] == "linear" for scale in ir["scales"])
        y_scale = next(scale for scale in ir["scales"] if scale["dimension"] == "y")
        assert y_scale["domain"][0] < -.005
        assert ir["guides"][0]["entries"][0]["label"] == old.sample
        columns = ir["datasets"][layer["dataset_id"]]["columns"]
        assert (columns["x"]["unit"], columns["y"]["unit"]) == (old.x_unit, old.y_unit) == ("°C", "MPa")
        assert columns["x"]["values"] == [temperature for temperature, _ in old.points]
        values = columns["y"]["values"]
        assert values == [value * 1000. * 1e-6 for value in raw_pressures]
        # Old: round the composed factor, then multiply a measurement.
        # Managed: round the measurement at Pa, then multiply to MPa.
        # On normal binary64 values both chains have two rounding steps
        # (each <= epsilon/2 relative), so 4*epsilon safely bounds their
        # relative difference. No absolute slack hides a changed sign or zero.
        for value, (_, native_value) in zip(values, old.points, strict=True):
            assert math.isclose(value, native_value, rel_tol=4 * float_info.epsilon, abs_tol=0.)
        # The signed 3.611 kPa counterexamples are not within one ULP.
        for index in (3, 4):
            native_value = old.points[index][1]
            assert abs(values[index] - native_value) == 2 * math.ulp(native_value)
        assert min(values) == -.005
        assert compiler._require_exact(ir, Path(head["binding"]["document"]))["scientific_audit"]["status"] == "passed"
        with pymupdf.open(next(p["path"] for p in result["exports"] if p["format"] == "pdf")) as pdf:
            assert pdf[0].get_drawings()
    finally:
        compiler.close()
        service.close()
    assert source.read_bytes() == original


@pytest.mark.comprehensive
@pytest.mark.parametrize(("samples", "count"), [(2, 13), (10, 501)])
def test_measured_dma_resolves_original_pairs_and_paints_native_gaps(tmp_path, samples, count):
    from contextlib import closing
    import csv

    import numpy as np
    from PIL import Image
    import pymupdf

    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.plot_engine.storage import load_head, read
    from sciplot_core.task_semantic_creation import build_managed_request
    from sciplot_core.task_semantic_plan import prepare_plan
    from sciplot_core.veusz_worker.document_edit import loaded_native_document

    input_file = tmp_path / "Thermal observations.csv"
    names = ["00", "0"] if samples == 2 else ["DMA 00", "DMA 0", *(f"DMA {index:02d}" for index in range(2, samples))]
    rows = []
    gap = count // 3
    with input_file.open("w", newline="") as handle:
        output = csv.writer(handle)
        output.writerow([header for name, i in zip(names, range(samples), strict=True)
                         for header in (("Measured Temperature (K)" if i % 2 == 0 else "Temperature (°C)"),
                                        name + (" Storage Modulus (kPa)" if i % 2 == 0 else " Storage Modulus (GPa)"))])
        for i in range(count):
            values = []
            for j in range(samples):
                temp = (i if i != gap + 1 else i - 2) / 8
                value = 0. if i == 0 else -3.611 if i == count - 2 else 20. / (1 + i + j)
                values.extend((temp + 273.15 if j % 2 == 0 else temp,
                               None if (i, j) == (gap, 0) else value if j % 2 == 0 else value * 1e-6))
            rows.append(values)
            output.writerow(values)
    raw = input_file.read_bytes()
    intent = {"rule_id": "dma_temperature_sweep", "x": {"quantity": "temperature"},
              "y": {"quantity": "storage_modulus"}}
    plan = prepare_plan([input_file], intent)
    assert plan["decisions"] == []
    assert [block["sample"] for block in plan["selection"]["available"]] == names
    assert plan["selection"]["available"][0]["dma_temperature_measurement"] == {
        "sample_position": "dma-temperature:0:0:1", "physical_row_count": count,
        "finite_pair_count": count - 1, "missing_pair_count": 1,
        "original_x_unit": "K", "original_y_unit": "kPa",
    }
    for index, choice in enumerate(plan["resolved_bindings"]):
        xy = choice["coordinates"]
        assert [xy[role]["column_index"] for role in ("x", "y")] == [index * 2, index * 2 + 1]
        assert [xy[role]["unit"] for role in ("x", "y")] == ["°C", "MPa"]
    managed = build_managed_request({"request": {"intent": intent}, "semantic_plan": plan,
                                     "semantic_choices": {}, "intent_revision": 1, "task_dir": str(tmp_path / "task")})
    compiler = ManagedVeuszCompiler(warm=False)
    try:
        with closing(PlotService()) as service:
            result = service.create(managed)
        assert result["ready_to_use"], result
        head = load_head(Path(result["plot"]))
        ir = read(Path(head["binding"]["ir_path"]))
        layers = ir["views"][0]["layers"]
        guide, = ir["guides"]
        assert guide["columns"] == (1 if samples == 2 else 2)
        if samples > 2:
            assert "position_fraction" not in guide
        assert [layer["label"] for layer in layers] == names
        for index, layer in enumerate(layers):
            point, = [mark for mark in layer["marks"] if mark["type"] == "point"]
            stride = point["style"]["marker_thin_factor"]
            assert (stride > 1) if count == 501 else (stride == 1)
            xy = ir["datasets"][layer["dataset_id"]]["columns"]
            expect_x = [row[index * 2] - 273.15 if index % 2 == 0 else row[index * 2] for row in rows]
            expect_y = [None if row[index * 2 + 1] is None else
                        (row[index * 2 + 1] * (1000. if index % 2 == 0 else 1e9)) * 1e-6 for row in rows]
            assert xy["x"]["values"] == expect_x
            assert xy["y"]["values"] == expect_y
        first = ir["datasets"][layers[0]["dataset_id"]]["columns"]
        vec = Path(head["binding"]["document"])
        assert compiler._require_exact(ir, vec)["scientific_audit"]["status"] == "passed"
        with loaded_native_document(vec) as native:
            # Verify the real editable VSZ has the full measured first curve,
            # including native NaN at the exact missing observation.
            y = np.array([np.nan if value is None else value for value in first["y"]["values"]])
            datasets = [value.data for value in native.data.values()
                        if getattr(value, "datatype", None) == "numeric"]
            assert any(np.array_equal(dataset, y, equal_nan=True) for dataset in datasets)
        files = {item["format"]: Path(item["path"]) for item in result["exports"]}
        with pymupdf.open(files["pdf"]) as pdf:
            page = pdf[0]
            assert page.get_drawings() and not page.get_images()
            assert "E′ (MPa)" in page.get_text() and "Temperature (°C)" in page.get_text()
            assert "Storage modulus" not in page.get_text() and "italic" not in page.get_text()
            assert page.rect.width * 25.4 / 72 == pytest.approx(60 if samples == 2 else 120, abs=.1)
            if samples > 2:
                assert all(name in page.get_text() for name in names)
        with Image.open(files["tiff_300"]) as raster:
            assert raster.info["dpi"] == pytest.approx((300., 300.))
    finally:
        compiler.close()
    assert input_file.read_bytes() == raw


def test_dma_plan_does_not_allow_a_caller_to_override_physical_quantity_or_pair(tmp_path):
    from sciplot_core.source_inspection.input_errors import SourceInputError
    from sciplot_core.task_errors import TaskControlError
    from sciplot_core.task_semantic_plan import prepare_plan, prepare_verified_curve_plan

    source = tmp_path / "Exact bad rate.csv"
    header = "Temperature Ramp Rate (K)"
    source.write_text(header + ",00 Storage Modulus (kPa)\n273.15,1000\n283.15,900\n")
    intent = {"rule_id": "dma_temperature_sweep", "x": {"quantity": "temperature", "unit": "°C", "header": header},
              "y": {"quantity": "storage_modulus", "unit": "MPa"}}
    with pytest.raises(SourceInputError, match="needs measured absolute Temperature"):
        prepare_plan([source], intent)
    source.write_text("Temperature (K),00 Storage Modulus (kPa),Temperature (°C),0 Storage Modulus (GPa)\n"
                      "273.15,1000,0,.001\n283.15,900,10,.0009\n")
    intent["x"].pop("header")
    with pytest.raises(TaskControlError):
        prepare_verified_curve_plan(source, intent, pairs=[{"x": 2, "y": 1}, {"x": 0, "y": 3}])
