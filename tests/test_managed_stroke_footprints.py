"""Native text QA consumes polygon fills, their real edges and drawn line runs."""
from copy import deepcopy
from pathlib import Path

import pytest

from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
from sciplot_core.plot_grammar.current_view import resolve_current_view
from sciplot_core.plot_grammar.domain_values import CURRENT_VIEW_V2
from sciplot_core.rendering_contract.registry import writer_binding
from test_figure_grammar import example, resolve


def _fixture():
    spec, datasets = example()
    spec.update(domain_semantics=CURRENT_VIEW_V2, rendering_contract=writer_binding())
    spec["layout"].update(width_mm=120, height_mm=79)
    view = spec["views"][0]
    view["panel_label"] = None
    base = view["layers"][0]
    base["marks"] = [{"id": "mark:stroke", "type": "line", "style": {"line_color": "#167744"},
                      "interpolation": {"method": "pchip", "subdivisions": 2, "purpose": "display",
                                        "boundary": "preserve_gaps"}}]
    for scale in spec["scales"]:
        scale["domain_rule"] = {key: {"mode": "fixed", "value": value}
                                for key, value in zip(("minimum", "maximum"), scale["domain"], strict=True)}
    for axis in view["axes"]:
        axis["ticks_mode"] = "fixed"

    def values(identity, x, y):
        data = deepcopy(datasets["raw:A"])
        data["id"] = identity
        data["columns"]["column:0"]["values"] = x
        data["columns"]["column:1"]["values"] = y
        source = data["provenance"]["sources"][0]
        source.update(source_id=identity, rows=list(range(2, 2 + len(x))),
                      table_selection={**source["table_selection"], "data_end_row": 2 + len(x)})
        datasets[identity] = data

    values("raw:A", [1., 4., 5., 6., 9.], [10., 10., None, 10., 10.])
    for name, x, y, w, style in (
        ("fill", [8., 9.4], [16., 19.9], 1.6, {"fill_color": "#80329b"}),
        ("outline", [3.3], [17.], 1.6, {"fill_opacity": 0., "border_width_pt": .8, "border_color": "#3065bb",
                                        "baseline_border_visible": False}),
    ):
        identifier = "raw:" + name
        values(identifier, x, y)
        layer = deepcopy(base)
        layer.update(id="layer:" + name, dataset_id=identifier, z_order=len(view["layers"]),
                     marks=[{"id": "mark:" + name, "type": "bar", "baseline": 5., "width_data": w, "style": style}],
                     legend={"visible": False, "label": name})
        view["layers"].append(layer)

    spec["guides"][0]["location"] = "inside-best"  # Filled bars are omitted from the key but not from the drawing.
    spec["annotations"] = [{"id": "annotation:" + name, "space": "view", "view_id": view["id"],
                            "x": x, "y": y, "text": "X", "visible": True, "style": {"font_size_pt": 7}}
                           for name, x, y in (("line", .19, .51), ("gap", .49, .51), ("body", .77, .38),
                                              ("below_baseline", .77, .90), ("missing_border", .30, .76),
                                              ("shown_border", .30, .16), ("empty_outline_interior", .30, .36))]
    return spec, datasets


