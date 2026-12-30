"""New v5 curve defaults are physical, reversible and separate from instrument status."""

from copy import deepcopy
from math import dist

import pymupdf
import pytest

from sciplot_core.current import display_gaps, figure
from sciplot_core.plot_backends.managed import Renderer
from sciplot_core.plot_backends.physical_markers import physical_marker_occurrence
from sciplot_core.plot_grammar.mark_geometry import coordinates
from sciplot_core.plot_grammar.marker_selection import marker_occurrence
from sciplot_core.study import Study, app_resource
from test_current_contracts import compile_table
from test_entrypoint_parity import stdio, study
from test_view_graph import make, render

RULE = "rheology_frequency_sweep"
pytestmark = pytest.mark.usefixtures("study_home")


def sweep(root, n=16, **options):
    p = root / "sweep.csv"
    p.write_text(
        "Angular frequency (rad/s),tan δ (1),tan δ (1),tan δ (1),Status\n"
        + "".join(
            f"{10 ** (2 - i / 5)},{[32.49, 22.42, 13.65][i - 11] if 11 <= i <= 13 else 8 + i},{4 - i / 10},{1.5 - i / 30},{'OK' if i < 13 else 'WMa'}\n"
            for i in range(n)
        )
    )
    return make(
        dict(
            name="Sweep",
            rule_id=RULE,
            series=[dict(source=str(p), x=0, y=i, sample_id=s) for i, s in enumerate("ABC", 1)],
            y_scale="log",
            limits=dict(y=[0.4, 60]),
            ticks=dict(y=[0.5, 1, 5, 10, 50]),
            **options,
        )
    )[1]


def test_paper_size_short_labels_and_peak(tmp_path):
    f = sweep(tmp_path)
    ir = figure.compile_plot(f)
    view = ir["views"][0]
    x, y = view["axes"]
    assert x["tick_notation"] == "power10" and y["tick_notation"] == "general"
    markers = physical_marker_occurrence(ir, view)
    assert markers.counts == dict(eligible=48, painted=48, represented=48)
    for layer in view["layers"]:
        line, point = layer["marks"]
        expected = tuple(i for i, v in enumerate(coordinates(ir, layer)["y"]) if v is not None)
        assert markers.indices(point["id"]) == expected
    assert 11 in markers.indices(view["layers"][0]["marks"][1]["id"])
    with Renderer() as worker:
        _, svg, pdf = render(f, worker)
    for data, fmt in ((pdf, "pdf"), (svg, "svg")):
        with pymupdf.open(stream=data, filetype=fmt) as document:
            labels = document[0].get_text().splitlines()
            assert set(["0.5", "1", "5", "10", "50"]) <= set(labels)
            assert "×" not in "".join(labels)


def test_frozen_v5_and_manual_stride_survive(tmp_path):
    f = sweep(tmp_path)
    v = f["spec"]["views"][0]
    v.pop("curve_policy", None)
    old = figure.compile_plot(f)
    assert old["views"][0]["axes"][1]["tick_notation"] == "power10"
    assert physical_marker_occurrence(old, old["views"][0]).counts["painted"] < 48
    f = sweep(tmp_path, marker_every=3)
    f["spec"]["views"][0]["axes"][1]["style"]["tick_notation"] = "power10"
    ir = figure.compile_plot(f)
    view = ir["views"][0]
    assert view["axes"][1]["tick_notation"] == "power10"
    first = view["layers"][0]["marks"][1]
    assert physical_marker_occurrence(ir, view).indices(first["id"]) == (0, 3, 6, 9, 12)


@pytest.mark.parametrize(
    "ticks,expected",
    [
        ([0.01, 0.02, 0.05, 0.1, 1, 10, 100, 1000], "general"),
        ([1, 2, 5, 10], "general"),
        ([0.01, 0.1, 1, 10, 100], "power10"),
        ([100, 1000, 1e4, 1e5, 1e6, 1e7, 1e8], "power10"),
    ],
)
def test_mixed_vs_decades(tmp_path, ticks, expected):
    text = "Frequency (Hz),tan δ (1)\n" + "\n".join(f"{i + 1},{v}" for i, v in enumerate(ticks))
    f = compile_table(
        tmp_path,
        RULE,
        text,
        x=0,
        y=1,
        y_scale="log",
        ticks=dict(y=ticks),
        limits=dict(y=[ticks[0] * 0.9, ticks[-1] * 1.1]),
    )
    y = figure.compile_plot(f)["views"][0]["axes"][1]
    assert y["tick_notation"] == expected


