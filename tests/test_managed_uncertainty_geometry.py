"""Actual right-axis error and band primitives drive placement and native QA."""
from copy import deepcopy
from pathlib import Path

import pytest

from sciplot_core.plot_backends.figure_marks import mark_path, scale_name
from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_grammar.current_view import resolve_current_view
from sciplot_core.plot_grammar.domain_values import CURRENT_VIEW_V2
from sciplot_core.rendering_contract.registry import writer_binding
from sciplot_core.veusz_worker.document_edit import loaded_native_document
from test_figure_grammar import example, resolve


def _fixture():
    spec, datasets = example()
    spec.update(domain_semantics=CURRENT_VIEW_V2, rendering_contract=writer_binding(),
                axis_layout_policy="decorated_secondary_sides_v1")
    spec["layout"].update(width_mm=120, height_mm=79)
    view = spec["views"][0]
    view["panel_label"] = None
    base = view["layers"][0]
    datasets["raw:A"]["columns"]["column:0"]["values"] = [1., 2., 3.]
    datasets["raw:A"]["columns"]["column:1"]["values"] = [8., 10., 12.]
    spec["scales"].append({"id": "scale:right", "dimension": "y", "transform": "log",
                           "domain": [1., 1000.], "unit": "K", "quantity": "temperature", "direction": "descending"})
    for scale in spec["scales"]:
        scale["domain_rule"] = {key: {"mode": "fixed", "value": value}
                                for key, value in zip(("minimum", "maximum"), scale["domain"], strict=True)}
    view["axes"].append({"id": "axis:right", "scale_id": "scale:right", "side": "right",
                         "label": "Temperature (K)", "visible": True, "label_visible": True,
                         "ticks": [1000., 100., 10., 1.], "style": {}})
    for axis in view["axes"]:
        axis["ticks_mode"] = "fixed"

    def layer(name, kind, *, xs, low, high, center=None, style):
        dataset_id = "raw:" + name
        source = deepcopy(datasets["raw:A"]["provenance"]["sources"][0])
        source.update(source_id=dataset_id, rows=list(range(2, 2 + len(xs))),
                      table_selection={**source["table_selection"], "data_end_row": 2 + len(xs)})
        columns = {"x": {"label": "Frequency", "unit": "Hz", "values": xs},
                   "low": {"label": "Low", "unit": "K", "values": low},
                   "high": {"label": "High", "unit": "K", "values": high}}
        if center is not None:
            columns["center"] = {"label": "Measured center", "unit": "K", "values": center}
        source["column_indices"] = {key: index for index, key in enumerate(columns)}
        datasets[dataset_id] = {"id": dataset_id, "columns": columns, "provenance": {"sources": [source], "transforms": []}}
        result = deepcopy(base)
        result.update(id="layer:" + name, dataset_id=dataset_id, y_scale="scale:right",
                      mappings={"x": "x", "y_low": "low", "y_high": "high", **({"y": "center"} if center is not None else {})},
                      mapping_semantics={"x": "frequency", "y": "temperature"},
                      marks=[{"id": "mark:" + name, "type": kind, "style": style}], label=name,
                      legend={"visible": True, "label": name}, z_order=len(view["layers"]))
        view["layers"].append(result)

    layer("Bounds", "band", xs=[6., 7., 8., 8.6, 9.2, 10.],
          low=[2., 2., None, 2., 2., 2.], high=[20.] * 6, style={"fill_color": "#802aa2", "fill_opacity": .8})
    layer("Errors", "errorbar", xs=[2.8, 5.2], low=[10., .1], high=[60., 10000.],
          center=[30., 300.], style={"line_color": "#139244", "cap_width_pt": 28.})
    spec["guides"][0].update(location="inside-best", layer_ids=[], order=[])
    spec["annotations"] = [{"id": "annotation:" + name, "space": "view", "view_id": view["id"],
                            "x": x, "y": y, "text": "X", "visible": True, "style": {"font_size_pt": 7}}
                           for name, x, y in (("band", .92, .24), ("gap", .78, .24),
                                              ("stem", .51, .45), ("cap", .318, 1/3),
                                              ("no_center_dot", .60, .826))]
    return spec, datasets