@pytest.mark.comprehensive
def test_native_strokes_fill_and_baseline_cover_only_their_actual_marks(tmp_path):
    import pymupdf

    spec, data = _fixture()
    ir = resolve(resolve_current_view(spec, data), data)
    assert ir["datasets"] == data
    assert ir["display_curves"]["mark:stroke"]["curve"]["x"] == [1., 2.5, 4., 5., 6., 7.5, 9.]
    assert ir["display_curves"]["mark:stroke"]["curve"]["y"] == [10., 10., 10., None, 10., 10., 10.]
    guide = ir["guides"][0]
    assert guide["location"] == "bottom-right"
    assert [entry["layer_id"] for entry in guide["entries"]] == ["layer:modulus"]
    pinned = deepcopy(spec)
    pinned["guides"][0]["location"] = "top-right"
    fixed = resolve(resolve_current_view(pinned, data), data)
    assert fixed["guides"][0]["location"] == "top-right"

    compiler = ManagedVeuszCompiler()
    try:
        artifact = compiler.compile_ir(ir, tmp_path / "main")
        qa = artifact["publication_qa"]
        hits = {issue["semantic_id"]: issue.get("overlapping_mark_ids") for issue in qa["soft"]
                if issue["code"] == "text_data_collision"}
        assert qa["native_text_checked"] and qa["data_collision_checked"]
        assert hits == {"annotation:line": ["mark:stroke"], "annotation:body": ["mark:fill"],
                        "annotation:shown_border": ["mark:outline"]}
        fixed_qa = compiler.compile_ir(fixed, tmp_path / "fixed")["publication_qa"]
        assert {tuple(issue["overlapping_mark_ids"]) for issue in fixed_qa["soft"]
                if issue["code"] == "text_data_collision" and issue["semantic_id"] == "guide:legend"} == {("mark:fill",)}
        assert compiler.export_ir(ir, Path(artifact["document"]), tmp_path / "export")["ready_to_use"]
        labels = {item["semantic_id"]: item["bounds_mm"] for item in qa["observations"] if item["role"] == "annotation"}

        def label_rect(name):
            x, y, w, h = labels["annotation:" + name]
            return [value * 72 / 25.4 for value in (x, y, x + w, y + h)]

        path, = (tmp_path / "export").glob("*.pdf")
        with pymupdf.open(path) as doc:
            shapes = doc[0].get_drawings(extended=True)
            chart = [item for item in shapes if item["level"] == 1]
            purple = pytest.approx(tuple(c / 255 for c in (128, 50, 155)), abs=1e-4)
            green = pytest.approx(tuple(c / 255 for c in (22, 119, 68)), abs=1e-4)
            blue = pytest.approx(tuple(c / 255 for c in (48, 101, 187)), abs=1e-4)
            fill = [item["rect"] for item in chart if item.get("fill") == purple]
            strokes = [item["rect"] for item in chart if (item.get("color") == green or item.get("fill") == green)
                       and item["rect"].width > 20]  # Exclude the short key symbol.
            borders = [item["rect"] for item in chart if item.get("color") == blue]
            assert len(fill) == len(strokes) == 2
            assert len(borders) == 3  # The native border omits baseline by contract.
            _, py, _, height = ir["layout"]["panels"][0]["plot_mm"]
            assert [bar.y1 for bar in fill] == pytest.approx([(py + .75 * height) * 72 / 25.4] * 2, abs=.1)
            x0, y0, x1, y1 = label_rect("body")
            assert any(bar.x0 < x0 < x1 < bar.x1 and bar.y0 < y0 < y1 < bar.y1 for bar in fill)
            x0, y0, x1, y1 = label_rect("line")
            assert any(stroke.x0 < x0 < x1 < stroke.x1 and y0 < (stroke.y0 + stroke.y1) / 2 < y1 for stroke in strokes)
    finally:
        compiler.close()


@pytest.mark.comprehensive
@pytest.mark.parametrize("case", ["width-only", "graph-edge-bleed", "dotted-unsupported"])
def test_native_xy_stroke_width_and_clipping_without_guessing_dash_phase(tmp_path, case):
    import pymupdf

    spec, data = _fixture()
    spec["views"][0]["layers"] = spec["views"][0]["layers"][:1]
    spec["guides"] = []
    mark = spec["views"][0]["layers"][0]["marks"][0]
    annotation = spec["annotations"][0]
    if case == "width-only":
        mark["style"]["line_width_pt"] = 6.
        positions = [(.19, .522, 2.), (.19, .575, 2.)]
    elif case == "graph-edge-bleed":
        data["raw:A"]["columns"]["column:1"]["values"][-2:] = [20.015, 20.015]
        positions = [(.77, .001, 1.5), (.77, .045, 1.5)]
    else:
        mark["style"].update(line_width_pt=4., line_style="dotted")
        positions = [(.11 + i * .012, .50, 1.5) for i in range(16)]
    spec["annotations"] = [{**annotation, "id": f"annotation:{idx}", "x": x, "y": y,
                            "style": {"font_size_pt": font}}
                           for idx, (x, y, font) in enumerate(positions)]
    ir = resolve(resolve_current_view(spec, data), data)
    compiler = ManagedVeuszCompiler()
    try:
        artifact = compiler.compile_ir(ir, tmp_path / "native")
        qa = artifact["publication_qa"]
        collisions = {item["semantic_id"]: item["overlapping_mark_ids"] for item in qa["soft"]
                      if item["code"] == "text_data_collision"}
        dotted = case == "dotted-unsupported"
        assert collisions == ({} if dotted else {"annotation:0": ["mark:stroke"]})
        assert any("Dashed and dotted" in note for note in qa["limitations"]) == dotted

        compiler.export_ir(ir, Path(artifact["document"]), tmp_path / "export", formats=("pdf",))
        path, = (tmp_path / "export").glob("*.pdf")
        px, py, pw, ph = ir["layout"]["panels"][0]["plot_mm"]
        plot = pymupdf.Rect(*(v * 72 / 25.4 for v in (px, py, px + pw, py + ph)))
        ink = {}
        with pymupdf.open(path) as doc:
            for item in qa["observations"]:
                if item["role"] != "annotation":
                    continue
                x, y, w, h = item["bounds_mm"]
                rect = pymupdf.Rect(*(v * 72 / 25.4 for v in (x, y, x + w, y + h))) & plot
                pixels = doc[0].get_pixmap(dpi=600, clip=rect, alpha=False).samples
                ink[item["semantic_id"]] = sum(g > r + 15 and g > b + 15 for r, g, b in
                    zip(pixels[::3], pixels[1::3], pixels[2::3], strict=True))
                if item["semantic_id"] == "annotation:0":
                    if case == "width-only":
                        assert not rect.y0 <= (py + ph / 2) * 72 / 25.4 <= rect.y1
                    elif case == "graph-edge-bleed":
                        assert (py + (1 - 20.015 / 20.) * ph) * 72 / 25.4 < plot.y0
        if dotted:
            assert min(ink.values()) == 0 < max(ink.values())  # Actual dash phase matters.
        else:
            assert ink["annotation:0"] > 0 == ink["annotation:1"]
    finally:
        compiler.close()


