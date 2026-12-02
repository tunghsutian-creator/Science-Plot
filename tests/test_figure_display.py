"""Display interpolation is presentation, with separately audited native arrays."""
from copy import deepcopy

import pytest

from sciplot_core.plot_backends.figure_marks import mark_geometry
from sciplot_core.plot_backends.native_primitives import dataset_name, native_datasets
from sciplot_core.plot_document import DocumentError
from sciplot_core.plot_grammar import merge_figure_spec, split_figure_spec
from sciplot_core.plot_grammar.ir import seal_ir_v2
from test_figure_grammar import example, resolve


def interpolated():
    spec, datasets = example()
    line = spec["views"][0]["layers"][0]["marks"][0]
    assert line["type"] == "line"
    line["interpolation"] = {"method": "pchip", "subdivisions": 4, "purpose": "display", "boundary": "preserve_gaps"}
    return spec, datasets


def test_interpolation_changes_presentation_only_and_raw_values_survive_compilation():
    spec, raw = interpolated()
    original = deepcopy(raw)
    plain = deepcopy(spec)
    plain["views"][0]["layers"][0]["marks"][0].pop("interpolation")
    science, presentation = split_figure_spec(spec)
    assert split_figure_spec(plain)[0] == science
    assert split_figure_spec(plain)[1] != presentation
    assert merge_figure_spec(science, presentation) == spec
    ir = resolve(spec, raw)
    assert ir["datasets"] == original and raw == original
    line, point = ir["views"][0]["layers"][0]["marks"]
    curve = ir["display_curves"][line["id"]]
    assert curve["source_dataset_id"] == "raw:A"
    assert curve["curve"]["original_indices"] == [0, 4, 8]
    assert len(curve["curve"]["x"]) == 9
    view, layer = ir["views"][0], ir["views"][0]["layers"][0]
    line_geometry = mark_geometry(ir, view, layer, line)[0]
    point_geometry = mark_geometry(ir, view, layer, point)[0]
    assert point_geometry == {"xData": dataset_name("raw:A", "column:0"), "yData": dataset_name("raw:A", "column:1")}
    assert line_geometry != point_geometry
    arrays = native_datasets(ir)
    assert arrays[line_geometry["xData"]] == curve["curve"]["x"]
    assert arrays[point_geometry["xData"]] == original["raw:A"]["columns"]["column:0"]["values"]


@pytest.mark.parametrize("mutation", ["values", "origin", "extra", "missing", "source"])
def test_ir_cannot_seal_forged_display_line_or_ignored_evidence(mutation):
    spec, raw = interpolated()
    ir = resolve(spec, raw)
    line = ir["views"][0]["layers"][0]["marks"][0]
    curve = ir["display_curves"][line["id"]]
    if mutation == "values":
        curve["curve"]["y"][1] = 123
    elif mutation == "origin":
        curve["curve"]["original_indices"] = [0, 1, 2]
    elif mutation == "extra":
        ir["display_curves"]["unbound"] = deepcopy(curve)
    elif mutation == "missing":
        ir.pop("display_curves")
    else:
        curve["source_dataset_id"] = "another"
    with pytest.raises(DocumentError):
        seal_ir_v2(ir)


def test_plain_historical_ir_has_no_display_fields_or_extra_arrays():
    spec, raw = example()
    ir = resolve(spec, raw)
    assert "display_curves" not in ir
    assert len(native_datasets(ir)) == 2


@pytest.mark.parametrize("field,value", [("purpose", "analysis"), ("subdivisions", 33), ("method", "spline"), ("boundary", "drop_duplicates")])
def test_closed_mark_contract_rejects_silent_smoothing_behaviour(field, value):
    spec, raw = interpolated()
    spec["views"][0]["layers"][0]["marks"][0]["interpolation"][field] = value
    with pytest.raises(DocumentError):
        resolve(spec, raw)

def test_current_width_fit_interpolates_once_across_viewport_qa_probes_and_seal(monkeypatch):
    from sciplot_core.plot_backends.figure_qa import _displayed_vertices
    from sciplot_core.plot_grammar import display, validate_ir_v2
    from sciplot_core.plot_grammar import mark_geometry as geometry
    from sciplot_core.plot_grammar.compiler import fit_figure_width
    from test_current_view import current

    spec, raw = current()
    columns = raw["raw:A"]["columns"]
    columns["column:0"]["values"] = [0, 1, 2, 3, 4, 5]
    columns["column:1"]["values"] = [1, 3, 4, None, 8, 9]
    original = raw["raw:A"]["provenance"]["sources"][0]
    original["rows"] = list(range(2, 8))
    original["table_selection"]["data_end_row"] = 8
    line = spec["views"][0]["layers"][0]["marks"][0]
    line["interpolation"] = {"method": "pchip", "subdivisions": 4, "purpose": "display", "boundary": "preserve_gaps"}
    samples = []
    actual = display.interpolate_display

    def observe(x, y, **settings):
        result = actual(x, y, **settings)
        samples.append(result)
        return result

    # Observe both old call sites: neither may repeat display interpolation
    # for geometry, retries or sealing within the same trusted producer.
    monkeypatch.setattr(display, "interpolate_display", observe)
    monkeypatch.setattr(geometry, "interpolate_display", observe)
    spec["guides"][0]["labels"] = {"layer:modulus": "A longer synthetic legend label"}
    fitted, attempts = fit_figure_width(spec, raw, [60, 120])
    assert fitted is not None
    assert [item["status"] for item in attempts] == ["no_space", "fit"]
    assert len(samples) == 1

    result = resolve(fitted, raw)
    assert len(samples) == 2  # Independent compilation has its own observation.
    curve = result["display_curves"][line["id"]]["curve"]
    assert curve == samples[0]
    assert result["datasets"] == raw and curve["runs"] == [{"input_indices": [0, 1, 2]}, {"input_indices": [4, 5]}]
    vertices = list(_displayed_vertices(result, result["views"][0]["layers"][0]))
    assert vertices == list(zip(curve["x"], curve["y"], strict=True))
    assert (3, None) in vertices and (4.25, 8.25) in vertices

    assert validate_ir_v2(result) == result
    assert len(samples) == 3  # A file or other independent caller still re-derives.
