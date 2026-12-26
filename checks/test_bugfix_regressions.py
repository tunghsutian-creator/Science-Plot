"""Failure witnesses for placement, topology, evidence rebinding and public labels."""

from pathlib import Path

import pytest

from sciplot_core.current import project, revision, samples, workbook
from sciplot_core.plot_grammar import vertices, isolines
from sciplot_core.plot_grammar.mark_geometry import Geometry, geometry_intersects_box
from sciplot_core.plot_layout import placements, publication
from sciplot_core.study import handle
from test_view_graph import make, synthetic
from test_primitives import geometry


def test_two_auto_insets_have_same_side_and_swapped_pairs():
    for count in (1, 2, 3, 4):
        choices = placements.candidates(
            dict(
                views=[
                    dict(id=i, placement=dict(parent_view="main", anchor="auto"))
                    for i in range(count)
                ]
            )
        )
        pairs = {tuple(x.values()) for x in choices}
        assert len(pairs) == len(choices) == (4 if count == 1 else 8)
        assert all(len(set(pair)) == count for pair in pairs)
        if count == 2:
            assert {
                ("top-right", "bottom-right"),
                ("top-left", "bottom-left"),
                ("bottom-right", "top-left"),
                ("top-left", "bottom-right"),
            } <= pairs


@pytest.mark.parametrize("case", ["double", "hidden"])
def test_study_seals_only_a_native_corner(tmp_path, study_home, case):
    handle(tmp_path, dict(op="init"))
    req = synthetic(tmp_path / "prepared")[case]
    for value in req["bindings"].values():
        for b in [value, value.get("summary", {}), value.get("replicates", {})]:
            if "source" in b:
                b["source"] = "prepared/" + Path(b["source"]).name
    req["views"][1]["placement"]["anchor"] = "auto"
    task = dict(op="propose", kind="create", figures=[req])
    if case == "hidden":
        req["views"][1]["placement"]["size_mm"] = [56, 47]
        with pytest.raises(ValueError) as e:
            handle(tmp_path, task)
        assert any(p.get("deficit_mm", 0) > 0 and p["other_id"] for p in e.value.issues)
        assert not list(tmp_path.rglob("candidate.sciplot"))
        return
    result = handle(tmp_path, task)
    doc, _ = project.read(
        tmp_path / ".sciplot" / "proposals" / result["proposal_id"] / "candidate.sciplot"
    )
    assert doc["figures"][0]["spec"]["views"][1]["placement"]["resolved_anchor"] == "bottom-left"


def test_geometry_source_rebind_and_ranges(tmp_path):
    doc, fig = make(geometry(tmp_path))
    path = tmp_path / "next.csv"
    path.write_text("X,Y,A,B\n0,5,4,6\n5,5,7,7\n")
    result = revision._replace(
        doc,
        fig,
        dict(dataset_id="arrows"),
        dict(source=str(path), mappings=dict(x0=0, y0=1, x1=2, y1=3)),
        None,
        {},
    )
    assert result["after"]["ranges"]["y_end"] == [6, 7]


def test_facts_ignore_missing_and_categorical_columns():
    facts = revision._facts(
        dict(
            provenance=dict(sources=[dict(sha256="id")]),
            columns={
                k: dict(values=v, label=k)
                for k, v in dict(a=[None, 2, 5], b=[None] * 3, c=["a", "b", "c"]).items()
            },
        ),
        None,
    )
    assert facts["points"] == 3 and facts["ranges"] == dict(a=[2, 5])


def test_pending_unassigned_sample(tmp_path, monkeypatch):
    doc, _ = make(synthetic(tmp_path)["wide"])
    path = tmp_path / "Paper.sciplot"
    project.save(path, doc)
    monkeypatch.setattr(
        "sciplot_core.current.external_stats.pending", lambda doc: [dict(name="Fig1a")]
    )
    assert samples.inventory(path, "A")["statistics_pending"] == []


def test_hole_first_and_no_bridge_in_ink():
    outer = ((0, 0), (8, 0), (8, 8), (0, 8))
    hole = ((4, 4), (2, 4), (2, 2), (4, 2))
    x, y = zip(*hole, *outer, strict=True)
    _, rings = next(vertices.paths(dict(x=x, y=y, ring_id=[0] * 4 + [1] * 4), True))
    assert rings == [outer, hole]
    item = Geometry("polygon", vertices.odd_even(rings), rings=tuple(rings))
    for box, hit in [
        ([2.8, 2.8, 3.2, 3.2], False),
        ([1, 1, 1.2, 1.2], True),
        ([1.9, 2.3, 2.1, 2.4], True),
    ]:
        assert geometry_intersects_box(item, box) == hit
    assert not geometry_intersects_box(item, [1, 1, 1.2, 1.2], include_fill=False)


def test_separate_islands_with_holes_and_saddle():
    pts = [
        (x, y, int((x, y) not in {(1, 1), (6, 1)}))
        for x in [0, 1, 2, 3, 5, 6, 7]
        for y in range(3)
        if x != 3
    ]
    # Explicit disjoint meshes avoid interpolation over the missing strip.
    faces = []
    for i in [0, 1, 3, 4]:
        for j in [0, 1]:
            a = i * 3 + j
            faces.extend([[a, a + 3, a + 4], [a, a + 4, a + 1]])
    cols = {
        k: dict(values=list(v), label=k) for k, v in zip("xyz", zip(*pts, strict=True), strict=True)
    }
    fills, _, _ = isolines.field(cols, dict(levels=[0.5], triangles=faces))
    assert len(fills) == 4
    mesh = list(isolines.mesh([(0, 0, 0), (1, 0, 1), (1, 1, 0), (0, 1, 1)], None))
    rings = list(isolines.trace(isolines.boundaries(mesh, 0.5)[0], True))
    assert len(rings) == 2 and all(len(set(r)) == len(r) - 1 for r in rings)


def test_explicit_touching_cells_and_promoted_text():
    ir = dict(
        layout=dict(
            gap_x_mm=0,
            panels=[
                dict(view_id=k, cell_mm=[10 * i, 0, 10, 10], plot_mm=[10 * i, 0, 10, 10])
                for i, k in enumerate("ab")
            ],
        ),
        views=[
            dict(
                id=k,
                container=dict(
                    frame_sides=dict.fromkeys(["top", "bottom", "left", "right"], False)
                ),
                axes=[dict(side="left", visible=False, style=dict(line_width_pt=1))],
            )
            for k in "ab"
        ],
    )
    issue = dict(code="text_collision")
    report = dict(soft=[issue], hard=[], checks=[])
    publication.measure_views(ir, report, [], {})
    assert report["soft"] == [] and report["hard"] == [issue]
    ir["layout"]["gap_x_mm"] = 1
    publication.measure_views(ir, report, [], {})
    assert report["hard"][-1]["kind"] == "cell"


def test_scientific_names_and_local_paths():
    for title in ("Blend /PET/GF", "Rate (/s/mm)", "σ/σ₀"):
        workbook._label(title)
    for title in (
        str(Path.home() / "raw.csv"),
        "/Users/raw.csv",
        "%2FUsers%2Fexample%2Fraw.csv",
        "../prepared/a.csv",
        "internal/trace.xlsx",
        "study.json",
        "file:///etc/passwd",
        "/Library/notes",
        "//host/share",
    ):
        with pytest.raises(ValueError):
            workbook._label(title)
