"""Independent native plans, collision witnesses and atomic publication failure."""

from copy import deepcopy

import pytest

from sciplot_core.current import project, width_repair
from sciplot_core.current.planning import prepare as handle
from sciplot_core.plot_backends.managed import Renderer
from test_view_graph import synthetic


@pytest.fixture(scope="module")
def worker():
    with Renderer() as renderer:
        yield renderer


def plan(req, worker):
    return handle("-", dict(op="plan", figures=[req]), renderer=worker)


def test_native_fixed_measurement_and_receipt(tmp_path, worker):
    req = synthetic(tmp_path)["zoom"]
    count = worker.panels
    report = plan(req, worker)
    assert report["ready"] and worker.panels == count + 1
    m = report["figures"][0]["measurement"]
    assert m["measurements"] == m["candidate_limit"] == 1
    assert m["stage"] == "native_measurement" and m["dpi"] == 720
    assert m["minimum_mm"] > 1.5
    assert {r["kind"] for r in m["pairs"]} >= {"axis", "mark", "legend", "sibling", "text"}
    assert all(k["deficit_mm"] == 0 for k in m["pairs"])
    assert any(k["width_mm"] > 5 and k["text"] == "Control" for k in m["labels"])
    assert all(k["view_id"] and k["id"] for k in m["labels"])
    assert not list(tmp_path.glob("*.sciplot")) and not list(tmp_path.glob("*.pdf"))
    out = tmp_path / "draw"
    result = handle(
        "-", dict(op="draw", figures=[req], plan=report["plan"], out=str(out)), renderer=worker
    )
    final = result["figures"][0]["measurement"]
    assert final["stage"] == "verified_export"
    assert final["pairs"] == m["pairs"] and final["ir_hash"] == m["ir_hash"]
    assert worker.panels == count + 2
    assert (out / "Paper.sciplot").is_file()


def test_deficits_and_no_publication(tmp_path, worker):
    req = synthetic(tmp_path)["hidden"]
    req["views"][-1]["placement"]["anchor"] = "top-right"
    report = plan(req, worker)
    assert not report["ready"] and "plan" not in report
    collisions = report["issues"][0]["failures"]
    assert any(
        row.get("kind") == "legend" and row["deficit_mm"] > 0 and row["other_id"] == "guide:legend"
        for row in collisions
    )
    path = tmp_path / "blocked"
    with pytest.raises(ValueError):
        handle("-", dict(op="draw", out=str(path), figures=[req]), renderer=worker)
    assert not path.exists()


def test_measurement_changes_atomic(tmp_path, worker, monkeypatch):
    req = synthetic(tmp_path)["hidden"]
    report = plan(req, worker)
    out = tmp_path / "changed"
    original = width_repair.render

    def changed(*args, **kwargs):
        evidence = original(*args, **kwargs)
        evidence["measurement"]["minimum_mm"] += 0.01
        return evidence

    monkeypatch.setattr(width_repair, "render", changed)
    with pytest.raises(project.Conflict, match="geometry"):
        handle(
            "-", dict(op="draw", out=str(out), figures=[req], plan=report["plan"]), renderer=worker
        )
    assert not out.exists()
    source = tmp_path / "curve.csv"
    source.write_text(source.read_text().replace("0,62", "0,63"))
    with pytest.raises(project.Conflict, match="inputs"):
        handle(
            "-", dict(op="draw", out=str(out), figures=[req], plan=report["plan"]), renderer=worker
        )
    assert not out.exists()


def test_auto_corners_and_best_failure(tmp_path, worker):
    req = synthetic(tmp_path)["double"]
    req["views"][1]["placement"]["anchor"] = "auto"
    result = plan(req, worker)
    assert result["ready"], result
    match = result["figures"][0]["measurement"]
    assert match["candidate_limit"] == 4 and match["selected"] == 1
    assert len(match["attempts"]) == 2 and match["measurements"] == 1
    out = tmp_path / "out"
    handle("-", dict(op="draw", figures=[req], plan=result["plan"], out=str(out)), renderer=worker)
    doc, _ = project.read(out / "Paper.sciplot")
    place = doc["figures"][0]["spec"]["views"][1]["placement"]
    assert place["resolved_anchor"] == "bottom-left"
    too_big = synthetic(tmp_path)["hidden"]
    too_big["views"][-1]["placement"].update(anchor="auto", size_mm=[56, 47])
    r = plan(too_big, worker)
    m = r["figures"][0]["measurement"]
    assert not r["ready"] and m["candidate_limit"] == m["measurements"] == len(m["attempts"]) == 4
    failed = m["attempts"][m["selected"]]["failures"]
    assert failed == r["issues"][0]["failures"]
    assert any(
        i.get("kind") == "mark"
        and i["semantic_id"] == "view:bar"
        and i["other_id"].startswith("layer:main:")
        and i["deficit_mm"] > 0
        for i in failed
    )


def test_repeated_plan_no_mutation(tmp_path, worker):
    req = synthetic(tmp_path)["hidden"]
    original = deepcopy(req)
    a, b = plan(req, worker), plan(req, worker)
    assert a == b and a["ready"] and original == req


def test_colliding_fixed_slots_return_owners(tmp_path, worker):
    req = synthetic(tmp_path)["double"]
    req["views"][1]["placement"]["anchor"] = "bottom-right"
    count = worker.panels
    report = plan(req, worker)
    assert not report["ready"] and "plan" not in report and worker.panels == count
    collisions = report["issues"][0]["failures"][0]["issues"]
    conflict = next(row for row in collisions if row["code"] == "panel_overlap")
    assert {conflict["semantic_id"], conflict["other_id"]} == {"view:probe", "view:bar"}
    assert conflict["threshold_mm"] == 0 and conflict["deficit_mm"] == -conflict["gap_mm"] > 0


def test_break_internal_frame_and_native_spacing(tmp_path, worker):
    from test_view_graph import make
    from sciplot_core.current import figure

    req = synthetic(tmp_path)["break"]
    _, fig = make(req)
    ir = figure.compile_plot(fig)
    frames = {v["id"]: v["container"]["frame_sides"] for v in ir["views"]}
    assert frames["view:main"]["left"] and frames["view:lower"]["left"]
    assert not frames["view:main:segment:1"]["left"]
    r = plan(req, worker)
    assert r["ready"]
    gaps = r["figures"][0]["measurement"]["pairs"]
    assert len(gaps) == 3 and all(row["gap_mm"] >= row["threshold_mm"] for row in gaps)
