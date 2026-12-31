"""Measured alignment, inset authority and failed native trials."""

from copy import deepcopy
import logging

import pytest

from sciplot_core.current import clearance, figure, measurement
from sciplot_core.current.composite import desugar_composite
from sciplot_core.study import handle
from test_composite import BASE
from test_native_plan import plan
from sciplot_core.plot_backends.managed import Renderer
from test_view_graph import make, synthetic


@pytest.fixture(scope="module")
def worker():
    with Renderer() as renderer:
        yield renderer


@pytest.mark.parametrize("width", [60, 90, 120])
def test_standard_frame_or_honest_overflow(tmp_path, worker, width):
    p = tmp_path / "series.csv"
    req = dict(name="A", rule_id="ordinary_xy", source=str(p), x=0, y=1, panel_size=f"{width}x55")
    frames = []
    for start in (1, 100, 100000):
        p.write_text("x,y\n" + "".join(f"{i},{start + i}\n" for i in range(3)))
        _, fig = make(req)
        before = figure.compile_plot(fig)["layout"]["panels"][0]["plot_mm"]
        report = measurement.probe(fig, worker)
        failures = report["attempts"][report["selected"]]["failures"]
        after = figure.compile_plot(fig)["layout"]["panels"][0]["plot_mm"]
        assert before == after
        frames.append(after)
        if start == 100000:
            assert failures and failures[0]["deficit_mm"] > 0
            assert "plot_mm" in failures[0]["fixed_fields"]
            assert "verified_panel_size" not in failures[0]
        else:
            assert not failures and report["dpi"] == 720
    assert frames[0] == frames[1] == frames[2]


def test_anchor_only_and_composite_defaults(tmp_path, worker):
    req = synthetic(tmp_path)["zoom"]
    req["views"][1]["placement"] = dict(parent_view="main", anchor="bottom-left")
    out = plan(req, worker)
    assert out["ready"], out["issues"]
    assert out["figures"][0]["measurement"]["dpi"] == 720
    for choice in ({}, dict(position="top-left"), dict(box=[0.1, 0.1, 0.4, 0.5])):
        spec = dict(BASE, name="F", inset=dict(x=[1, 2], y=[2, 3], **choice))
        placement = desugar_composite(deepcopy(spec))["views"][-1]["placement"]
        assert not {"size_mm", "padding_mm", "margins_mm"} & placement.keys()
        if "box" in choice:
            assert placement == dict(parent_view="main", **choice)
        else:
            assert placement["anchor"] == choice.get("position", "auto")


def test_parent_margins_do_not_lock_child(tmp_path):
    req = synthetic(tmp_path)["hidden"]
    del req["views"][-1]["placement"]["margins_mm"]
    _, f = make(req)
    f["spec"]["layout"]["outer_margins_mm"] = dict(left=1, right=1, top=1, bottom=1)
    ir = figure.compile_plot(f)
    p = ir["layout"]["panels"][-1]
    x, y, w, h = p["cell_mm"]
    error = dict(
        code="tick_label_clipping",
        view_id="view:bar",
        bounds_mm=[x - 1, y, 2, 2],
        allowed_bounds_mm=[x, y, w, h],
    )
    assert clearance.advance(f, ir, [error])
    assert f["spec"]["layout"]["resolved_margins_mm"]["view:bar"][0] == pytest.approx(14.45)
    assert figure.compile_plot(f)["layout"]["panels"][0] == ir["layout"]["panels"][0]
    f["spec"]["views"][-1]["placement"]["margins_mm"] = [13, 2, 2, 10]
    old = deepcopy(f)
    assert not clearance.advance(f, ir, [error])
    assert f == old


def near_axis(tmp_path):
    r = synthetic(tmp_path)["hidden"]
    place = r["views"][-1]["placement"]
    place.pop("padding_mm")
    place["margins_mm"][-1] = 1.15
    return r


