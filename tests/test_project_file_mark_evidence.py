"""Direct scientific owner checks beneath the separate native UI click acceptance."""

from contextlib import closing
from statistics import mean, stdev

from jsonschema import Draft202012Validator
import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_document.schema import mark_reference_schema
from sciplot_core.panel_assembly.archive import hold_selected_page
from sciplot_core.panel_assembly.archive_selection import PageFigureReader
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_mark_evidence import mark_evidence
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session, saved_project_file_figure
from test_reviewed_paper_intake_native import intake_request, measured_fixture, staged_review, wire, _cli


def test_reference_schema_does_not_accept_a_display_label_or_generic_numeric_window():
    validator = Draft202012Validator(mark_reference_schema())
    exact = {"family":"curve","view_id":"view:main","layer_id":"layer:x","mark_id":"mark:x","index":0}
    assert validator.is_valid(exact)
    for additions in ({"label":"curve display text"}, {"index":-1}, {"index":True},
                      {"index":0,"columns":[0,1]}, {"family":"replicate"}):
        assert not validator.is_valid({**exact, **additions})


@pytest.mark.comprehensive
def test_exact_archive_mark_evidence_for_curve_replicate_and_scalar_after_offline_move(tmp_path):
    f = measured_fixture(tmp_path, 2)
    path, stage = tmp_path/"Measurement proof.sciplot", tmp_path/"Native intake"
    preview, *_ = staged_review(f, intake_request(f,path), stage)
    approved = _cli("task","group","resume",stage,"--review",
                    wire(tmp_path,"approve",{"review_id":preview["review_id"],"action":"approve"}))
    assert approved["status"] == "complete"
    pid = approved["result"]["project_id"]
    before_hashes = {p: file_sha256(p) for p in f["originals"]}

    def reference(item, family, mark_type, layer_index=0, **position):
        with project_file_read_session(path,logical=True) as session:
            _,document=saved_project_file_figure(session,item,logical=True)
            view=figure_spec(document)["views"][0]
            layer=view["layers"][layer_index]
            mark=next(mark for mark in layer["marks"] if mark["type"] == mark_type)
            return RevisionToken.of(document).to_payload(), {
                "family":family, "view_id":view["id"], "layer_id":layer["id"], "mark_id":mark["id"],**position}

    curve_rev, curve = reference("modulus","curve","line",index=1)
    bar_rev, bar = reference("strength","replicate","bar")
    scalar_rev, scalar = reference("field","scalar","scalar_grid",row=1,column=1)

    def read(token, selected, policy="current", project=pid, panel=None):
        return mark_evidence(path, expected_project_id=project, expected_revision=token,
                             policy=policy, reference=selected, panel=panel)

    current = read(curve_rev, curve)
    x,y = (current["evidence"]["coordinates"][axis] for axis in ("x","y"))
    point = current["evidence"]["point"]
    assert x["original"]["unit"] == "K" and x["mapped"]["unit"] == "°C"
    assert y["original"]["unit"] == "kPa" and y["mapped"]["unit"] == "MPa"
    assert x["original"]["column_index"] == 0 and y["original"]["column_index"] == 1
    assert x["original"]["sha256"]==y["original"]["sha256"]==before_hashes[f["originals"][3]]
    assert point["original"] == {"x":{"row_index":2,"value":274.15},"y":{"row_index":2,"value":-3.611}}
    assert point["mapped"] == pytest.approx({"x":1.0,"y":-.003611})
    assert point["displayed"] == point["mapped"]

    page = _cli("compose","archive-inspect",path,"--page","main")["page_token"]
    with project_file_read_session(path, logical=True) as session:
        saved = hold_selected_page(session, page, policy="current",
                                   reader=PageFigureReader(session, authenticate_native=False))
        ids = {panel["source"]["binding"]["plot_id"]: panel["id"] for panel in saved.document["panels"]}
    occurrence = {"expected_page": page, "panel_id": ids[curve_rev["plot_id"]]}
    selected = read(curve_rev, curve, panel=occurrence)
    assert selected["evidence"] == current["evidence"]
    assert selected["panel_occurrence"]["page_token"] == page
    assert selected["panel_occurrence"]["label"] == "c"
    assert selected["panel_occurrence"]["page_cell_mm"][0] > 160
    wrong_occurrence = {**occurrence, "panel_id": next(p for f, p in ids.items() if f != curve_rev["plot_id"])}
    with pytest.raises(EngineError, match="not the requested exact measured figure"):
        read(curve_rev, curve, panel=wrong_occurrence)

    with closing(PlotService()) as service:
        updated = service.intent(path, {"mode":"plan","plot_id":curve_rev["plot_id"],"base_revision":0,
                        "idempotency_key":"native-observed-mark-stale-control","expected_project_id":pid,
                        "expected_revision":curve_rev,"target_id":"axis:x","property":"axis.label",
                        "value":"Calibrated temperature (°C)"})
        new=service.intent(path,updated["apply_request"])
        assert new["revision"] == 1
    for original in f["originals"]:
        original.unlink()
    path = path.rename(tmp_path/"Relocated offline measurements.sciplot")
    before = file_sha256(path), path.stat().st_ino

    with pytest.raises(EngineError) as stale:
        read(curve_rev,curve)
    assert stale.value.reason_code == "project_file_mark_evidence_revision_conflict"
    assert read(curve_rev,curve,policy="exact")["evidence"] == current["evidence"]
    exact_panel = read(curve_rev, curve, policy="exact", panel=occurrence)
    assert exact_panel["evidence"] == current["evidence"]
    assert exact_panel["panel_occurrence"] == selected["panel_occurrence"]
    with pytest.raises(EngineError) as stale_panel:
        read(curve_rev, curve, panel=occurrence)
    assert stale_panel.value.reason_code == "project_file_mark_evidence_panel_conflict"
    with pytest.raises(EngineError) as forged_target:
        read(curve_rev,{**curve,"mark_id":bar["mark_id"]},policy="exact")
    assert forged_target.value.reason_code == "project_file_mark_evidence_target_not_found"
    with pytest.raises(EngineError) as wrong_project:
        read(curve_rev,curve,policy="exact",project="different")
    assert wrong_project.value.reason_code == "project_file_mark_evidence_project_conflict"

    grouped = read(bar_rev,bar)["evidence"]
    group, raw = grouped["group"], grouped["points"]
    included = [record["value"] for record in raw if record["status"] == "measured"]
    assert len(raw) == 4 and len(included) == group["n"] == 3 and group["missing_n"] == 1
    assert group["mean"] == mean(included) and group["sample_sd"] == pytest.approx(stdev(included))
    assert grouped["source"]["sha256"] == before_hashes[f["originals"][4]]
    assert all(p["column_index"] == 2 for p in raw) and group["unit"] == "MPa"

    blank = read(scalar_rev,scalar)["evidence"]
    hole = read(scalar_rev,{**scalar,"row":2,"column":3})["evidence"]
    assert blank["cell"]["status"] == "blank_z" and blank["cell"]["raw"]["z"] is None
    assert blank["cell"]["source_row_index"] is not None and blank["edges"] == {"x":[.5,1.5],"y":[.5,1.5]}
    assert hole["cell"]["status"] == "unobserved" and hole["cell"]["source_row_index"] is None
    assert hole["cell"]["raw"] is None
    assert blank["columns"]["z"]["unit"] == "Pa" and hole["source"]["sha256"]==before_hashes[f["originals"][4]]
    assert (file_sha256(path),path.stat().st_ino)==before
