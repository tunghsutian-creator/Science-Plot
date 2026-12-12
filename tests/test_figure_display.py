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
    from sciplot_core.plot_grammar.domain_values import CURRENT_VIEW_V2
    from sciplot_core.rendering_contract.registry import writer_binding
    from test_current_view import current

    spec, raw = current()
    spec["domain_semantics"] = CURRENT_VIEW_V2
    spec["rendering_contract"] = writer_binding()
    spec["guides"][0]["location"] = "inside-best"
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
    assert result["style_provenance"]["rendering:inside_best_binding"]["geometry_policy"] == "display_paths_v1"
    assert curve == samples[0]
    assert result["datasets"] == raw and curve["runs"] == [{"input_indices": [0, 1, 2]}, {"input_indices": [4, 5]}]
    vertices = list(_displayed_vertices(result, result["views"][0]["layers"][0]))
    assert vertices == list(zip(curve["x"], curve["y"], strict=True))
    assert (3, None) in vertices and (4.25, 8.25) in vertices

    assert validate_ir_v2(result) == result
    assert len(samples) == 3  # A file or other independent caller still re-derives.


@pytest.mark.focused
@pytest.mark.parametrize(("points", "samples"), [
    ([(0., .1), (.5, None), (1., .9)], [(0., .1), (1., .9)]),
    ([(-1., .5), (2., .5)], [(0., .5), (1., .5), (.2, .5), (.4, .5), (.6, .5), (.8, .5)]),
])
def test_legend_observes_projected_runs_without_inventing_bridges_or_dropping_visible_segments(points, samples):
    from sciplot_core.plot_grammar.mark_geometry import mark_data_geometry
    from sciplot_core.rendering_contract.current_inside_best import inside_best_geometry

    x, y = map(list, zip(*points, strict=True))
    data = {"x": x, "y": y}
    line = mark_data_geometry(data, {"type": "line"})
    markers = mark_data_geometry(data, {"type": "point"})
    projected = inside_best_geometry([("A", [])], {"size": "60x55", "x_min": 0., "x_max": 1.,
        "y_min": 0., "y_max": 1., "xscale": "linear", "yscale": "linear"},
        margins_mm={"left": 14., "right": 4.5, "bottom": 11., "top": 5.5}, font_size_pt=6.,
        key_length_mm=4., frame_visible=False, paths=[item.points for item in line + markers])
    assert projected is not None
    assert projected[0] == samples


@pytest.mark.comprehensive
def test_native_ordinary_legend_avoids_the_displayed_pchip_curve(tmp_path, capsys):
    import json
    from pathlib import Path
    import re

    import pymupdf

    from sciplot_core.cli import main

    source = tmp_path / "observable.csv"
    points = [(0.03, 0.03), (0.05, 0.96), (0.62, 0.23), (0.71, 0.68), (0.76, 0.10), (0.87, 0.99), (0.985, 0.04)]
    source.write_text("Time,Modulus\ns,Pa\n" + "".join(f"{x},{y}\n" for x, y in points))
    original = source.read_bytes()

    def cli(*args):
        code = main([*map(str, args), "--json"])
        reply = json.loads(capsys.readouterr().out)
        assert code == 0, reply
        return reply

    project = tmp_path / "ordinary.sciplot"
    created = cli("task", "create", source, "--rule", "ordinary_xy", "--x", "time", "--y", "storage_modulus", "--y-header",
                  "Modulus", "--x-min", 0, "--x-max", 1, "--y-min", 0, "--y-max", 1, "--label", "A", "--interpolation", "pchip",
                  "--interpolation-subdivisions", 12, "--project-file", project, "--task-dir", tmp_path / "task")["result"]
    assert created["status"] == "saved"
    plot = created["plot_id"]
    trace = cli("plot", "open", project, "--figure", plot, "--scope", "curve_trace", "--target-id", "layer:response:0",
                "--point-start", 0, "--point-end", len(points), "--direct")
    assert [point["mapped"] for point in trace["points"]] == [{"x": x, "y": y} for x, y in points]
    token = tmp_path / "revision.json"
    token.write_text(json.dumps(created["revision_token"]))
    export = ("plot", "export", project, "--plot-id", plot, "--revision", 0, "--revision-token", token, "--direct")
    native = cli(*export, "--output-dir", tmp_path / "native", "--editable-vsz")
    script = Path(native["exports"][0]["path"]).read_text()
    assert native["ready_to_use"]
    assert float(re.search(r"Set\('vertManual', ([^\)]+)\)", script)[1]) == pytest.approx(.025974026)
    pdf = cli(*export, "--output-dir", tmp_path / "pdf")
    assert pdf["ready_to_use"]
    with pymupdf.open(next(item["path"] for item in pdf["exports"] if item["format"] == "pdf")) as rendered:
        page = rendered[0]
        assert next(word[1] for word in page.get_text("words") if word[4] == "A") > page.rect.height * .65
    assert source.read_bytes() == original


