"""The choice of measured coordinates precedes styling and all native drawing."""

from pathlib import Path

import pytest

from sciplot_core.current import project, service, width_repair
from sciplot_core.current.dialogue import handle
from sciplot_core.current.session import Session

RULE = "rheology_frequency_sweep"


@pytest.fixture
def sweep(tmp_path):
    source = tmp_path / "sweep.csv"
    source.write_text(
        "omega (rad/s),Frequency / Hz,G′ (Pa),G″ / kPa\n1,0.16,30,0.05\n10,1.6,234,0.06\n"
    )
    return dict(rule_id=RULE, source=str(source), x=0, y=3)


def test_plan_reports_exact_panel_dimensions(sweep):
    request = dict(sweep, panel_size="89.375x54.75")
    (panel,) = handle("-", dict(op="plan", figures=[request]))["figures"]
    assert (panel["width_mm"], panel["height_mm"]) == (89.375, 54.75)


def test_guide_from_headers_can_drive_authoring(sweep):
    answer = handle("-", dict(op="guide", x="Frequency / Hz", y="G″ / kPa"))
    assert answer["rule_id"] == RULE
    fig = dict(answer["template"], source=sweep["source"])
    plan = handle("-", dict(op="plan", figures=[fig]))
    (fact,) = plan["figures"]
    assert [answer[k] for k in ("x", "y", "marks")] == [fact[k] for k in ("x", "y", "marks")]
    assert fact["bindings"][0]["x"] == [1, "Frequency / Hz"]
    assert answer["y"]["label"] == "G″ (kPa)"
    assert "template" not in handle("-", dict(op="guide", rule_id=RULE))


def test_grouped_issues_never_enter_renderer(tmp_path, sweep, monkeypatch):
    def unexpected(*args):
        pytest.fail("No rendering before all bindings pass")

    monkeypatch.setattr(width_repair, "render", unexpected)
    rows = [
        sweep,
        dict(rule_id=RULE, source=sweep["source"]),
        dict(sweep, x_label="f (Hz)", y_label="G′ (kPa)"),
        dict(sweep, x_unit="Hz", y_quantity="g1"),
    ]
    report = handle("-", dict(op="plan", figures=rows))
    assert not report["ready"] and "plan" not in report
    findings = {(v["panel"], v["field"]): v for v in report["issues"]}
    assert len(findings) == 6
    assert findings[2, "x"]["columns"][1] == [1, "Frequency / Hz"]
    assert findings[2, "y"]["count"] == 2
    assert findings[3, "x_label"]["expected"] == "ω (rad s⁻¹)"
    assert findings[3, "y_label"]["expected"] == "G″ (kPa)"
    assert findings[4, "x"]["message"] and findings[4, "y"]["message"]
    out = tmp_path / "empty"
    with pytest.raises(ValueError) as error:
        handle("-", dict(op="draw", figures=rows, out=str(out)))
    assert error.value.issues == report["issues"] and not out.exists()


def test_unknown_is_not_a_default_or_a_wrong_unit(tmp_path):
    table = tmp_path / "anonymous.csv"
    table.write_text("X (Hz),Y (Pa)\n1,2\n10,4\n")
    fig = dict(rule_id=RULE, source=str(table), x=0, y=1)
    plan = handle("-", dict(op="plan", figures=[fig]))
    assert {i["field"] for i in plan["issues"]} == {"x_quantity", "y_quantity"}
    assert all("quantity" not in i for i in plan["issues"])
    confirmed = dict(fig, x_quantity="frequency", y_quantity="g2")
    ready = handle("-", dict(op="plan", figures=[confirmed]))
    assert ready["figures"][0]["y"]["label"] == "G″ (Pa)"


def test_plan_declares_and_pins_saved_phase_limit(tmp_path):
    source = tmp_path / "ph.csv"
    source.write_text("omega (rad/s),phase (°)\n1,15\n10,80\n")
    fig = dict(rule_id=RULE, source=str(source), x=0, y=1)
    path = tmp_path / "style.sciplot"
    created = service.create(dict(project_file=path, figures=[dict(fig, phase_range_deg=[0, 90])]))
    from sciplot_core.current.preferences import remember

    policy = remember(
        path,
        dict(
            mode="plan",
            plot_id=created["plot_id"],
            expected_generation=created["generation"],
            fields=["phase_range_deg"],
        ),
    )
    remember(path, policy["apply_request"])
    plan = handle(path, dict(op="plan", figures=[fig]))
    assert plan["figures"][0]["applied"] == {"phase_range_deg": [0, 90]}
    source.write_text("omega (rad/s),phase (°)\n1,15\n10,95\n")
    (issue,) = handle(path, dict(op="plan", figures=[fig]))["issues"]
    assert issue["origin"] == "preference" and issue["value"] == [0, 90]
    assert issue["field"] == "phase_range_deg"
    assert handle(path, dict(op="plan", figures=[dict(fig, phase_range_deg="auto")]))["ready"]


