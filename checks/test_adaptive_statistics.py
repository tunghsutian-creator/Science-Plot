"""Measure adaptive bars and statistical overlays independently of intermediate labels."""

import json

import pymupdf
import pytest
from benchmarks.sciplot_bench.vector_ink import bounds, geometry, outer, rgb
from sciplot_core.current import color_review, figure, project, publication, service
from sciplot_core.current.statistical_binding import join
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.plot_grammar.mark_geometry import coordinates
from sciplot_core.rendering_contract.registry import contract_binding
from test_category_comparisons import joint, box
from test_paper_ink import build
from test_view_graph import synthetic

MM = 25.4 / 72


@pytest.fixture(scope="module")
def renderer():
    with Renderer() as worker:
        yield worker


def bars(root, n, size):
    table = root / "bars.csv"
    table.write_text("Sample,Value (MPa)\n" + "".join(f"{chr(65 + i)},{i + 4}\n" for i in range(n)))
    return dict(name="Bars", rule_id="categorical", source=str(table), x=0, y=1, panel_size=size)


@pytest.mark.parametrize(
    "size,n,expected",
    [
        ("36.5x55", 3, 2.40),
        ("60x55", 2, 7.055),
        ("60x55", 3, 5.5333),
        ("60x55", 4, 4.15),
        ("60x55", 8, 2.075),
        ("90x55", 8, 3.575),
        ("120x55", 2, 8.5),
    ],
)
def test_finished_bar_width(tmp_path, renderer, size, n, expected):
    fig = build(bars(tmp_path, n, size))
    mark = figure.summary(fig)["series"][0]["marks"][0]
    assert mark.get("width_policy") == "adaptive_v2"
    assert mark["rendered_width_mm"] == pytest.approx(expected, abs=0.001)
    publication.render(fig, tmp_path, False, renderer, svg=True)
    for ext in ("svg", "pdf"):
        with pymupdf.open(tmp_path / f"figure.{ext}") as doc:
            edges = [s for s in geometry(doc[0]) if s["type"] == "s" and len(s["items"]) == 13]
            assert len(edges) == n
            assert [(s["rect"].width + s["width"]) * MM for s in edges] == pytest.approx(
                [expected] * n, abs=0.01
            )


def test_legacy_width_and_adaptive_v1_are_distinct(tmp_path, monkeypatch):
    from sciplot_core.current import themes

    v4 = contract_binding("sciplot-house-style-v4")
    monkeypatch.setattr(themes, "active", lambda doc, cache: v4)
    fig = build(bars(tmp_path, 3, "120x55"))
    mark = fig["spec"]["views"][0]["layers"][0]["marks"][0]
    assert "width_policy" not in mark
    assert figure.summary(fig)["series"][0]["marks"][0]["rendered_width_mm"] == pytest.approx(2.7)
    mark["width_policy"] = "adaptive_v1"
    assert figure.summary(fig)["series"][0]["marks"][0]["rendered_width_mm"] == pytest.approx(
        2.7 * 101.5 / 72
    )


def independent(root, projection=None):
    defaults = synthetic(root)["shown"]
    binding = defaults["bindings"]["stats"]
    binding["boxes"] = {
        "A": box(4),
        "B": dict(mean=7, whisker_low=5, q1=6, median=7, q3=8, whisker_high=9),
    }
    return dict(
        name="Stats",
        panel_size="60x55",
        bindings={"stats": binding},
        views=[
            dict(
                id="main",
                rule_id="categorical",
                bindings=["stats"],
                projection=projection or dict(points=True),
            )
        ],
    )


@pytest.mark.parametrize("role", ["binding", "summary", "replicates"])
def test_invalid_joint_templates(tmp_path, role):
    req = independent(tmp_path)
    if role == "binding":
        req["bindings"]["stats"] = []
    else:
        req["bindings"]["stats"][role] = []
    for action in [lambda: join(req["bindings"]["stats"], {}), lambda: build(req)]:
        with pytest.raises(ValueError, match="JSON object") as err:
            action()
        template = json.loads(str(err.value).split("Example ")[-1])
        assert isinstance(template["summary"], dict) and isinstance(template["replicates"], dict)