@pytest.mark.comprehensive
def test_legend_marker_anchors_match_native_stride_restart_and_transparency(tmp_path, monkeypatch):
    from pathlib import Path

    import pymupdf

    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.plot_grammar.current_view import resolve_current_view
    from sciplot_core.plot_grammar.domain_values import CURRENT_VIEW_V2
    from sciplot_core.rendering_contract import current_inside_best
    from sciplot_core.rendering_contract.registry import writer_binding
    from test_current_view import current, fixed

    spec, raw = current()
    spec.update(domain_semantics=CURRENT_VIEW_V2, rendering_contract=writer_binding())
    spec["guides"][0]["location"] = "inside-best"
    fixed(spec, (0., 1.), (0., 1.))
    dataset = raw["raw:A"]
    dataset["columns"]["column:0"]["values"] = [.1, .2, .3, .4, None, .6, .7, .8, .9]
    dataset["columns"]["column:1"]["values"] = [.1, .2, .3, None, .5, .6, .7, .8, .9]
    source = dataset["provenance"]["sources"][0]
    source["rows"] = list(range(2, 11))
    source["table_selection"]["data_end_row"] = 11
    layer = spec["views"][0]["layers"][0]
    layer["marks"] = [mark for mark in layer["marks"] if mark["type"] == "point"]
    marker = layer["marks"][0]
    marker["style"].update(marker="diamond", marker_color="#d42b92", marker_thin_factor=2)

    prepared = current_inside_best.inside_best_geometry
    observations = []

    def observe(*args, **kwargs):
        observations.append(kwargs["paths"])
        return prepared(*args, **kwargs)

    monkeypatch.setattr(current_inside_best, "inside_best_geometry", observe)
    compiler = ManagedVeuszCompiler(warm=False)
    try:
        # The native whole-percent capability admits floating-point noise
        # around zero, but its 100% transparency emits no visible marker.
        for index, (opacity, visible) in enumerate(((1., [.1, .3, .6, .8]), (0., []),
                                                     (1e-12, []), (.01, [.1, .3, .6, .8]))):
            marker["style"]["marker_opacity"] = opacity
            ir = resolve(resolve_current_view(spec, raw), raw)
            assert observations[-1] == [((coordinate, coordinate),) for coordinate in visible]
            assert ir["datasets"] == raw and all(scale["domain"] == [0., 1.] for scale in ir["scales"])
            built = compiler.compile_ir(ir, tmp_path / str(index))
            exported = compiler.export_ir(ir, Path(built["document"]), tmp_path / str(index) / "pdf")
            assert exported["ready_to_use"]
            pdf = next(item["path"] for item in exported["exports"] if item["format"] == "pdf")
            px, py, pw, ph = ir["layout"]["panels"][0]["plot_mm"]
            with pymupdf.open(pdf) as rendered:
                centers = [(path["rect"].tl + path["rect"].br) / 2 for path in rendered[0].get_drawings()
                           if path["fill"] == pytest.approx((212 / 255, 43 / 255, 146 / 255), abs=.01)
                           and path["fill_opacity"] > 0]
            # Legend glyphs may share the color, but cannot coincide with these
            # native data positions on the diagonal of the actual plot bounds.
            marked = [coordinate for coordinate in (.1, .2, .3, .6, .7, .8, .9)
                      if any(abs(center.x - (px + coordinate * pw) * 72 / 25.4) < .75
                             and abs(center.y - (py + (1 - coordinate) * ph) * 72 / 25.4) < .75
                             for center in centers)]
            assert marked == visible
    finally:
        compiler.close()


def test_single_view_authoring_is_fresh_and_keeps_display_out_of_science():
    from sciplot_core.plot_grammar.authoring import single_view_figure, view_legend

    def build():
        spec, _ = example()
        view = spec["views"][0]
        return single_view_figure(view_id=view["id"], scales=spec["scales"], axes=view["axes"],
                                  layers=view["layers"], guides=[view_legend(view_id=view["id"])])

    first, second = build(), build()
    assert first == second
    first["theme"]["figure"]["line"] = {"line_width_pt": 1.2}
    first["guides"][0]["location"] = "top-right"
    assert second == build()
    science, presentation = split_figure_spec(first)
    assert science == split_figure_spec(second)[0]
    assert merge_figure_spec(science, presentation) == first
