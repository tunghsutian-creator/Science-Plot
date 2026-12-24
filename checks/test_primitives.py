"""Free geometry is native, input-bound and independent of chart names."""

from copy import deepcopy
import pytest
from sciplot_core.current import publication, project, figure, service
from sciplot_core.plot_grammar.vertices import paths
from test_view_graph import make, render


def geometry(root):
    rows = {
        "ref": "0,0,a,0\n3,2,a,0",
        "area": "0,0,a,0\n4,0,a,0\n4,4,a,0\n0,4,a,0\n1,1,a,1\n2,1,a,1\n2,2,a,1\n1,2,a,1\n5,1,b,0\n6,1,b,0\n5,2,b,0",
        "arrows": "0,5,4,6\n5,5,7,6",
        "labels": "2,7,left,0\n6,7,right,0",
    }
    b = {}
    layers = []
    for key, data in rows.items():
        file = root / (key + ".csv")
        file.write_text("X,Y,A,B\n" + data + "\n")
        b[key] = dict(source=str(file))
        opts = dict(binding_id=key, mappings=dict(x=0, y=1), marks=["point"])
        if key == "area":
            opts.update(
                marks=[dict(type="polygon", style=dict(fill_opacity=0.45))],
                mappings=dict(x=0, y=1, group_id=2, ring_id=3),
            )
            b[key].update(derived=dict(inputs=["ref"], method="boundary", params={}))
        if key == "arrows":
            opts.update(
                mappings=dict(x0=0, y0=1, x1=2, y1=3), marks=[dict(type="segment", arrow="both")]
            )
        if key == "labels":
            opts.update(mappings=dict(x=0, y=1, text=2), marks=["text"])
        if key == "ref":
            opts.update(visible=False)
        layers.append(opts)
    return dict(
        name="Fig1a",
        bindings=b,
        panel_size="120x85",
        views=[dict(id="plot", layers=layers, limits=dict(x=[-1, 8], y=[-1, 8]))],
    )


def test_polygon_contract(tmp_path):
    from sciplot_core.current.color_review import review
    from sciplot_core.rendering_contract import contract_value, resolved_style_defaults
    from sciplot_core.plot_grammar.ir import validate_ir

    req = geometry(tmp_path)
    doc, fig = make(req)
    ir = figure.compile_plot(fig)
    style = ir["views"][0]["layers"][1]["marks"][0]["style"]
    assert style["fill_opacity"] == contract_value("fill.maximum_opacity") == 0.45
    assert style["border_color"] == style["fill_color"] == "#222222"
    assert review(fig, doc)["colors"][0]["channels"]["fill_color"]["source"] == "palette.colors"
    for i, color in enumerate(contract_value("palette.colors")):
        projected = resolved_style_defaults("polygon", i)
        assert projected["border_color"] == projected["fill_color"] == color
        assert projected["fill_opacity"] == contract_value("fill.opacity") == 0.34
    style["fill_opacity"] = 0.4501
    with pytest.raises(ValueError, match="document contract"):
        validate_ir(ir)
    # An explicit bar tint must never reach a polygon of the same sample.
    req["samples"] = {"S": dict(color="#2A9D8F", bar_fill="#ffffff")}
    req["bindings"]["area"]["sample_id"] = "S"
    doc, fig = make(req)
    channels = review(fig, doc)["colors"][0]["channels"]
    assert (
        channels["fill_color"]
        == channels["border_color"]
        == dict(color="#2a9d8f", source="figure.samples")
    )


@pytest.mark.parametrize("value", [0.4501, 0.8, -0.1, True])
def test_polygon_opacity_limit(tmp_path, value):
    req = geometry(tmp_path)
    req["views"][0]["layers"][1]["marks"][0]["style"]["fill_opacity"] = value
    with pytest.raises(ValueError, match=r"fill.maximum_opacity .*0\.45"):
        make(req)


def test_vertices(tmp_path):
    doc, fig = make(geometry(tmp_path))
    ir = figure.compile_plot(fig)
    assert {m["type"] for v in ir["views"] for layer in v["layers"] for m in layer["marks"]} == {
        "point",
        "polygon",
        "segment",
        "text",
    }
    with publication.worker() as worker:
        report, svg, pdf = render(fig, worker)
    assert report["scientific_audit"] == "passed" and b"data-mark" in svg
    assert b'data-group="0"' in svg and b'data-group="1"' in svg and b'data-ring="1"' in svg
    assert b"left" in svg and b"right" in svg and pdf.startswith(b"%PDF")
    target = tmp_path / "Paper.sciplot"
    project.save(target, doc)
    old = deepcopy(fig)
    ref = tmp_path / "ref.csv"
    ref.write_text("X,Y,A,B\n0,0,a,0\n3,1,a,0\n")
    with pytest.raises(ValueError, match="Stale"):
        service.replace_measurements(fig, doc, dict(bindings={"ref": {"source": str(ref)}}), {})
    assert fig == old
    for path in tmp_path.glob("*.csv"):
        path.unlink()
    assert figure.compile_plot(project.read(target)[0]["figures"][0]) == ir


def test_topology(tmp_path):
    for vertices in [[(0, 0), (1, 1), (2, 2)], [(0, 0), (3, 3), (0, 3), (2, 0)]]:
        with pytest.raises(ValueError):
            list(paths(dict(x=[p[0] for p in vertices], y=[p[1] for p in vertices]), True))
    req = geometry(tmp_path)
    req["bindings"]["area"]["derived"]["inputs"] = ["area"]
    with pytest.raises(ValueError, match="Cyclic"):
        make(req)


def test_source_checks_reject_mutation(tmp_path):
    req = geometry(tmp_path)
    _, fig = make(req)
    changed = deepcopy(fig)
    changed["datasets"]["area"]["columns"]["x"]["values"][0] = 1
    with pytest.raises(ValueError, match="Stale"):
        figure.compile_plot(changed)
    changed = deepcopy(fig)
    changed["spec"]["views"][-1]["layers"][-1]["marks"][-1]["labels"][0] = "other"
    with pytest.raises(ValueError, match="Text differs"):
        figure.compile_plot(changed)
    req["views"][-1]["layers"][2]["marks"][0]["head_length_mm"] = 100
    from sciplot_core.plot_backends.figure_plan import drawing_plan

    with pytest.raises(ValueError, match="Arrow"):
        drawing_plan(figure.compile_plot(make(req)[1]))


def test_text_instances_have_distinct_targets(tmp_path):
    req = geometry(tmp_path)
    (tmp_path / "labels.csv").write_text("X,Y,A,B\n2,7,left,0\n2,7,right,0\n")
    _, fig = make(req)
    with publication.worker() as worker:
        report, svg, _ = render(fig, worker)
    assert b":row:0" in svg and b":row:1" in svg
    assert not any(w["code"] == "text_data_collision" for w in report["warnings"])
    issue = next(w for w in report["warnings"] if w["code"] == "text_collision")
    assert issue["semantic_id"] != issue["other_id"]