def test_real_axis_clearance_and_fixed_negative(tmp_path, worker):
    r = near_axis(tmp_path)
    _, f = make(r)
    original = deepcopy(f["spec"])
    initial = worker.measure(figure.compile_plot(f))
    assert [e["code"] for e in initial["hard"]] == ["view_clearance"]
    report = measurement.probe(f, worker)
    assert not report["attempts"][0]["failures"]
    assert report["measurements"] == 2 and report["failed_measurements"] == 1
    assert f["spec"]["guides"] == original["guides"]
    assert f["spec"]["scales"] == original["scales"]
    for view, old in zip(f["spec"]["views"], original["views"], strict=True):
        assert view["axes"] == old["axes"]
    assert not worker.measure(figure.compile_plot(f))["hard"]
    r["views"][-1]["placement"]["padding_mm"] = 1.5
    out = plan(r, worker)
    assert not out["ready"]
    issue = out["issues"][0]["failures"][0]
    assert issue["other_id"] == "axis:main:x" and issue["deficit_mm"] > 0
    assert "padding_mm" in issue["fixed_fields"] and "anchor" in issue["fixed_fields"]
    assert "padding_mm" not in issue["auto_fields"]


def test_ranked_fallback_and_failed_measurements(tmp_path, worker, monkeypatch, caplog):
    r = near_axis(tmp_path)
    r["views"][-1]["placement"]["anchor"] = "auto"
    _, f = make(r)
    real = worker.measure
    calls = []

    def measured(ir):
        calls.append(ir["ir_hash"])
        qa = real(ir)
        if len(calls) == 1:
            # Top score has no adjustable parameter for this legend conflict.
            qa["hard"] = [
                dict(
                    code="view_clearance",
                    kind="legend",
                    semantic_id="view:bar",
                    other_id="guide:legend",
                    deficit_mm=0.01,
                )
            ]
            qa["status"] = "failed"
        elif len(calls) in (3, 4):
            raise OSError("temporary native failure")
        return qa

    monkeypatch.setattr(worker, "measure", measured)
    caplog.set_level(logging.INFO, logger=measurement.__name__)
    report = measurement.probe(f, worker)
    assert report["selected"] == 1
    assert not report["attempts"][1]["failures"]
    assert report["measurements"] == len(calls) == 5
    assert report["failed_measurements"] == 4
    assert len([rec for rec in caplog.records if getattr(rec, "elapsed_ns", -1) >= 0]) == len(calls)


def test_unsuccessful_repairs_count_and_leave_figure(tmp_path, worker, monkeypatch):
    _, f = make(near_axis(tmp_path))
    old = deepcopy(f)
    first = worker.measure(figure.compile_plot(f))
    calls = []

    def fail(ir):
        calls.append(ir["ir_hash"])
        return deepcopy(first)

    monkeypatch.setattr(worker, "measure", fail)
    r = measurement.probe(f, worker)
    assert 1 < len(calls) <= 4
    assert r["failed_measurements"] == r["measurements"] == len(calls)
    assert f == old


@pytest.mark.usefixtures("study_home")
def test_resolved_inset_receipt(tmp_path):
    handle(tmp_path, dict(op="init"))
    (tmp_path / "prepared/sample.csv").write_text("Dose,A\n1,2\n2,3\n3,4\n4,5\n")
    req = dict(BASE, name="Fig1a", inset=dict(x=[1, 2], y=[2, 3]))
    result = handle(tmp_path, dict(op="propose", kind="create", figures=[req]))
    correction = result["panels"]["Fig1a"]["layout_repair"]
    zoom = correction["insets"]["view:main-zoom"]
    assert zoom["anchor"] in ("bottom-left", "bottom-right", "top-left", "top-right")
    assert min(zoom["plot_mm"][2:]) >= 4
    assert len(zoom["margins_mm"]) == 4 and zoom["padding_mm"] > 0
    assert result["status"] == "pending"