@pytest.mark.parametrize("grouped", [False, True])
@pytest.mark.parametrize("points", [None, False, True])
def test_default_box_points(tmp_path, grouped, points, renderer):
    projection = dict(box=True, bar=False, errorbar=False)
    if grouped:
        req = joint(tmp_path)
        req["panel_size"] = "60x55"
        req["bindings"]["a"]["boxes"] = {
            "A": {"Air": box(4), "Water": box(5)},
            "B": {"Air": box(6), "Water": box(8)},
        }
        req["views"][0].update(marks="grouped_boxes", projection={})
    else:
        req = independent(tmp_path, projection)
    if points is not None:
        req["views"][0]["projection"]["points"] = points
    fig = build(req)
    ir = figure.compile_plot(fig)
    if grouped:
        # Water's upper whisker is at the right of the taller second group.
        assert ir["guides"][0]["location"] == "top-left"
    boxes = [l0 for l0 in ir["views"][0]["layers"] if l0.get("visible", True)]
    assert len(boxes) == (4 if grouped else 2)
    for layer in boxes:
        marks = {m["type"]: m["style"] for m in layer["marks"]}
        assert ("point" in marks) == (points is not False)
        assert "boxplot" in marks
        if points is not False:
            assert marks["point"]["marker_color"] == marks["boxplot"]["border_color"]
            assert marks["point"]["marker_color"] != marks["boxplot"]["fill_color"]
    result = renderer.paint(ir, tmp_path, False)
    with pymupdf.open(result["pdf"]) as pdf:
        paths = pdf[0].get_drawings()
        if grouped:
            (water,) = pdf[0].search_for("Water")
            caps = [
                p["rect"]
                for p in paths
                if p.get("width") == pytest.approx(0.75)
                and p["rect"].width > 3
                and not p["rect"].height
            ]
            highest = min(caps, key=lambda cap: cap.y0)
            assert (highest.x0 - water.x1) * MM > 1.1
        for layer in boxes:
            color = next(
                m["style"]["border_color"] for m in layer["marks"] if m["type"] == "boxplot"
            )
            same = paths_of_color(paths, color)
            boxes_for_color = [
                p
                for p in same
                if p["width"] == pytest.approx(0.75)
                and p["rect"].width > 4
                and p["rect"].height > 3
            ]
            assert boxes_for_color
            # Each fixture supplies one observation at each cap and at the median.
            # A grouped legend can contain another symbol of the same color.
            lines = [
                p["rect"]
                for p in same
                if p["width"] == pytest.approx(0.75) and p["rect"].width and not p["rect"].height
            ]
            assert len(lines) == 3 * len(boxes_for_color)
            slot = ir["layout"]["panels"][0]["plot_mm"][2] * layer.get("slot_width", 1) / (2 * MM)
            for line in lines:
                dots = [
                    d
                    for d in specimens(same)
                    if abs((d["rect"].y0 + d["rect"].y1) / 2 - line.y0) < 0.05
                    and abs(d["rect"].x0 + d["rect"].x1 - line.x0 - line.x1) < slot
                ]
                assert len(dots) == (0 if points is False else 1)
                for d in dots:
                    x = (d["rect"].x0 + d["rect"].x1) / 2
                    nearest = min(
                        boxes_for_color, key=lambda p: abs(p["rect"].x0 + p["rect"].x1 - 2 * x)
                    )
                    assert d["seqno"] > nearest["seqno"]
                    margin = (2.4 + 0.75) / 2
                    assert x < line.x0 - margin or x > line.x1 + margin


def paths_of_color(paths, color):
    rgb = tuple(c / 255 for c in bytes.fromhex(color[1:]))
    return [p for p in paths if p["color"] == pytest.approx(rgb, abs=0.001)]


def specimens(paths):
    return [
        p
        for p in paths
        if p["width"] == pytest.approx(0.5)
        and max(p["rect"].width, p["rect"].height) + p["width"] == pytest.approx(2.4, abs=0.02)
    ]


