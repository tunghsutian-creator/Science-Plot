"""Address area geometry by original row, including missing and repeated rows."""

import json
from pathlib import Path

import pymupdf
import pytest

from sciplot_core.current import project
from sciplot_core.current.figure import build, compile_plot
from sciplot_core.plot_backends.area_targets import area_target
from sciplot_core.plot_backends.figure_plan import drawing_plan
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.plot_backends.scalar_grid import grid_dataset_name


def _scene(name="tensile_strength"):
    base = Path(__file__).parent / "data"
    cases = json.loads((base / "cases.json").read_text(encoding="utf-8"))
    req = next(case["figure"] for case in cases if case["id"] == name)
    req["source"] = str(base / "prepared" / req["source"])
    ir = compile_plot(build(req, project.new(), {}))
    (view,) = ir["views"]
    (layer,) = view["layers"]
    return ir, view, layer


def _parts(scene, mark=1):
    ir, view, layer = scene
    artist = layer["marks"][mark]
    nodes = [
        n for n in drawing_plan(ir) if n.get("semantic_id") == artist["id"] or n["type"] == "image"
    ]
    return artist, nodes


def _target(scene, index, mark=1):
    artist, nodes = _parts(scene, mark)
    return area_target(*scene, artist, index, nodes)


def test_targets_match_real_exported_bar_and_both_caps(tmp_path):
    scene = _scene()
    with Renderer() as worker:
        receipt = worker.paint(scene[0], tmp_path, False)
    with pymupdf.open(receipt["pdf"]) as pdf:
        rects = []
        for d in pdf[0].get_drawings():
            # Include the inset pen in the bar silhouette. Cap targets use centre lines.
            open_edge = d["type"] == "s" and len(d["items"]) >= 10
            half = (d["width"] or 0) / 2 if open_edge or d["type"] == "fs" else 0
            rects.append(
                [
                    (v + sign * half) * 25.4 / 72
                    for v, sign in zip(d["rect"], (-1, -1, 1, 0 if open_edge else 1), strict=True)
                ]
            )
    x, y, w, h = _target(scene, 1, 0)["box_mm"]
    a, b, c, d = _target(scene, 1, 1)["box_mm"]
    # Independently locate the four distinct vector objects of sample B.
    for bounds in (
        [x, y, x + w, y + h],
        [a, b, a + c, b],
        [a, b + d, a + c, b + d],
        [a + c / 2, b, a + c / 2, b + d],
    ):
        assert any(rect == pytest.approx(bounds, abs=0.001) for rect in rects)


@pytest.mark.parametrize(
    "domain,status",
    [
        ([20, 35], "inside"),
        ([26, 32], "inside"),
        ([27, 35], "partial"),
        ([20, 31], "partial"),
        ([27, 31], "partial"),
        ([33, 37], "clipped"),
    ],
)
def test_caps_and_stem_clipped_individually(domain, status):
    scene = _scene()
    ir = scene[0]
    ir["scales"][1].update(domain=domain, transform="log", direction="descending")
    report = _target(scene, 1)
    assert report["status"] == status
    if status == "clipped":
        assert "box_mm" not in report
        return
    x, y, w, h = report["box_mm"]
    _, top, _, height = ir["layout"]["panels"][0]["plot_mm"]
    assert w > 0 and h > 0 and top <= y <= y + h <= top + height + 0.0001
    if domain[0] >= 26:
        assert y == top
    if domain[1] <= 32:
        assert y + h == pytest.approx(top + height, abs=0.0001)


def test_offscreen_stem_and_caps_do_not_form_a_fictitious_rectangle():
    scene = _scene()
    ir = scene[0]
    ir["scales"][0]["domain"] = [2.01, 4.5]
    assert _target(scene, 1)["status"] == "partial"
    ir["scales"][1]["domain"] = [27, 31]
    assert _target(scene, 1) == {"status": "clipped"}