@pytest.mark.comprehensive
@pytest.mark.parametrize("with_line", [False, True])
def test_native_annotation_qa_counts_only_drawn_marker_anchors(tmp_path, with_line):
    import pymupdf

    spec, data = _fixture()
    view = spec["views"][0]
    view["layers"] = view["layers"][:1]
    base = view["layers"][0]
    point = {"id": "mark:point", "type": "point", "style": {
        "marker": "circle", "marker_color": "#167744", "marker_size_pt": 3., "marker_thin_factor": 2}}
    if with_line:
        base["marks"][0]["style"]["line_opacity"] = 0.
    else:
        base["marks"] = []
    base["marks"].append(point)
    hidden = deepcopy(base)
    hidden.update(id="layer:hidden", z_order=1, marks=[{**point, "id": "mark:hidden",
                  "style": {**point["style"], "marker_thin_factor": 1, "marker_opacity": 0.}}])
    view["layers"].append(hidden)
    spec["guides"] = []
    template = spec["annotations"][0]
    spec["annotations"] = [{**template, "id": f"annotation:{name}", "x": x / 10, "y": .5,
                            "style": {"font_size_pt": 7., "align_h": "center", "align_v": "center"}}
                           for name, x in (("first", 1), ("thinned_first", 4), ("restart", 6), ("thinned_restart", 9))]
    ir = resolve(resolve_current_view(spec, data), data)
    assert ir["datasets"] == data
    compiler = ManagedVeuszCompiler()
    try:
        artifact = compiler.compile_ir(ir, tmp_path / "native")
        qa = artifact["publication_qa"]
        collisions = {item["semantic_id"]: item["overlapping_point_count"] for item in qa["soft"]
                      if item["code"] == "text_data_collision"}
        compiler.export_ir(ir, Path(artifact["document"]), tmp_path / "export", formats=("pdf",))
        path, = (tmp_path / "export").glob("*.pdf")
        painted = set()
        with pymupdf.open(path) as doc:
            for item in qa["observations"]:
                if item["role"] != "annotation":
                    continue
                x, y, w, h = item["bounds_mm"]
                rect = pymupdf.Rect(*(v * 72 / 25.4 for v in (x, y, x + w, y + h)))
                pixels = doc[0].get_pixmap(dpi=600, clip=rect, alpha=False).samples
                if any(g > r + 15 and g > b + 15 for r, g, b in zip(pixels[::3], pixels[1::3], pixels[2::3], strict=True)):
                    painted.add(item["semantic_id"])
        expected = {"annotation:first", "annotation:restart"}
        assert painted == expected
        assert collisions == dict.fromkeys(expected, 1)
    finally:
        compiler.close()
