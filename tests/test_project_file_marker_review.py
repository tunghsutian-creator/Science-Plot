"""Exercise the native presentation transaction with measured inputs and exact page pins."""

from copy import deepcopy

import pytest


@pytest.mark.comprehensive
def test_marker_review_saves_only_selected_page_pins_and_can_be_cancelled(tmp_path):
    import pymupdf

    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.errors import EngineError
    from sciplot_core.project_lifecycle.project_file_append import project_file_create_xy
    from sciplot_core.project_lifecycle.project_file_summary import project_file_summary
    from sciplot_core.project_lifecycle.project_file_transfer import approve, cancel, review
    from sciplot_core.task_semantic_contract import validate_intent
    from sciplot_core.task_semantic_creation import build_managed_request, prepare_plan

    source = tmp_path / "Measured heat flow.csv"
    x = [15, 25, 31, *(38 + i * .03 for i in range(18)), 45, 53, 71, 87, 94]
    source.write_text("Temperature,Heat Flow\nC,W/g\nMeasured,Measured\n" + "".join(
        f"{value:.6f},{'' if value == 53 else 0.5 if 38 <= value < 39 else i / 23}\n" for i, value in enumerate(x)
    ))
    path = tmp_path / "One project.sciplot"
    project = {"project_file": str(path)}
    intent = validate_intent({"rule_id": "ordinary_xy", "x": {"quantity": "temperature"},
                              "y": {"quantity": "heat_flow"}})
    plan = prepare_plan([source], intent)
    assert not plan["decisions"]
    wire = build_managed_request({"request": {**project, "intent": intent}, "semantic_plan": plan,
                                  "semantic_choices": {}, "task_dir": str(tmp_path / "task"),
                                  "intent_revision": 1})
    saved = project_file_create_xy(path, wire, capabilities=COMPATIBILITY_CAPABILITIES)
    plot, project_id = saved["plot_id"], saved["project_id"]

    def page(name):
        return compose({**project, "action": "archive-inspect", "page_id": name})

    for name, width in (("wide", 185), ("narrow", 89), ("uncoupled", 128)):
        compose({**project, "action": "archive-apply", "page_id": name, "expected_revision": None,
                 "operations": [{"op": "create_page", "name": name, "rows": 1, "columns": 1,
                                 "width_mm": width, "height_mm": 112},
                                {"op": "add_figure", "id": "measured", "row": 0, "column": 0, "plot_id": plot}]})
    unselected = page("uncoupled")["page_token"]
    source.unlink()

    def request(value, key, names):
        current = project_file_summary(path, plot)
        prop = "style.point.marker_density"
        layer, = [k for k, t in current["edit_targets"].items() if prop in t["properties"]]
        return {"version": 5, "recipient": str(path), "expected_project_id": project_id,
                "expected_generation": current["generation"], "transfer_key": key,
                "figures": [{"label": "Measured", "expected_revision": current["revision_token"],
                             "edits": [{"target_id": layer, "property": prop, "value": value}]}],
                "page_rebinds": [{"expected_page": page(n)["page_token"],
                                  "panels": [{"panel_id": "measured", "recipient_plot_id": plot}]} for n in names]}

    def signature():
        return file_sha256(path), path.stat().st_ino

    before = signature()
    valid = request("physical", "qualified-markers", ("wide", "narrow"))
    invalid = deepcopy(valid)
    invalid["figures"][0]["edits"][0]["target_id"] = "layer:nonmeasured"
    with pytest.raises(EngineError) as error:
        review(invalid, tmp_path / "invalid")
    assert error.value.reason_code == "project_file_marker_review_unsupported_layer"
    assert not (tmp_path / "invalid").exists() and signature() == before

    staged = tmp_path / "review"
    pending = review(valid, staged)
    assert pending["status"] == "needs_review" and signature() == before
    assert len(pending["previews"]) == 3
    for item in pending["previews"]:
        for which in ("before_path", "path"):
            with pymupdf.open(item[which]) as native:
                assert native[0].get_drawings()
        assert item["sha256"] != item["before_sha256"]
    applied = approve(staged, pending["review_id"])
    assert applied["status"] == "complete" and signature() != before
    revision, = applied["result"]["figures"]
    original = valid["figures"][0]["expected_revision"]
    current = revision["revision_token"]
    assert current["revision"] == original["revision"] + 1
    assert current["scientific_hash"] == original["scientific_hash"]
    assert not applied["result"]["originals"]
    assert {r["page_token"]["page_id"] for r in applied["result"]["pages"]} == {"wide", "narrow"}
    assert {r["page_id"]: r["action"] for r in applied["result"]["marker_review"]["impact"]} == {
        "wide": "rebind", "narrow": "rebind", "uncoupled": "retain_historical_pin"}
    historical = page("uncoupled")
    assert historical["source_validation"] == "stale"
    assert historical["page_token"]["member_sha256"] == unselected["member_sha256"]
    after = signature()
    assert approve(staged, pending["review_id"])["result"] == applied["result"]
    assert signature() == after

    stale = tmp_path / "old-pin"
    with pytest.raises(EngineError) as error:
        review(request("manual", "reject-old-pin", ("uncoupled",)), stale)
    assert error.value.reason_code == "project_file_marker_review_stale_page_pin"
    assert not stale.exists() and signature() == after

    cancelled = tmp_path / "cancel"
    reverse = review(request("manual", "test-cancel", ("wide", "narrow")), cancelled)
    assert reverse["status"] == "needs_review" and signature() == after
    assert cancel(cancelled, reverse["review_id"])["status"] == "cancelled"
    assert signature() == after
