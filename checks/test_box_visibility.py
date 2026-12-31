"""Verify the box, measured rows and final ink independently at publication size."""

from statistics import mean, quantiles, stdev

import pymupdf
import pytest

from benchmarks.sciplot_bench.vector_ink import MM, bounds, geometry, outer, rgb
from sciplot_core.current import figure, public_data
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_grammar.mark_geometry import coordinates
from sciplot_core.plot_layout.beeswarm import diameter_mm
from test_adaptive_statistics import independent
from test_paper_ink import build, render


def unequal_boxes(root, count=350):
    req = independent(root, dict(box=True))
    binding = req["bindings"]["stats"]
    binding.update(quantity="Cell diameter", unit="µm")
    req["samples"] = {
        "A": dict(marker="circle", color="#20385b"),
        "B": dict(marker="diamond", color="#a63a54"),
    }
    groups = {
        "A": [110 + 50 * i / 11 for i in range(12)],
        "B": [6 + 6 * i / (count - 1) for i in range(count)],
    }
    # Order deliberately differs from the physical order used for packing.
    groups["B"] = groups["B"][::2] + groups["B"][1::2][::-1]
    (root / "raw.csv").write_text(
        "Sample,ID,Value (µm)\n"
        + "".join(f"{s},{s}{i},{v}\n" for s, vs in groups.items() for i, v in enumerate(vs))
    )
    (root / "wide.csv").write_text(
        "Sample,Mean (µm),SD (µm),n\n"
        + "".join(f"{s},{mean(vs)},{stdev(vs)},{len(vs)}\n" for s, vs in groups.items())
    )
    for key, vs in groups.items():
        q1, mid, q3 = quantiles(vs, method="inclusive")
        binding["boxes"][key] = dict(
            mean=mean(vs), whisker_low=min(vs), q1=q1, median=mid, q3=q3, whisker_high=max(vs)
        )
    return req, groups


@pytest.mark.parametrize("count", [12, 31, 350])
def test_flat_group_keeps_a_clear_center_and_original_rows(tmp_path, count):
    req, values = unequal_boxes(tmp_path, count)
    fig = build(req)
    ir = figure.compile_plot(fig)
    slot = ir["layout"]["panels"][0]["plot_mm"][2] / 2
    layers = [item for item in ir["views"][0]["layers"] if item.get("visible", True)]
    for i, layer in enumerate(layers, 1):
        data = coordinates(ir, layer)
        assert data == coordinates(ir, layer)
        assert data["y"] == values[layer["sample_id"]]
        assert ir["datasets"][layer["dataset_id"]]["columns"]["x"]["values"] == [i] * len(data["y"])
    assert [v[1] for v in list(public_data.sheet(fig).rows())[2:]] == values["B"]
    box, point = layers[1]["marks"]
    assert box["summary"] == req["bindings"]["stats"]["boxes"]["B"]
    style = point["style"]
    diameter = style["marker_size_pt"] * 2 + style["marker_line_width_pt"]
    if count == 12:
        assert diameter == 2.4
    else:
        assert layers[1]["box_point_layout"] == "adaptive"
        assert style["marker_line_width_pt"] == 0.25
        assert 1.3 <= diameter <= 1.6
    sparse = layers[0]["marks"][-1]["style"]
    assert sparse["marker_size_pt"] * 2 + sparse["marker_line_width_pt"] == pytest.approx(2.4)
    assert box["style"]["border_width_pt"] == pytest.approx(0.75)
    half = (box["width_data"] * slot + box["style"]["border_width_pt"] * MM) / 2
    radius = (diameter_mm(point["style"]) - 0.15) / 2
    offsets = [(x - 2) * slot for x in coordinates(ir, layers[1])["x"]]
    assert min(offsets) < 0 < max(offsets)
    if count == 350:
        # A saturated side lane must not encode rank as a diagonal streak.
        for sign in (-1, 1):
            ranked = [x for _, x in sorted(zip(values["B"], offsets, strict=True)) if sign * x > 0]
            assert any(a < b > c for a, b, c in zip(ranked, ranked[1:], ranked[2:], strict=False))
    assert all(half + 0.1 <= abs(d) - radius and abs(d) + radius < slot / 2 for d in offsets)