def test_gaps_and_coincident_rows_preserve_separate_native_widgets():
    scene = _scene()
    ir, view, layer = scene
    columns = ir["datasets"][layer["dataset_id"]]["columns"]
    for column in columns.values():
        values = column["values"]
        values[2] = values[1]
    columns["y_low"]["values"][0] = None
    assert _target(scene, 0) == {"status": "missing"}
    mark, nodes = _parts(scene)
    first, second = (_target(scene, i) for i in (1, 2))
    assert first["box_mm"] == second["box_mm"]
    assert first["paths"] == [n["path"] for n in nodes[:3]]
    assert second["paths"] == [n["path"] for n in nodes[3:6]]
    nodes[1], nodes[4] = nodes[4], nodes[1]
    assert area_target(*scene, mark, 1, nodes) == {"status": "unknown"}
    layer["marks"][0]["style"].update(baseline_border_visible=False, border_width_pt=1)
    columns["y"]["values"][0] = None
    bar, nodes = _parts(scene, 0)
    assert area_target(*scene, bar, 2, nodes)["paths"] == [n["path"] for n in nodes[2:4]]
    assert area_target(*scene, bar, -1, nodes) == {"status": "unknown"}


def test_band_section_skips_singletons_and_gaps():
    scene = _scene()
    ir, view, layer = scene
    layer["marks"] = [dict(layer["marks"][0], type="band")]
    columns = ir["datasets"][layer["dataset_id"]]["columns"]
    for column in columns.values():
        a, b, c, d = column["values"]
        column["values"] = [a, b, None, c, None, c, d]
    columns["y"]["values"][5] = None  # A band has no centreline prerequisite.
    for i in [2, 3, 4]:
        assert _target(scene, i, 0) == {"status": "missing"}
    assert _target(scene, 5, 0)["paths"] == [_parts(scene, 0)[1][1]["path"]]


def test_box_is_a_group_not_a_measurement():
    scene = _scene("impact_metric")
    first = _target(scene, 0)
    assert first["status"] == "inside"
    assert _target(scene, 4) == first
    assert _target(scene, 5) == {"status": "missing"}
    assert _target(scene, 5, 2)["paths"] != first["paths"]


def test_bar_projects_both_edges_through_reversed_axis():
    scene = _scene()
    ir = scene[0]
    ir["scales"][0].update(domain=[2, 4], direction="descending")
    ir["scales"][1]["domain"] = [10, 20]
    left, top, width, height = ir["layout"]["panels"][0]["plot_mm"]
    assert _target(scene, 0, 0) == {"status": "clipped"}
    report = _target(scene, 1, 0)
    assert report["status"] == "partial"
    x, y, w, h = report["box_mm"]
    assert x + w == pytest.approx(left + width, abs=0.0001)
    assert [y, h] == pytest.approx([top, height])


def test_grid_uses_positive_area_when_a_cell_only_touches_the_frame():
    scene = _scene("slope_colorbar")
    ir = scene[0]
    ir["scales"][0]["domain"] = [0.5, 1.0]
    assert _target(scene, 0, 0) == {"status": "clipped"}
    assert _target(scene, 1, 0)["status"] == "partial"


def test_profile_tiles_follow_measured_local_centres_not_union_grid():
    scene = _scene("slope_colorbar")
    ir, view, layer = scene
    mark = layer["marks"][0]
    grid = ir["scalar_grids"][mark["id"]]
    grid.update(
        profile_rows=True,
        x_values=[0, 1, 2, 3],
        y_values=[1, 2],
        z_values=[[1, 2, None, 3], [4, None, 5, 6]],
    )
    ir["scales"][0]["domain"] = [-1, 4]
    ir["scales"][1]["domain"] = [0.5, 2.5]
    ir["layout"]["panels"][0]["plot_mm"] = [5, 10, 50, 30]
    columns = ir["datasets"][layer["dataset_id"]]["columns"]
    for k, v in dict(x=[2, 1, 2], y=[2, 1, 1], z=[5, 2, None]).items():
        columns[layer["mappings"][k]]["values"] = v
    b, a = (_target(scene, i, 0) for i in (0, 1))
    assert a["box_mm"] == [20, 25, 15, 15]
    assert b["box_mm"] == [25, 10, 15, 15]
    assert b["paths"] != a["paths"]
    assert _parts(scene, 0)[1][1]["settings"]["data"] == grid_dataset_name(mark["id"] + ":1")
    assert _target(scene, 2, 0) == {"status": "missing"}