@pytest.mark.comprehensive
def test_native_uncertainty_legend_right_axis_and_text_use_drawn_shapes(tmp_path):
    import pymupdf

    spec, datasets = _fixture()
    selected = resolve(resolve_current_view(spec, datasets), datasets)
    assert selected["guides"][0]["location"] == "bottom-right"  # Top-right cuts the Band.
    pinned = deepcopy(spec)
    pinned["guides"][0]["location"] = "top-right"
    fixed = resolve(resolve_current_view(pinned, datasets), datasets)
    assert fixed["guides"][0]["location"] == "top-right"  # Explicit requests are not moved.
    assert fixed["datasets"] == selected["datasets"] == datasets

    compiler = ManagedVeuszCompiler()
    try:
        artifact = compiler.compile_ir(selected, tmp_path / "drawn")
        qa = artifact["publication_qa"]
        hits = {item["semantic_id"]: item.get("overlapping_mark_ids", []) for item in qa["soft"]
                if item["code"] == "text_data_collision"}
        assert qa["native_text_checked"] and qa["data_collision_checked"]
        assert hits == {"annotation:band": ["mark:Bounds"], "annotation:cap": ["mark:Errors"],
                        "annotation:stem": ["mark:Errors"]}
        vsz = Path(artifact["document"])
        with loaded_native_document(vsz) as native:
            prefix = mark_path("view:A", "layer:Errors", "mark:Errors")
            for path in (prefix, prefix + "_3"):
                assert native.resolveSettingPath(None, path + "/yAxis").get() == scale_name("scale:right")
            assert native.resolveSettingPath(None, prefix + "_3/yPos").get() == [.1]
            assert native.resolveSettingPath(None, prefix + "_3/yPos2").get() == [10000.]
        receipt = compiler.export_ir(selected, vsz, tmp_path / "exports")
        assert receipt["ready_to_use"]
        path, = (tmp_path / "exports").glob("*.pdf")
        with pymupdf.open(path) as pdf:
            shapes = pdf[0].get_drawings(extended=True)
            purple = pytest.approx(tuple(c / 255 for c in (128, 42, 162)), abs=1e-4)
            green = pytest.approx(tuple(c / 255 for c in (19, 146, 68)), abs=1e-4)
            bands = sorted([draw["rect"] for draw in shapes if draw.get("fill") == purple and draw["level"] == 1],
                           key=lambda rect: rect.x0)
            assert len(bands) == 2 and bands[0].x1 < bands[1].x0
            left, top, width, height = selected["layout"]["panels"][0]["plot_mm"]
            plot = [value * 72 / 25.4 for value in (left, top, left + width, top + height)]
            stems, caps = [], []
            for draw in shapes:
                if draw["type"] == "clip":
                    clip = draw["scissor"]
                if draw.get("color") != green or draw["level"] != 1:
                    continue  # The level-zero legend symbol is not data.
                assert list(clip) == pytest.approx(plot, abs=.1)
                extent = draw["rect"]
                if extent.width > 0 and clip.y0 <= extent.y0 <= clip.y1:
                    caps.append(extent.width)
                elif extent.height > 0:
                    stems.append([max(extent.y0, clip.y0), min(extent.y1, clip.y1)])
            assert len(stems) == len(caps) == 2  # The two off-window caps are not painted.
            assert caps == pytest.approx([28, 28], abs=.1)
            assert max(stems, key=lambda limits: limits[1] - limits[0]) == pytest.approx([plot[1], plot[3]], abs=.1)
    finally:
        compiler.close()


@pytest.mark.comprehensive
def test_native_line_only_key_avoids_visible_band_omitted_from_legend(tmp_path):
    spec, datasets = _fixture()
    spec["annotations"] = []
    spec["views"][0]["layers"][1]["legend"]["visible"] = False
    spec["views"][0]["layers"][2]["legend"]["visible"] = False
    # This thin band lies just below the old 1 mm generic inset's
    # predicted key, but across the real native text at the top-right.
    band = datasets["raw:Bounds"]["columns"]
    band["low"]["values"] = [1.60, 1.60, None, 1.60, 1.60, 1.60]
    band["high"]["values"] = [1.61] * 6
    auto = resolve(resolve_current_view(spec, datasets), datasets)
    guide = auto["guides"][0]
    assert guide["text_layout"] == "legend-metric-flow" and guide["location"] == "bottom-right"
    assert [entry["layer_id"] for entry in guide["entries"]] == ["layer:modulus"]
    spec["guides"][0]["location"] = "top-right"
    fixed = resolve(resolve_current_view(spec, datasets), datasets)
    compiler = ManagedVeuszCompiler()
    try:
        def collisions(ir, name):
            qa = compiler.compile_ir(ir, tmp_path / name)["publication_qa"]
            return [mark for issue in qa["soft"] if issue.get("semantic_id") == "guide:legend"
                    for mark in issue.get("overlapping_mark_ids", [])]
        assert collisions(auto, "auto") == []
        assert collisions(fixed, "fixed") == ["mark:Bounds"]
    finally:
        compiler.close()