def test_final_box_ink_clear_of_all_350_diamonds(tmp_path):
    req, _ = unequal_boxes(tmp_path)
    fig = build(req)
    render(fig, tmp_path)
    lo, hi = fig["spec"]["scales"][1]["domain"]
    for ext in ("pdf", "svg"):
        with pymupdf.open(tmp_path / f"figure.{ext}") as doc:
            page = doc[0]
            assert [page.rect.width * MM, page.rect.height * MM] == pytest.approx(
                [60, 55], abs=0.02
            )
            paths = geometry(page, specimen_pen=0.25)
            frame = bounds(paths)
            cx = frame.x0 + frame.width * 0.75
            lines = [
                p
                for p in paths
                if p["width"] == pytest.approx(0.75, abs=0.01)
                and abs((p["rect"].x0 + p["rect"].x1) / 2 - cx) < 0.08
            ]
            [box] = [p for p in lines if p["rect"].width > 1 and p["rect"].height > 0.1]
            caps = sorted(
                (p for p in lines if p["rect"].width > 1 and p["rect"].height < 0.01),
                key=lambda p: p["rect"].y0,
            )
            top, middle, bottom = caps
            assert len([p for p in lines if p["rect"].width < 0.01 and p["rect"].height > 0.1]) == 2
            y = [
                bottom["rect"].y0,
                box["rect"].y1,
                middle["rect"].y0,
                box["rect"].y0,
                top["rect"].y0,
            ]
            assert y == pytest.approx(
                [frame.y1 - (v - lo) * frame.height / (hi - lo) for v in (6, 7.5, 9, 10.5, 12)],
                abs=0.05,
            )
            dots = [
                p
                for p in paths
                if (
                    rgb(p["fill"]) == "#a63a54"
                    and p["type"] == "f"
                    and outer(p) == pytest.approx(1.05 + 0.25 * 2**0.5, abs=0.01)
                    if ext == "pdf"
                    else rgb(p["color"]) == "#a63a54"
                    and p["width"] == pytest.approx(0.25, abs=0.01)
                    and outer(p) == pytest.approx(1.3, abs=0.02)
                )
            ]
            assert len(dots) == 350
            assert box["seqno"] < min(p["seqno"] for p in dots)
            assert max(p["seqno"] for p in dots) < min(p["seqno"] for p in caps)
            for dot in dots:
                left = dot["rect"].x0 - (dot["width"] or 0) / 2
                right = dot["rect"].x1 + (dot["width"] or 0) / 2
                assert right < box["rect"].x0 - 0.375 or left > box["rect"].x1 + 0.375
            assert rgb(middle["color"]) != rgb(box["color"])
            image = page.get_pixmap(matrix=pymupdf.Matrix(10, 10))
            ink = bytes.fromhex(rgb(middle["color"])[1:])
            for x in range(round(10 * cx) - 30, round(10 * cx) + 30):
                pixel = image.pixel(x, round(10 * middle["rect"].y0))
                assert max(abs(a - b) for a, b in zip(pixel, ink, strict=True)) <= 3


@pytest.mark.parametrize("dodge", ["none", "beeswarm", "beeswarm_right"])
def test_keep_explicit_dodge_but_paint_median_above_points(tmp_path, dodge):
    req, _ = unequal_boxes(tmp_path, 32)
    req["views"][0]["point_dodge"] = dodge
    ir = figure.compile_plot(build(req))
    layer = ir["views"][0]["layers"][-1]
    assert layer["point_dodge"] == dodge
    xs = coordinates(ir, layer)["x"]
    if dodge == "none":
        assert xs == [2] * 32
    elif dodge == "beeswarm_right":
        assert min(xs) == 2 < max(xs)
    else:
        assert min(xs) < 2 < max(xs)
    box, point = layer["marks"]
    plan = drawing_plan(ir)
    ids = [n.get("mark_id") for n in plan]
    # The native backend visits sibling widgets in reverse.
    assert (
        ids.index(box["id"])
        < ids.index(point["id"])
        < max(i for i, v in enumerate(ids) if v == box["id"])
    )


def test_dense_points_can_be_hidden_then_restored(tmp_path):
    from sciplot_core.study.preferences import style

    req, _ = unequal_boxes(tmp_path, 40)
    fig = build(req)
    view = fig["spec"]["views"][0]
    before = figure.compile_plot(fig)
    assert style(view, fig, "projection.points", False)
    hidden = figure.compile_plot(fig)
    assert all(
        n.get("type") != "xy"
        for n in drawing_plan(hidden)
        if n.get("role") == "mark" and not n["settings"].get("hide")
    )
    assert style(view, fig, "projection.points", True)
    after = figure.compile_plot(fig)
    a, b = (ir["views"][0]["layers"][-1] for ir in (before, after))
    assert coordinates(before, a) == coordinates(after, b)
    assert b["marks"][-1]["style"]["marker_opacity"] == a["marks"][-1]["style"]["marker_opacity"]


