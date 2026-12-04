"""A compensating archive generation either adopts every selected member or none."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.project_lifecycle import project_file, project_file_transfer
from sciplot_core.project_lifecycle.errors import EngineError


@pytest.mark.comprehensive
def test_compensating_save_rejects_a_stale_page_and_recovers_an_actual_lost_rename(tmp_path, capfd, monkeypatch):
    def cli(*parts):
        status = main([*map(str,parts),"--json"])
        value = json.loads(capfd.readouterr().out)
        assert status==0,value
        return value

    def wire(value):
        path = tmp_path/"request.json"
        path.write_text(json.dumps(value))
        return path

    def fence(file):
        return file_sha256(file),file.stat().st_ino

    def revise_page(path, operations, revision=None):
        return cli("compose","archive-apply",path,"--page","main","--operations",json.dumps(operations),
                   *(("--expected-revision",revision) if revision is not None else ()))

    first,bad=(tmp_path/name for name in ("trusted.csv","wrong.csv"))
    for path,y in ((first,11),(bad,15)):
        path.write_text(f"Time,Force\ns,N\n0,21\n1,{y}\n3,14\n5,18\n")
    archive=tmp_path/"Paper.sciplot"
    made=cli("task","create",first,"--x","time","--y","force","--project-file",archive,
             "--task-dir",tmp_path/"Initial","--full")["result"]
    good=made["revision_token"]
    revise_page(archive,[{"op":"create_page","name":"Main","rows":1,"columns":1,"width_mm":120,"height_mm":85},
        {"op":"add_figure","id":"main-data","plot_id":good["plot_id"],"row":0,"column":0}])
    old_page=cli("compose","archive-inspect",archive,"--page","main")["page_token"]
    head=cli("plot","open",archive,"--figure",good["plot_id"],"--direct")
    layer,=(key for key,v in head["edit_targets"].items() if v["kind"]=="layer")
    args=("plot","replace-series-source",archive,bad,"--plot-id",good["plot_id"],"--revision",0,
          "--expected-generation",head["generation"],"--x-column",0,"--y-column",1,"--layer-id",layer,"--direct")
    proposal=cli(*args)["apply_request"]
    wrong=cli(*args,"--apply","--plan-id",proposal["plan_id"],"--source-sha256",proposal["source_sha256"])["revision_token"]
    revise_page(archive,[{"op":"set_page","width_mm":144,"height_mm":90},
                        {"op":"rebind_figure","id":"main-data","expected_plot_revision":1}],0)
    current_page=cli("compose","archive-inspect",archive,"--page","main")["page_token"]
    observed = cli("plot","open",archive,"--figure",good["plot_id"],"--direct")
    selector = {"target":layer,"window":{"min":1,"max":5,"unit":"s"},"polarity":"minimum"}
    def measurements(token):
        with closing(PlotService()) as service:
            return service.open(archive,good["plot_id"],description={**selector,"scope":"observed_peaks",
                "expected_project_id":made["project_id"],"expected_revision":token})
    original_measurement = measurements(wrong)
    peak, = original_measurement["candidates"]
    annotation = {"mode":"plan","plot_id":good["plot_id"],"base_revision":wrong["revision"],
        "idempotency_key":"mark-measured-peak","property":"annotation.peak","target_id":"annotation:observed",
        "value":{"op":"add","selector":selector,"candidate_id":peak["candidate_id"],
                 "text":"Measured minimum","offset_mm":[0,-5]},
        "expected_project_id":made["project_id"],"expected_revision":wrong,"expected_generation":observed["generation"]}
    planned = cli("plot","intent",archive,"--request",wire(annotation),"--direct")
    annotated = cli("plot","intent",archive,"--request",wire(planned["apply_request"]),"--direct")["revision_token"]
    assert annotated["scientific_hash"] != wrong["scientific_hash"]
    annotated_measurement = measurements(annotated)
    assert annotated_measurement["coordinates"] == original_measurement["coordinates"]
    assert [x["y"] for x in annotated_measurement["candidates"]] == [peak["y"]]
    current_generation = cli("project","catalog",archive)["generation"]
    first.unlink()
    bad.unlink()
    request={"version":3,"recipient":str(archive),"expected_project_id":made["project_id"],
        "expected_generation":current_generation,"transfer_key":"correct-exact-science",
        "figures":[{"label":"Original","current":annotated,"restore":good,"appearance":"exact_old"}],
        "pages":[{"current":current_page,"restore":old_page,"rebinds":[{"panel_id":"main-data","plot_id":good["plot_id"]}]}]}
    saved_fence=fence(archive)
    forged=deepcopy(request)
    forged["pages"][0]["restore"]["generation"]="wrong-generation"
    with pytest.raises(EngineError):
        project_file_transfer.review(forged,tmp_path/"Wrong")
    assert fence(archive)==saved_fence and not (tmp_path/"Wrong").exists()
    stage_native=project_file_transfer.stage_review_previews
    emitted=[]
    def last_fails(session,items,stage):
        emitted.append(len(items))
        if len(emitted)==2:
            raise EngineError("synthetic_last_native_failure","Injected failure in the final reviewed figures/pages.")
        return stage_native(session,items,stage)
    with monkeypatch.context() as hook:
        hook.setattr(project_file_transfer,"stage_review_previews",last_fails)
        with pytest.raises(EngineError,match="Injected failure"):
            project_file_transfer.review(request,tmp_path/"Failed")
    assert emitted==[2,2] and fence(archive)==saved_fence and not (tmp_path/"Failed").exists()

    ticket=tmp_path/"Review"
    reviewed=project_file_transfer.review(request,ticket)
    key=reviewed["review_id"]
    assert len(reviewed["previews"])==2 and fence(archive)==saved_fence
    preview=Path(reviewed["previews"][-1]["path"])
    proof=preview.read_bytes()
    preview.write_bytes(proof+b"tampered")
    with pytest.raises(EngineError,match="changed"):
        project_file_transfer.approve(ticket,key)
    assert fence(archive)==saved_fence
    preview.write_bytes(proof)
    prior=archive.rename(tmp_path/"Exact retained receiver.sciplot")
    archive.write_bytes(prior.read_bytes())
    revise_page(archive,[{"op":"set_page","width_mm":146,"height_mm":93}],1)
    competing=fence(archive)
    with pytest.raises(EngineError,match="receiving project changed"):
        project_file_transfer.approve(ticket,key)
    assert fence(archive)==competing
    archive.unlink()
    prior.rename(archive)  # Only this isolated test fixture.
    replace=project_file._publish
    observed=[]
    def lost(path,stage,candidate,baseline,*,before_replace=None):
        observed.append(path)
        replace(path,stage,candidate,baseline,before_replace=before_replace)
        raise project_file.ProjectFileSaveUnconfirmed(candidate.receipt)
    def denied(path,stage,candidate,baseline,*,before_replace=None):
        raise OSError("Synthetic fencing error before rename.")
    with monkeypatch.context() as hook:
        hook.setattr(project_file,"_publish",denied)
        with pytest.raises(OSError,match="before rename"):
            project_file_transfer.approve(ticket,key)
    assert fence(archive)==saved_fence
    with monkeypatch.context() as hook:
        hook.setattr(project_file,"_publish",lost)
        with pytest.raises(EngineError,match="Look up this exact"):
            project_file_transfer.approve(ticket,key)
    assert observed==[archive.resolve()] and fence(archive)!=saved_fence
    stored=fence(archive)
    moved=archive.rename(tmp_path/"Relocated corrected paper.sciplot")
    result=project_file_transfer.inspect(ticket,recipient=moved)["result"]
    assert result==project_file_transfer.approve(ticket,key,recipient=moved)["result"]
    assert fence(moved)==stored and result["figures"][0]["revision_token"]["scientific_hash"]==good["scientific_hash"]
    assert result["pages"][0]["page_token"]["revision"]==2

    def figure(label, token, *, superseded=False):
        return {"kind":"figure","policy":"exact","label":label.replace(" ","_"),"plot_id":good["plot_id"],
            "expected_revision":token,"formats":["pdf","tiff_300","source_data"],
            **({"history_role":"superseded"} if superseded else {})}
    output, state = tmp_path/"Published correction", tmp_path/"Issue review"
    paper = {"version":1,"mode":"review","title":"Measurement recovery","project_file":str(moved),
             "expected_project_id":made["project_id"],"out":str(output),"recovery_key":"correct-exact-science"}
    for token in (wrong, annotated):
        paper["items"] = [figure("Unmarked withdrawn science",token)]
        assert main(["task","paper","start","--request",str(wire(paper)),"--paper-dir",str(state),"--json"]) != 0
        assert "paper_superseded_label_required" in capfd.readouterr().out
        assert not state.exists() and not output.exists() and fence(moved)==stored
    corrected = result["figures"][0]["revision_token"]
    paper["items"] = [figure("Reviewed correction",corrected),figure("Trusted before",good),
                      figure("Withdrawn before annotation",wrong,superseded=True),
                      figure("Withdrawn after annotation",annotated,superseded=True)]
    approved = cli("task","paper","start","--request",str(wire(paper)),"--paper-dir",state)
    assert cli("task","paper","approve",state,"--review-id",approved["review_id"])["status"]=="complete"
    names = [member.name for member in output.iterdir()]
    assert len(names)==12 and sum("superseded_" in name for name in names)==6 and fence(moved)==stored