@pytest.mark.parametrize("mode", ["palette", "profiles", "condition"])
def test_same_group_ink_and_clearance(tmp_path, mode, renderer):
    req = joint(tmp_path) if mode == "condition" else independent(tmp_path)
    if mode == "condition":
        req["views"][0]["color_by"] = "condition"
    paper = {"palette": ["#1968A1", "#972744"]}
    if mode == "profiles":
        paper = {
            "samples": {
                "A": dict(label="A", marker="circle", color="#357240"),
                "B": dict(label="B", marker="square", color="#913213"),
            }
        }
    doc = project.new()
    [fig], _, _ = service.assemble(doc, dict(paper=paper), [req])
    ir = figure.compile_plot(fig)
    drawings = [layer for layer in ir["views"][0]["layers"] if layer.get("visible", True)]
    width = ir["layout"]["panels"][0]["plot_mm"][2]
    xscale = next(s for s in ir["scales"] if s["dimension"] == "x")
    unit = width / (xscale["domain"][1] - xscale["domain"][0])
    review = {
        entry["mark_id"]: entry["channels"] for entry in color_review.review(fig, doc)["colors"]
    }
    colors = {}
    for stats, raw in zip(drawings[::2], drawings[1::2], strict=True):
        assert stats["sample_id"] == raw["sample_id"]
        assert stats["palette_slot"] == raw["palette_slot"]
        bar, error = stats["marks"]
        dot = raw["marks"][0]["style"]
        source = dot["marker_color"]
        assert bar["style"]["border_color"] == source == error["style"]["line_color"]
        assert review[bar["id"]]["border_color"]["color"] == source
        assert review[error["id"]]["line_color"]["color"] == source
        assert review[raw["marks"][0]["id"]]["marker_color"]["color"] == source
        assert (
            dot.get("marker_fill_color", source) == source and bar["style"]["fill_color"] != source
        )
        if mode == "profiles":
            assert source == paper["samples"][stats["sample_id"]]["color"]
        key = stats.get("condition_name", stats["sample_id"])
        assert colors.setdefault(key, source) == source
        assert 2 * dot["marker_size_pt"] + dot["marker_line_width_pt"] == pytest.approx(2.4)
        center = coordinates(ir, stats)["x"][0]
        points = coordinates(ir, raw)
        assert min(abs(x - center) * unit for x in points["x"]) > (2.4 + 0.75) * MM / 2
        if mode == "condition":
            assert bar["width_data"] == pytest.approx(0.40 * stats["slot_width"])
        else:
            assert bar["width_data"] * unit == pytest.approx(7.055)
    assert len(set(colors.values())) == 2
    result = renderer.paint(ir, tmp_path, False)
    assert not [
        s
        for s in result["publication_qa"]["soft"]
        if "overlap" in s["code"] or "occlu" in s["code"]
    ]
    with pymupdf.open(result["pdf"]) as pdf:
        paths = pdf[0].get_drawings()
        for color in colors.values():
            same = paths_of_color(paths, color)
            bars = [p for p in same if len(p["items"]) == 13 and p["width"] == pytest.approx(0.75)]
            assert len(bars) == (2 if mode == "condition" else 1)
            assert len(specimens(same)) == 3 * len(bars)
    reopened = project.unpack(project.pack(doc)[0])[0]["figures"][0]
    assert figure.compile_plot(reopened) == ir


def test_bad_stats_via_study(tmp_path, study_home):
    from test_entrypoint_parity import study, stdio

    study(tmp_path, op="init")
    req = independent(tmp_path / "prepared")
    req["bindings"]["stats"]["summary"] = []
    req["bindings"]["stats"]["replicates"]["source"] = "prepared/raw.csv"
    payload = dict(kind="create", figures=[req])
    a = study(tmp_path, op="preflight", **payload)
    [b] = stdio(tmp_path, [("study_preflight", payload)])
    for result in (a, b):
        assert "JSON object" in str(result) and "replicates" in str(result)
        assert "AttributeError" not in str(result)


