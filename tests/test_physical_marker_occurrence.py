"""Independent finite-run/occurrence cases for native selection's pure authority."""

from copy import deepcopy

from sciplot_core.plot_grammar.mark_geometry import mark_data_geometry
from sciplot_core.plot_grammar.marker_selection import marker_occurrence, paired_marker_centers


def _scale(id_, domain=(0.0, 100.0), direction="ascending", transform="linear"):
    return {"id":id_, "domain":domain, "direction":direction, "transform":transform}


def _fixture(rows_per_sample, density=("physical",), *, x_scale=None):
    xs, ys = x_scale or _scale("x"), _scale("y", (0.,1.))
    datasets, layers = {}, []
    for i, rows in enumerate(rows_per_sample):
        id_ = str(i)
        datasets[id_] = {"columns":{"x":{"values":[x for x,_ in rows]}, "y":{"values":[y for _,y in rows]}}}
        layers.append({"id":"layer:"+id_,"dataset_id":id_, "role":"measurement",
                       "x_scale":"x","y_scale":"y","mappings":{"x":"x","y":"y"},"marks":[
                           {"id":"line:"+id_,"type":"line"},
                           {"id":"point:"+id_,"type":"point","style":{"marker":"circle","marker_opacity":1,
                            "marker_thin_factor":2,"marker_density":density[min(i,len(density)-1)]}}]})
    view = {"id":"main","layers":layers}
    ir = {"scales":[xs,ys],"datasets":datasets,"layout":{"panels":[{"view_id":"main","plot_mm":[4,9,185,95]}]}}
    return ir,view


def _read(ir,view,width):
    return marker_occurrence(ir,view,footprint=lambda mark:.84,plot_mm=[4,9,width,95])


def test_same_observations_reflow_by_occurrence_preserve_finite_endpoints_and_line_arrays():
    rows = [(0,.25),(45,.78),(46.4,.78),(50,.5),(50,.5),(60,.1),(None,None),(71,.35),(87,.65)]
    ir, view = _fixture([rows])
    before = deepcopy(ir)
    line = view["layers"][0]["marks"][0]
    data = {k:v["values"] for k,v in ir["datasets"]["0"]["columns"].items()}
    lines = mark_data_geometry(data,line)
    wide = _read(ir,view,185)
    narrow = _read(ir,view,82)
    assert {1,2} <= set(wide.indices("point:0"))
    assert len(set(narrow.indices("point:0")) & {1,2}) == 1
    assert {0,5,7,8} <= set(wide.indices("point:0")) and {0,5,7,8} <= set(narrow.indices("point:0"))
    alias = next(g for g in wide.glyphs if g.representative.index == 3)
    assert [r.index for r in alias.observations] == [3,4]
    assert len(lines) == 2 and len(lines[0].points) == 6 and len(lines[1].points) == 2
    assert ir == before and mark_data_geometry(data,line) == lines


def test_cross_series_exact_colocation_and_unavoidable_clearance_are_distinct():
    ir, view = _fixture([[(0,.5),(30,.5),(98.9,.5)],[(0,.5),(30.5,.5),(99.1,.5)]])
    first, second = _read(ir,view,82),_read(ir,view,82)
    assert first == second
    public = first.public()
    assert {"eligible":6,"painted":4,"represented":5} == public["visible"]
    assert len(public["unavoidable_collisions"]) == 1
    overlap, = first.collisions
    assert overlap["left"]["index"] == overlap["right"]["index"] == 2
    assert overlap["left"]["layer_id"] != overlap["right"]["layer_id"]
    assert 0 < overlap["distance_mm"] < overlap["required_mm"]
    colocated = first.glyphs[0]
    assert [r.mark_id for r in colocated.observations] == ["point:0","point:1"]
    assert set(first.indices("point:0")) == {0,1,2}
    assert first.indices("point:1") == (2,)


def test_manual_stride_before_clip_and_visible_endpoints_use_reversed_log_coordinates():
    rows = [(1,.5),(10,.5),(100,.5),(1000,.5),(None,None),(10,.8),(100,.8)]
    shape = _scale("x",(10,1000),"descending","log")
    ir, view = _fixture([rows],("manual",),x_scale=shape)
    data = {k:v["values"] for k,v in ir["datasets"]["0"]["columns"].items()}
    fixed = list(paired_marker_centers(data,shape,_scale("y",(0,1)),[4,9,82,95],stride=2))
    assert [(p.index,p.run_index,p.x_mm) for p in fixed] == [(2,0,45.0),(5,1,86.0)]
    assert _read(ir,view,82).indices("point:0") == (2,5)
    view["layers"][0]["marks"][1]["style"]["marker_density"] = "physical"
    drawn = _read(ir,view,82)
    assert {1,3,5,6} <= set(drawn.indices("point:0"))
    left = next(g for g in drawn.glyphs if g.representative.index == 3)
    assert left.x_mm == 4 and left.landmark


def test_existing_manual_marker_stays_when_mixed_mode_and_forces_visible_endpoint_disclosure():
    ir,view = _fixture([[(9.9,.5),(25,.3),(30,.3)],[(10,.5),(55,.5),(65,.5)]],
                       ("physical","manual"))
    result = _read(ir,view,82)
    assert 0 in result.indices("point:0")
    assert result.indices("point:1") == (0,2)
    collision, = result.collisions
    assert collision["left"]["layer_id"] == "layer:1" and collision["right"]["layer_id"] == "layer:0"