def test_size_advice_needs_a_successful_native_trial(tmp_path, worker, monkeypatch):
    _, f = make(synthetic(tmp_path)["column"])
    original = deepcopy(f)
    real = worker.measure
    tried = []

    def measured(ir):
        width = ir["layout"]["panels"][0]["cell_mm"][2]
        tried.append(width)
        qa = real(ir)
        if width == 89 or refuse:
            qa.update(
                status="failed",
                hard=[
                    dict(
                        code="legend_clearance",
                        semantic_id="guide:legend",
                        other_id="layer:main:a",
                        gap_mm=0.8,
                        threshold_mm=1.5,
                        deficit_mm=0.7,
                    )
                ],
            )
        return qa

    monkeypatch.setattr(worker, "measure", measured)
    for refuse in (False, True):
        tried.clear()
        report = measurement.probe(f, worker)
        issue = report["attempts"][0]["failures"][0]
        assert tried == [89, 90] and report["measurements"] == 2
        assert issue.get("verified_panel_size") == (None if refuse else "90x55")
        assert f == original


def test_saved_dimensions_and_explicit_legend_are_authoritative(tmp_path):
    req = synthetic(tmp_path)["column"]
    _, f = make(req)
    spec = f["spec"]
    spec["layout"]["resolved_margins_mm"] = {"view:main": [19, 5.5, 4.5, 11]}
    ir = figure.compile_plot(f)
    assert ir["layout"]["panels"][0]["plot_mm"][0] == 19
    before = deepcopy(f)
    assert not clearance.advance(
        f,
        ir,
        [
            dict(
                code="crowded_curve_key",
                guide_id="guide:legend",
                view_id="view:main",
                wrap_width_mm=11,
            )
        ],
    )
    assert f == before


def test_inset_repair_roundtrip_and_policy(tmp_path, worker):
    from sciplot_core.current import project
    from sciplot_core.study import recipes

    req = near_axis(tmp_path)
    doc, f = make(req)
    measurement.probe(f, worker)
    p = tmp_path / "Paper.sciplot"
    gen = project.save(p, doc)
    saved, g = project.read(p)
    assert g == gen
    item = saved["figures"][0]
    assert figure.compile_plot(f) == figure.compile_plot(item)
    view = item["declaration"]["views"][-1]
    assert view["placement"]["resolved_padding_mm"] > 1.5
    recipe = recipes.view_recipe(view, item["declaration"], {k: {} for k in view["bindings"]})
    assert "resolved_padding_mm" not in recipe["placement"]
    req["views"][-1]["placement"]["resolved_padding_mm"] = 1
    with pytest.raises(ValueError, match="planner"):
        make(req)


def test_failed_optional_pass_counted_with_original_fallback(tmp_path, worker, monkeypatch):
    _, f = make(synthetic(tmp_path)["column"])
    old = deepcopy(f)
    real = worker.measure
    calls = []

    def measured(ir):
        calls.append(ir["ir_hash"])
        if len(calls) > 1:
            raise OSError("native failure")
        return real(ir)

    monkeypatch.setattr(worker, "measure", measured)
    monkeypatch.setattr(
        clearance,
        "targets",
        lambda *a, **kw: [dict(view_id="view:main", code="left_axis_ink", deficit_mm=0.7)],
    )
    result = measurement.probe(f, worker)
    assert result["measurements"] == len(calls) == 2 and result["failed_measurements"] == 1
    assert not result["attempts"][0]["failures"] and f == old


def test_fixed_category_grid_has_room_for_all_native_ticks(tmp_path, worker):
    from test_scale_and_ink import category

    (tmp_path / "prepared").mkdir()
    boxes = []
    for end in (30000, 54000, 125000, 1234000):
        ticks = [i * end / 4 for i in range(5)]
        req = category(tmp_path, "point", limits={"y": [0, end]}, ticks={"y": ticks})
        req["source"] = str(tmp_path / req["source"])
        _, f = make(req)
        before = figure.compile_plot(f)
        boxes.append(before["layout"]["panels"][0]["plot_mm"])
        qa = measurement.probe(f, worker)
        assert qa["dpi"] == 720 and not qa["attempts"][0]["failures"]
        assert figure.compile_plot(f) == before
        assert f["spec"]["views"][0]["axes"][1]["ticks"] == ticks
        ink = [item for item in qa["labels"] if item["id"] == "axis:main:y"]
        assert len(ink) == 1 + len(ticks)
        assert min(row["bounds_mm"][0] for row in ink) >= 0.8
    assert all(box == boxes[0] for box in boxes)