def test_horizontal_uses_category_height(tmp_path, renderer):
    req = independent(tmp_path)
    req["views"][0].update(orientation="horizontal_bars")
    fig = build(req)
    ir = figure.compile_plot(fig)
    plot = ir["layout"]["panels"][0]["plot_mm"]
    assert figure.summary(fig)["series"][0]["marks"][0]["rendered_width_mm"] == pytest.approx(
        0.17 * plot[3]
    )
    bar, raw = ir["views"][0]["layers"][:2]
    center = coordinates(ir, bar)["y"][0]
    points = coordinates(ir, raw)
    assert points["x"] == [3, 4, 5]
    assert min(abs(y - center) * plot[3] / 2 for y in points["y"]) > (2.4 + 0.75) * MM / 2
    result = renderer.paint(ir, tmp_path, False)
    with pymupdf.open(result["pdf"]) as pdf:
        edges = [p for p in pdf[0].get_drawings() if p["type"] == "s" and len(p["items"]) == 13]
        assert len(edges) == 2
        for group, edge in zip(ir["views"][0]["layers"][::2], edges, strict=True):
            dots = specimens(
                paths_of_color(pdf[0].get_drawings(), group["marks"][0]["style"]["border_color"])
            )
            center = (edge["rect"].y0 + edge["rect"].y1) / 2
            assert len(dots) == 3
            assert (
                min(abs((p["rect"].y0 + p["rect"].y1) / 2 - center) for p in dots)
                > (2.4 + 0.75) / 2
            )
        assert all(
            (p["rect"].height + p["width"]) * MM == pytest.approx(0.17 * plot[3], abs=0.01)
            for p in edges
        )


def test_linked_condition_swatch_is_the_edge_and_error(tmp_path):
    from test_ink_geometry import bars as grouped

    file, fig, styles, _ = grouped(tmp_path)
    doc, _ = project.read(file)
    review = {
        entry["mark_id"]: entry["channels"] for entry in color_review.review(fig, doc)["colors"]
    }
    ir = figure.compile_plot(fig)
    for layer, src in zip(ir["views"][0]["layers"], fig["sources"], strict=True):
        bar, error = layer["marks"]
        color = styles[src["sample_id"]]["conditions"][src["link"]["condition"]].lower()
        assert bar["style"]["border_color"] == color == error["style"]["line_color"]
        for mark, channel in [(bar, "border_color"), (error, "line_color")]:
            assert review[mark["id"]][channel] == dict(
                color=color, source="paper.samples.conditions"
            )
        assert bar["style"]["fill_color"] != color
        assert bar["width_policy"] == "adaptive_v2"


def test_cluster_points_opt_out(tmp_path):
    joint(tmp_path)
    boxes = {"A": {"Air": box(4), "Water": box(5)}, "B": {"Air": box(6), "Water": box(8)}}
    req = dict(
        source=str(tmp_path / "raw.csv"),
        name="Stats",
        x=0,
        y=3,
        condition=1,
        marks="grouped_boxes",
        boxes=boxes,
        rule_id="categorical",
    )
    for choice in (None, False):
        if choice is not None:
            req["projection"] = dict(points=choice)
        ir = figure.compile_plot(build(req))
        for layer in ir["views"][0]["layers"]:
            types = {m["type"]: m["style"] for m in layer["marks"]}
            assert ("point" in types) == (choice is None)
            if choice is None:
                assert types["point"]["marker_color"] == types["boxplot"]["border_color"]


@pytest.mark.parametrize("overlay", [None, True, False])
def test_bar_projection_and_source_workbook(tmp_path, renderer, overlay):
    from openpyxl import load_workbook
    from sciplot_core.study import source_data

    req = independent(tmp_path)
    view = req["views"][0]
    if overlay is None:
        del view["projection"]
    else:
        view["projection"] = dict(bar=True, errorbar=True, points=overlay)
    fig = build(req)
    ir = figure.compile_plot(fig)
    visible = [
        m["type"]
        for layer in ir["views"][0]["layers"]
        if layer.get("visible", True)
        for m in layer["marks"]
    ]
    assert visible == (["bar", "errorbar", "point"] if overlay else ["bar", "errorbar"]) * 2
    publication.render(fig, tmp_path, False, renderer, svg=True)
    for ext in ("pdf", "svg"):
        with pymupdf.open(tmp_path / f"figure.{ext}") as doc:
            assert len(specimens(geometry(doc[0]))) == (6 if overlay else 0)
    path = tmp_path / "Source Data.xlsx"
    source_data.write(path, source_data.sheets({"Stats": fig}, {"Stats": "Stats"}))
    book = load_workbook(path, read_only=True)
    try:
        assert list(book["Stats"].values)[1:] == [("A", "B"), (3, 5), (4, 7), (5, 9)]
    finally:
        book.close()