@pytest.mark.parametrize("change", ["source", "request", "script", "reference"])
def test_stateless_plan_is_bound_to_inputs(tmp_path, sweep, change):
    script = tmp_path / "analysis.py"
    script.write_text("raise SystemExit()")
    path = tmp_path / "reference.sciplot"
    service.create(dict(project_file=path, figures=[sweep]))
    request = dict(figures=[sweep], script=str(script))
    first = handle(path, dict(op="plan", **request))["plan"]
    assert handle(path, dict(op="plan", **request))["plan"] == first
    if change == "request":
        sweep["marker_size_pt"] = 2.2
    elif change == "script":
        script.write_text("raise ValueError()")
    elif change == "reference":
        doc, gen = project.read(path)
        doc["figures"][0]["name"] = "changed"
        project.save(path, doc, gen)
    else:
        p = Path(sweep["source"])
        p.write_text(p.read_text().replace("0.05", "0.06"))
    out = tmp_path / "gallery"
    with pytest.raises(project.Conflict):
        handle(path, dict(op="draw", **request, plan=first, out=str(out)))
    assert not out.exists()


def test_stream_address_isolated_and_receipt_reusable(sweep, tmp_path):
    session = Session("-")
    key = session.request(dict(op="plan", figures=[sweep]))["plan"]
    req = dict(op="draw", plan=key, out=str(tmp_path / "copy"))
    with pytest.raises(ValueError):
        Session("-").request(req)
    with pytest.raises(ValueError):
        session.request(dict(req, figures=[sweep]))
    sweep["y"] = 2
    receipt = session.request(req)
    assert receipt["figures"][0]["axes"][-1] == "G″ (kPa)"
    assert (tmp_path / "copy" / "01.pdf").is_file()
    state = session.request(dict(op="get", ref=receipt["ref"], fields=["y.label"]))
    assert state["fields"]["y.label"] == "G″ (kPa)"
    with pytest.raises(FileExistsError):
        session.request(req)


def test_late_source_change_rolls_back_batch(sweep, tmp_path, monkeypatch):
    original = width_repair.render

    def intervene(*args):
        report = original(*args)
        Path(sweep["source"]).write_text("changed after binding")
        return report

    monkeypatch.setattr(width_repair, "render", intervene)
    with pytest.raises(project.Conflict):
        handle("-", dict(op="draw", figures=[sweep], out=str(tmp_path / "dest")))
    assert list(tmp_path.iterdir()) == [Path(sweep["source"])]


def test_typed_columns_beat_generic_placeholders(tmp_path):
    table = tmp_path / "sweep.csv"
    table.write_text("X,ω (rad/s),Y,G″ (Pa)\n1,2,3,4\n5,6,7,8\n")
    fig = dict(rule_id=RULE, source=str(table), x="omega", y="g2")
    (fact,) = handle("-", dict(op="plan", figures=[fig]))["figures"]
    (col,) = fact["bindings"]
    assert col["x"] == [1, "ω (rad/s)"] and col["y"] == [3, "G″ (Pa)"]
    assert "warnings" not in fact
    table.write_text("X,ω (rad/s),Y,G″ (Pa),G'' (Pa)\n1,2,3,4,5\n5,6,7,8,9\n")
    (issue,) = handle("-", dict(op="plan", figures=[fig]))["issues"]
    assert issue["field"] == "y"


def test_adjust_once_and_check_the_actual_result(tmp_path, sweep):
    session = Session("-")
    made = session.request(dict(op="draw", figures=[sweep], out=str(tmp_path / "drawn")))
    saved = tmp_path / "drawn" / made["project"]
    first = saved.read_bytes()
    before = service.inspect(saved)
    Path(sweep["source"]).unlink()
    req = dict(op="adjust", ref=made["ref"], out=str(tmp_path / "edited"), watch={"s1": [10]})
    with pytest.raises(ValueError):
        session.request(dict(req, edits={"y.label": "G′ (kPa)"}))
    assert not (tmp_path / "edited").exists()
    result = session.request(dict(req, edits={"s1.size": 1.65, "s1.every": 1}))
    assert result["points"] == {"s1": ["drawn"]}
    assert set(p.name for p in (tmp_path / "edited").iterdir()) == {
        "figure.pdf",
        "Paper.sciplot",
    }
    edit = session.request(dict(op="get", ref=result["ref"], fields=["s1.size"]))
    assert edit["fields"]["s1.size"] == 1.65
    assert saved.read_bytes() == first
    after = service.inspect(tmp_path / "edited" / result["project"])
    assert before["scientific_hash"] == after["scientific_hash"]
    assert before["presentation_hash"] != after["presentation_hash"]