def select(n, changes=None, *, width=40, height=30, radius=0.65, threshold=False):
    y = [50.0] * n
    for i, v in (changes or {}).items():
        y[i] = v
    mark = dict(
        id="points",
        type="point",
        sparse=True,
        style=dict(marker_density="physical", marker="circle"),
    )
    if threshold:
        mark["min_separation_diameters"] = 1.5
    layer = dict(
        id="a",
        dataset_id="d",
        role="measurement",
        marks=[mark],
        mappings=dict(x="x", y="y"),
        x_scale="x",
        y_scale="y",
    )
    view = dict(id="main", layers=[layer], curve_policy="v2")
    ir = dict(
        datasets=dict(d=dict(columns=dict(x=dict(values=list(range(n))), y=dict(values=y)))),
        scales=[
            dict(id="x", transform="linear", domain=[0, n - 1], direction="ascending"),
            dict(id="y", transform="linear", domain=[0, 100], direction="ascending"),
        ],
    )
    out = marker_occurrence(ir, view, footprint=lambda mark: radius, plot_mm=[0, 0, width, height])
    return out


def test_short_series_respects_physical_spacing_and_warning_density():
    assert select(20).indices("points") == tuple(range(20))
    assert len(select(21).glyphs) < 21
    assert len(select(20, width=13).glyphs) < 10
    assert len(select(16, threshold=True).glyphs) < 16


def test_anchor_priority_is_local_to_runs_and_respects_endpoints():
    for value in [53.01, 46.99]:
        result = select(101, {6: value, 51: value})
        assert {0, 6, 51, 100} <= set(result.indices("points"))
        assert not result.collisions
    low = select(101, {6: 53, 51: 47})
    assert not {6, 51} <= set(low.indices("points"))
    blocked = select(101, {1: 53.1}, radius=1.0)
    assert 0 in blocked.indices("points") and 1 not in blocked.indices("points")
    gap = select(101, {10: None, 11: 60, 12: 55})
    assert {9, 11} <= set(gap.indices("points"))
    for a, b in zip(result.glyphs, result.glyphs[1:], strict=False):
        assert dist((a.x_mm, a.y_mm), (b.x_mm, b.y_mm)) >= a.radius_mm + b.radius_mm


def test_quality_notes_reach_study_and_mcp(tmp_path):
    study(tmp_path, op="init")
    path = tmp_path / "prepared" / "f.csv"
    path.write_text(
        'Frequency (Hz),tan δ (1),Status\n1,1,"WMa,TruStrain™"\n2,2,WMa\n3,3,AR+\n4,2,Dy_auto\n5,4,Unknown\n'
    )
    req = dict(
        kind="create", figures=[dict(name="Sweep", source="prepared/f.csv", rule_id=RULE, x=0, y=1)]
    )
    pre, prop = stdio(
        tmp_path, [("study_preflight", dict(req, measure=True)), ("study_propose", req)]
    )
    data = prop["structuredContent"]
    key = data["proposal_id"]
    note = data["quality_notes"]["Sweep"]
    assert pre["structuredContent"]["quality_notes"]["Sweep"] == note
    [inspect] = stdio(tmp_path, [("panel_inspect", dict(panel="Sweep", proposal_id=key))])
    assert inspect["structuredContent"]["quality_notes"] == note
    assert (
        note["codes"] == ["WMa"]
        and "hollow" in note["message"].lower()
        and "dashed" in note["message"]
    )
    assert data["display_gaps"]["Sweep"][0]["flagged_rows"] == [2, 3]
    for reply in (pre, prop, inspect):
        assert "WMa" in reply["content"][0]["text"]
    info = app_resource.view(Study(tmp_path))["reviews"][0]["panels"]["Sweep"]
    assert info["quality_notes"] == note
    assert not any(w.get("message") == note["message"] for w in info["soft_warnings"])
    study(tmp_path, op="accept", proposal_id=key)
    grid = app_resource.view(Study(tmp_path))["grid"]
    [panel] = [p for g in grid for p in g["panels"] if p["name"] == "Sweep"]
    assert panel["quality_notes"] == note


@pytest.mark.parametrize(
    "codes,kind",
    [
        (["OK", "Dy_auto", "AR+", "XYZ"], None),
        (["OK", "WMa", "OK", "AR+"], "hollow"),
        (["WMa"] * 9, "dashed"),
        (["OK", "Warning E123", "AR+"], "hollow"),
    ],
)
def test_note_follows_the_actual_weak_marks(tmp_path, codes, kind):
    text = "Time (s),Shear stress (Pa),Status\n" + "\n".join(
        f"{i + 1},{20 - i},{c}" for i, c in enumerate(codes)
    )
    f = compile_table(tmp_path, "rheology_stress_relaxation", text, x=0, y=1)
    before = deepcopy(f)
    result = display_gaps.receipt([f])
    assert before == f
    if not kind:
        assert "quality_notes" not in result
        return
    message = result["quality_notes"][f["name"]]["message"].lower()
    assert codes[1].lower() in message
    assert kind in message and ("dashed" if kind == "hollow" else "hollow") not in message