def dense_boxes(root, *, count=200):
    from statistics import mean, stdev

    req = independent(root, {"box": True})
    stats = req["bindings"]["stats"]
    samples = ["A", "B", "C", "D"]
    stats["order"] = samples
    # A group includes repeated heights and two extreme values, in acquisition order.
    values = [1.0, 9.0] + [4.0 + (13 * i % 21) / 10 for i in range(count - 2)]
    (root / "raw.csv").write_text(
        "Sample,ID,Value (MPa)\n"
        + "".join(f"{s},{s}{i},{v}\n" for s in samples for i, v in enumerate(values))
    )
    (root / "wide.csv").write_text(
        "Sample,Mean (MPa),SD (MPa),n\n"
        + "".join(f"{s},{mean(values)},{stdev(values)},{count}\n" for s in samples)
    )
    stats["boxes"] = {
        s: dict(mean=mean(values), whisker_low=1, q1=4.5, median=5, q3=5.5, whisker_high=9)
        for s in samples
    }
    return req, values


def test_dense_box_points_remain_in_slot_and_keep_every_measurement(tmp_path, renderer):
    from sciplot_core.current import public_data

    req, values = dense_boxes(tmp_path)
    req["samples"] = {
        s: dict(marker=m)
        for s, m in zip("ABCD", ["circle", "square", "diamond", "triangle"], strict=True)
    }
    fig = build(req)
    ir = figure.compile_plot(fig)
    visible = [layer for layer in ir["views"][0]["layers"] if layer.get("visible", True)]
    assert len(visible) == 4
    for i, layer in enumerate(visible, 1):
        box, point = layer["marks"]
        style = point["style"]
        assert 0 < style["marker_opacity"] <= 0.45
        assert style["marker_color"] == box["style"]["border_color"]
        assert style["marker_line_width_pt"] == 0.25
        assert 1.3 <= 2 * style["marker_size_pt"] + style["marker_line_width_pt"] <= 1.6
        data = coordinates(ir, layer)
        assert data == coordinates(ir, layer) and data["y"] == values
        assert ir["datasets"][layer["dataset_id"]]["columns"]["x"]["values"] == [i] * len(values)
        assert i - 0.46 < min(data["x"]) < i - 0.25 and i + 0.25 < max(data["x"]) < i + 0.46
    assert list(public_data.sheet(fig).rows())[2:] == [[v] * 4 for v in values]
    publication.render(fig, tmp_path, False, renderer, svg=True)
    for ext in ("pdf", "svg"):
        with pymupdf.open(tmp_path / f"figure.{ext}") as doc:
            paths = geometry(doc[0], specimen_pen=0.25)
            frame = bounds(paths)
            slot = frame.width / 4
            for i, layer in enumerate(visible):
                color = layer["marks"][0]["style"]["border_color"]
                diameter = 2 * layer["marks"][1]["style"]["marker_size_pt"] + 0.25
                # Qt expands translucent PDF pens to filled outlines. Count
                # only the outer path there, not the second, smaller fill.
                if ext == "pdf":
                    points = [
                        p
                        for p in paths
                        if rgb(p["fill"]) == color
                        and 0 < p["fill_opacity"] < 1
                        and outer(p) > diameter - 0.05
                    ]
                else:
                    points = [
                        p
                        for p in paths
                        if rgb(p["color"]) == color
                        and p["width"] == pytest.approx(0.25, abs=0.01)
                        and outer(p) == pytest.approx(diameter, abs=0.02)
                    ]
                assert len(points) == len(values)
                for p in points:
                    opacity = p["fill_opacity"] if ext == "pdf" else p["stroke_opacity"]
                    assert opacity == pytest.approx(0.34, abs=0.005)
                    half = (p["width"] or 0) / 2
                    assert frame.x0 + i * slot < p["rect"].x0 - half
                    assert p["rect"].x1 + half < frame.x0 + (i + 1) * slot


