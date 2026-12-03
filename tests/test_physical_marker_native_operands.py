"""Native physical density leaves the connecting line's measured arrays untouched."""
from pathlib import Path

import pytest

from sciplot_core.plot_backends.figure_marks import mark_path
from sciplot_core.plot_backends.physical_markers import physical_marker_occurrence
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_backends.native_primitives import dataset_name, display_dataset_name
from test_figure_grammar import example, resolve


@pytest.mark.comprehensive
def test_physical_density_native_point_arrays_leave_the_raw_line_and_science_untouched(tmp_path):
    from sciplot_core.rendering_contract.registry import writer_binding
    from sciplot_core.veusz_worker.document_edit import loaded_native_document

    spec, raw = example()
    spec["rendering_contract"] = writer_binding()
    spec["layout"].update(width_mm=90, height_mm=62)
    spec["guides"] = []
    layer = spec["views"][0]["layers"][0]
    layer["marks"][1]["style"].update(marker_density="physical", marker="circle")
    cols = raw["raw:A"]["columns"]
    cols["column:0"]["values"] = [1, 1.001, 8]
    cols["column:1"]["values"] = [1, 1.001, 8]
    ir = resolve(spec, raw)
    view, = ir["views"]
    selected = physical_marker_occurrence(ir, view)
    assert selected.indices("mark:point") == (0, 2)
    result = ManagedVeuszCompiler().compile_ir(ir, tmp_path / "native", preview=False)
    assert result["publication_qa"]["status"] == "passed"
    receipt = result["publication_qa"]["physical_markers"][view["id"]]
    assert receipt == {"status": "verified", "counts": {"eligible": 3, "painted": 2, "represented": 2},
                       "adaptive_painted": 2, "coincident_glyphs": 0, "coincident_observations": 0,
                       "unavoidable_collisions": []}
    with loaded_native_document(Path(result["document"])) as native:
        point = native.resolveWidgetPath(None, mark_path(view["id"], layer["id"], "mark:point"))
        line = native.resolveWidgetPath(None, mark_path(view["id"], layer["id"], "mark:line"))
        assert point.settings.xData == display_dataset_name("mark:point", "x")
        assert line.settings.xData == dataset_name("raw:A", "column:0")
        assert native.data[point.settings.xData].data.tolist() == [1., 8.]
        assert native.data[line.settings.xData].data.tolist() == [1., 1.001, 8.]


@pytest.mark.comprehensive
def test_native_receipt_distinguishes_coincident_rows_and_unavoidable_physical_overlap(tmp_path):
    from sciplot_core.rendering_contract.registry import writer_binding

    spec, raw = example()
    spec["rendering_contract"] = writer_binding()
    spec["layout"].update(width_mm=90, height_mm=62)
    spec["guides"] = []
    spec["views"][0]["layers"][0]["marks"][1]["style"].update(marker_density="physical", marker="circle")
    dataset = raw["raw:A"]
    for column in dataset["columns"].values():
        column["values"] = [1., 1., None, 1.001, 8.]
    [origin] = dataset["provenance"]["sources"]
    origin["rows"] = list(range(2, 7))
    origin["table_selection"]["data_end_row"] = 7
    ir = resolve(spec, raw)
    result = ManagedVeuszCompiler().compile_ir(ir, tmp_path / "native", preview=False)
    receipt = result["publication_qa"]["physical_markers"]["view:A"]
    assert receipt["adaptive_painted"] == 3
    assert receipt["coincident_glyphs"] == 1
    assert receipt["coincident_observations"] == 2
    [collision] = receipt["unavoidable_collisions"]
    assert {collision["left"]["index"], collision["right"]["index"]} == {0, 3}
    assert 0 < collision["distance_mm"] < collision["required_mm"]


@pytest.mark.comprehensive
def test_zero_survivor_layer_reopens_without_inventing_native_points(tmp_path):
    from copy import deepcopy
    from math import isnan

    from sciplot_core.rendering_contract.registry import writer_binding
    from sciplot_core.veusz_worker.document_edit import loaded_native_document

    spec, raw = example()
    spec["rendering_contract"] = writer_binding()
    spec["layout"].update(width_mm=90, height_mm=62)
    spec["guides"] = []
    view, = spec["views"]
    fixed, = view["layers"]
    adaptive = deepcopy(fixed)
    adaptive["id"] = "layer:adaptive"
    adaptive["marks"][0]["id"] = "mark:adaptive-line"
    adaptive["marks"][1]["id"] = "mark:adaptive-point"
    adaptive["marks"][1]["style"].update(marker_density="physical", marker="star")
    view["layers"].append(adaptive)
    ir = resolve(spec, raw)
    selection = physical_marker_occurrence(ir, ir["views"][0])
    assert selection.indices("mark:adaptive-point") == ()
    result = ManagedVeuszCompiler().compile_ir(ir, tmp_path / "native", preview=False)
    proof = result["publication_qa"]["physical_markers"][view["id"]]
    assert proof["status"] == "verified" and proof["adaptive_painted"] == 0
    with loaded_native_document(Path(result["document"])) as native:
        for channel in ("x", "y"):
            sentinel, = native.data[display_dataset_name("mark:adaptive-point", channel)].data
            assert isnan(sentinel)
        line = native.resolveWidgetPath(None, mark_path(view["id"], adaptive["id"], "mark:adaptive-line"))
        assert line.settings.xData == dataset_name("raw:A", "column:0")
        assert native.data[line.settings.xData].data.tolist() == raw["raw:A"]["columns"]["column:0"]["values"]