def test_pre_policy_v5_replays_a_centered_swarm(tmp_path):
    req, _ = unequal_boxes(tmp_path, 50)
    fig = build(req)
    for layer in fig["spec"]["views"][0]["layers"]:
        layer.pop("box_point_layout", None)
    ir = figure.compile_plot(fig)
    layer = ir["views"][0]["layers"][-1]
    assert layer["point_dodge"] == "beeswarm"
    box, point = layer["marks"]
    ids = [n.get("mark_id") for n in drawing_plan(ir)]
    assert ids.index(point["id"]) < ids.index(box["id"])
    assert 2 in coordinates(ir, layer)["x"]


def test_dense_grouped_categories_respect_each_condition_slot(tmp_path):
    from test_category_comparisons import box, request

    rows = "Sample,Condition,Stress (MPa)\n" + "".join(
        f"{s},{c},{y}\n" for s in "AB" for c in ("Dry", "Wet") for y in [4, 5, 6, 5] * 10
    )
    req = request(
        tmp_path,
        rows,
        marks="grouped_boxes",
        condition=1,
        y=2,
        boxes={s: {c: box(5) for c in ("Dry", "Wet")} for s in "AB"},
    )
    ir = figure.compile_plot(build(req))
    layers = ir["views"][0]["layers"]
    assert {(s["sample_id"], s["condition_name"]) for s in layers} == {
        (s, c) for s in "AB" for c in ("Dry", "Wet")
    }
    assert len(layers) == 4
    for layer in layers:
        data = coordinates(ir, layer)
        assert data["y"] == [4, 5, 6, 5] * 10
        [mark] = [m for m in layer["marks"] if m["type"] == "boxplot"]
        x = mark["position"] + layer["category_offset"]
        offsets = [abs(v - x) for v in data["x"]]
        assert len(offsets) == 40
        assert mark["width_data"] / 2 < min(offsets) < max(offsets) < layer["slot_width"] / 2


def test_dense_boxes_replay_prior_layout_and_keep_explicit_size(tmp_path):
    from sciplot_core.study.preferences import style

    req, _ = unequal_boxes(tmp_path, 100)
    fig = build(req)
    view = fig["spec"]["views"][0]
    for layer in view["layers"]:
        layer["box_point_layout"] = "auto"
    point = figure.compile_plot(fig)["views"][0]["layers"][-1]["marks"][-1]
    assert 2 * point["style"]["marker_size_pt"] + point["style"]["marker_line_width_pt"] == 2.4
    for layer in view["layers"]:
        layer["box_point_layout"] = "adaptive"
    assert style(view, fig, "marker_diameter_pt", 3.2)
    point = figure.compile_plot(fig)["views"][0]["layers"][-1]["marks"][-1]
    assert 2 * point["style"]["marker_size_pt"] + point["style"]["marker_line_width_pt"] == 3.2


def test_flat_box_advice_depends_on_print_height(tmp_path):
    from sciplot_core.current import print_review

    req, _ = unequal_boxes(tmp_path, 50)
    req["views"][0]["limits"] = {"y": [0, 300]}
    for size, expected in (("60x55", True), ("120x110", False)):
        fig = build(dict(req, panel_size=size))
        findings = [
            w
            for w in print_review.advice(fig, preflight=True)
            if w["code"] == "collapsed_boxplot_iqr"
        ]
        assert bool(findings) == expected
        if findings:
            [warning] = findings
            h = figure.compile_plot(fig)["layout"]["panels"][0]["plot_mm"][3]
            assert warning["sample_id"] == "B"
            assert warning["iqr_pt"] == pytest.approx(h / MM * 3 / 300, abs=0.001)


def test_saturated_wing_uses_available_space_without_erasing_rank():
    from math import dist
    from itertools import combinations
    from sciplot_core.plot_layout.beeswarm import _packed_wing

    heights = [i // 9 * 0.45 for i in range(54)]
    xs = _packed_wing(heights, 0.55, 4.0)
    assert len(xs) == len(heights) and min(xs) == 0 and max(xs) == 4.0
    assert min(dist(a, b) for a, b in combinations(zip(xs, heights, strict=True), 2)) >= 0.44
    assert len(set(_packed_wing([2] * 50, 0.55, 4.0))) == 50