def test_explicit_dense_dodge_is_respected(tmp_path):
    req, _ = dense_boxes(tmp_path, count=96)
    req["views"][0]["projection"]["point_dodge"] = "none"
    ir = figure.compile_plot(build(req))
    for i, layer in enumerate(ir["views"][0]["layers"][1::2], 1):
        assert coordinates(ir, layer)["x"] == [i] * 96


def test_dense_linked_boxes_keep_swatch_and_opacity_on_reopen(tmp_path):
    from test_paper_study import PROFILES, study, table

    raw = "Sample,Statistic,Flexural modulus (GPa)\n"
    for sid in PROFILES:
        raw += "".join(
            f"{sid},{k},{v}\n"
            for k, v in [
                ("whisker_low", 1),
                ("q1", 1.5),
                ("median", 2),
                ("q3", 2.5),
                ("whisker_high", 3),
                ("mean", 2),
            ]
        )
        raw += "".join(f"{sid},value,{1 + i / 32}\n" for i in range(65))
    req = study(
        tmp_path,
        dict(beam=table(tmp_path / "linked.csv", raw)),
        [dict(name="Box", rule_id="flexural_modulus", table="beam")],
    )
    service.create(req)
    doc, _ = project.read(req["project_file"])
    ir = figure.compile_plot(doc["figures"][0])
    for layer in ir["views"][0]["layers"]:
        point, box = layer["marks"]
        assert layer.get("point_dodge") == "beeswarm"
        assert point["style"]["marker_color"] == box["style"]["border_color"]
        assert 0 < point["style"]["marker_opacity"] <= 0.45


def test_specimens_clear_narrow_bar_edges_and_retain_group_ink(tmp_path, renderer):
    req = joint(tmp_path)
    req["panel_size"] = "55x55"
    [fig], _, _ = service.assemble(project.new(), {}, [req])
    ir = figure.compile_plot(fig)
    unit = ir["layout"]["panels"][0]["plot_mm"][2] / 2
    layers = ir["views"][0]["layers"]
    for stats, raw in zip(layers[::2], layers[1::2], strict=True):
        bar = stats["marks"][0]
        center = coordinates(ir, stats)["x"][0]
        dots = coordinates(ir, raw)
        assert len(dots["x"]) == 3
        for x in dots["x"]:
            assert abs(abs(x - center) - bar["width_data"] / 2) * unit > 1.2 * MM
    publication.render(fig, tmp_path, False, renderer, svg=True)
    for ext in ("pdf", "svg"):
        with pymupdf.open(tmp_path / f"figure.{ext}") as doc:
            paths = doc[0].get_drawings()
            assert len(specimens(paths)) == 12
            assert (
                len(
                    [
                        p
                        for p in paths
                        if p["color"] == (1, 1, 1)
                        and 1.8 < p["rect"].width < 2.0
                        and p["width"] > 0.5
                    ]
                )
                == 12
            )


@pytest.mark.parametrize("lo,hi,small", [(3, 6, False), (3.999, 6, True), (3, 4.001, True)])
def test_range_point_opens_only_if_either_cap_would_be_hidden(tmp_path, lo, hi, small):
    from test_current_contracts import compile_table

    fig = compile_table(
        tmp_path,
        "categorical",
        f"Sample,Strength (MPa),Low (MPa),High (MPa)\nA,4,{lo},{hi}\nB,9,8,10",
        x=0,
        y=1,
        low=2,
        high=3,
        marks="point",
    )
    ir = figure.compile_plot(fig)
    layer = ir["views"][0]["layers"][0]
    dot, cap = layer["marks"]
    assert cap["type"] == "errorbar"
    assert (dot["style"].get("marker_fill_color") == "#ffffff") is small
    assert (dot["style"]["marker_size_pt"] < 1.525) is small
    assert coordinates(ir, layer)["y_high"] == [hi, 10]
