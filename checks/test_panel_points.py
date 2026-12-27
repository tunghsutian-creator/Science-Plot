"""Accepted observations are projected locally and cannot leak into the model toolset."""

from copy import deepcopy
from pathlib import Path

import pytest

from sciplot_core.current import figure, project
from sciplot_core.foundation.strict_json import encode_json_line
from sciplot_core.plot_grammar import spatial
from sciplot_core.study import Study, app_resource, mcp
from sciplot_core.study.panel_points import panel_points, snapshot
from test_batch_retarget import setup, accept, review, frozen
from test_bivariate import crosses
from test_category_comparisons import request
from test_facets import spectra
from test_matrix_plot import matrix
from test_mirror import broken, X, Y
from test_paper_ink import build, line
from test_record_plots import flow, profiles
from test_scale_groups import grid
from test_spatial import xyz
from test_stacked_bars import bars


def points(req):
    fig = build(req)
    original = deepcopy(fig)
    out = snapshot(fig)
    assert fig == original
    return [p for g in out["layers"] for p in g["points"]]


def test_bidirectional_observations(tmp_path):
    a, b = points(crosses(tmp_path))
    assert (a["x"], a["y"], a["dx"], a["dy"]) == (10, 15, 4, 3)
    assert b["dy"] == 0
    first = points(crosses(tmp_path, "bounds"))[0]
    assert [first[k] for k in ("x_low", "x_high", "y_low", "y_high")] == [5, 14, 9, 18]


def test_segment_ownership_and_ghost_filter(tmp_path):
    part = points(broken(tmp_path, axis_breaks=[X, Y]))
    assert sorted(p["row"] for p in part) == [1, 2, 5, 6]
    assert len(set(p["x_mm"] for p in part)) == 4
    facet = points(spectra(tmp_path))
    assert sorted(p["row"] for p in facet) == list(range(1, 19))


def test_column_target(tmp_path):
    ps = points(bars(tmp_path))
    assert len(ps) == 8  # The ninth segment has zero height.
    assert (ps[0]["category"], ps[0]["value"], ps[0]["total"]) == ("A", 35, 100)
    for p in ps:
        left, top, right, bottom = p["bounds"]
        assert left < p["x_mm"] < right and top < p["y_mm"] < bottom


def test_pair_endpoints(tmp_path):
    csv = "Sample,Before (V),After (V)\nA,2,4\nB,3,5\n"
    bar = points(request(tmp_path, csv, marks="span_bar", low=1, high=2))[0]
    assert (bar["low"], bar["high"], bar["delta"]) == (2, 4, 2)
    a, b = points(
        request(tmp_path, csv, marks="dumbbell", before=1, after=2, orientation="horizontal_bars")
    )[:2]
    assert (a["before"], a["after"], a["delta"]) == (2, 4, 2)
    assert a["y_mm"] == b["y_mm"] and a["x_mm"] < b["x_mm"] and b["row"] == a["row"]


def test_cells_and_masks(tmp_path):
    lower = points(matrix(tmp_path, triangle="lower", diagonal="none"))
    assert len(lower) == 15
    assert (lower[0]["x"], lower[0]["y"], lower[0]["z"]) == ("Yield", "Time", -1)
    assert len(points(matrix(tmp_path))) == 36
    (tmp_path / "prepared").mkdir()
    req = grid(tmp_path, "Grid")
    heat = points(dict(req, source=str(tmp_path / req["source"])))
    assert len(heat) == 9 and heat[4]["z"] == 6
    assert heat[0]["bounds"][2] == heat[1]["bounds"][0]


def test_physical_ports_and_independent_rulers(tmp_path):
    links = points(flow(tmp_path))
    assert len(links) == 10
    assert sorted(p["value"] for p in links) == [2, 2, 3, 3, 5, 5, 5, 5, 5, 5]
    assert len({(p["x_mm"], p["y_mm"]) for p in links}) == 10
    rulers = points(profiles(tmp_path))
    assert len(rulers) == 12
    assert {p["unit"] for p in rulers} == {"g", "W", "s", "N"}
    assert [p["value"] for p in rulers if p["category"] == "B"] == [20, 10, 6, 15]


def test_true_3d_and_bubbles(tmp_path):
    req = xyz(
        tmp_path, color=3, size=4, wall_projections=dict(xy=True, xz=True, yz=True, drop_lines=True)
    )
    f = build(req)
    g = snapshot(f)["layers"][0]
    assert not g["axes"] and len(g["points"]) == 4
    p = g["points"][0]
    assert [p[k] for k in ("x", "y", "z", "color", "size")] == [1, 3, 2, 10, 4]
    ir = figure.compile_plot(f)
    coord = ir["views"][0]["coordinate"]
    domains = spatial.domains(coord, list(f["datasets"].values()))
    xyz01 = [spatial.fraction(coord["axes"][d], domains[d], p[d]) for d in "xyz"]
    physical = spatial.Camera(coord).screen(xyz01, ir["layout"]["panels"][0]["plot_mm"])
    assert [p["x_mm"], p["y_mm"]] == pytest.approx(physical, abs=0.00001)


def test_dense_spectrum_chunked(tmp_path, monkeypatch):
    req = line(tmp_path)
    p = Path(req["source"])
    p.write_text("Time (s),Output (V)\n" + "".join(f"{i},{i % 7}\n" for i in range(10000)))
    f = build(req)
    p.unlink()
    monkeypatch.setattr(figure, "compile_plot", lambda *a: pytest.fail("rebuilt all ink"))
    rows = []
    offset = 0
    while True:
        result = snapshot(f, offset)
        assert len(encode_json_line(result)) < 120000
        rows.extend(p["row"] for p in result["layers"][0]["points"])
        if "next_offset" not in result:
            break
        offset = result["next_offset"]
    assert rows == list(range(1, 10001))
    with pytest.raises(ValueError):
        snapshot(f, -1)


@pytest.mark.usefixtures("study_home")
def test_readonly_app_only(tmp_path):
    a = setup(tmp_path)
    accept(tmp_path, review(tmp_path, kind="create", figures=[a]))
    study = Study(tmp_path)
    (tmp_path / "prepared/curve.csv").unlink()
    before = frozen(tmp_path), study.context.read_bytes(), study.state.read_bytes()
    result = panel_points(study, "A")
    assert result["layers"][0]["points"][1]["y"] == 1
    assert result == app_resource.action(study, None, dict(action="panel_points", panel="A"))
    callbacks = [s for s in mcp.TOOLS if "panel_points" in str(s)]
    assert [s["name"] for s in callbacks] == ["sciplot_app"]
    assert callbacks[0]["_meta"]["ui"]["visibility"] == ["app"]
    with pytest.raises(project.Conflict):
        panel_points(study, "A", "stale")
    with pytest.raises(ValueError):
        panel_points(study, "B")
    assert (frozen(tmp_path), study.context.read_bytes(), study.state.read_bytes()) == before
