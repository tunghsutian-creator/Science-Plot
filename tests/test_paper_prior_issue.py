"""One revised physical manuscript can carry its exact issued pages forward."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

import pytest

from sciplot_core.panel_assembly import native
from sciplot_core.task_paper_prior_issue import _require_pdf_bound_rows
from sciplot_core.task_storage import load_paper_checkpoint, save_paper_checkpoint
from test_paper_portfolio_atomicity import tiny_paper


@pytest.mark.comprehensive
def test_issue_carries_only_complete_exact_pages_and_owns_sealed_restart_bytes(tmp_path,capsys,monkeypatch):
    archive,pid,_,main,_,_,invoke,layout,_,_ = tiny_paper(tmp_path,capsys)
    plot = invoke("compose","archive-inspect",archive,"--page","main")["panels"][0]["source"]["binding"]["plot_id"]
    layout("si",[{"op":"create_page","name":"Main","rows":1,"columns":1,"width_mm":108,"height_mm":83},
                 {"op":"add_figure","id":"independent","plot_id":plot,"row":0,"column":0}])
    formats = ["pdf","tiff_300","source_data"]
    def selected(page,label,policy="current"):
        return {"kind":"page","policy":policy,"label":label,"formats":formats,
                "expected_page":invoke("compose","archive-inspect",archive,"--page",page)["page_token"]}
    prior_main,prior_si = selected("main","First_Main"),selected("si","First_SI")
    lineage = {"version":1,"mode":"review","project_file":str(archive),"expected_project_id":pid,
               "title":"Original issue","out":str(tmp_path/"Original"),"items":[prior_main,prior_si]}
    original_state = tmp_path/"Original receipt"
    def start(request,where,code=0):
        wire = tmp_path/"selected-paper.json"
        wire.write_text(json.dumps(request))
        return invoke("task","paper","start","--request",wire,"--paper-dir",where,code=code)
    def approve(where,review,*args):
        return invoke("task","paper","approve",where,"--review-id",review,*args)
    initial = start(lineage,original_state)
    pending = {"paper_dir":str(original_state),"review_id":initial["review_id"]}
    own = selected("si","Adopted_SI")|{"reuse_from":{"page_id":"si","prior_label":"First_SI"}}
    request = {**lineage,"title":"Amended issue","out":str(tmp_path/"Amended"),
               "reuse_issue":pending,"items":[selected("main","Amended_Main"),own]}
    state = tmp_path/"Amended receipt"
    assert start(request,state,code=1)["reason_code"]=="paper_prior_issue_invalid"
    original = approve(original_state,initial["review_id"])
    prior_bytes = {x["format"]:Path(x["path"]).read_bytes() for x in original["result"]["items"][1]["exports"]}
    layout("main",[{"op":"set_page","width_mm":176,"height_mm":93}],main["revision"])
    request["items"][0] = selected("main","Amended_Main")
    request["items"].append({**prior_main,"policy":"exact","label":"Prior_Main",
                             "reuse_from":{"page_id":"main","prior_label":"First_Main"}})
    scope=archive.read_bytes()
    events=[]
    actual=native._reflow_managed_head
    def tally(root,head,dest,*args,**kwargs):
        events.append(head["document"]["plot_id"])
        return actual(root,head,dest,*args,**kwargs)
    monkeypatch.setattr(native,"_reflow_managed_head",tally)
    wrong = deepcopy(request)
    wrong["reuse_issue"]["review_id"] = "0"*64
    assert start(wrong,state,code=1)["reason_code"]=="paper_prior_issue_invalid"
    wrong = deepcopy(request)
    wrong["items"][1]["reuse_from"]["prior_label"] = "First_Main"
    assert start(wrong,state,code=1)["reason_code"]=="paper_prior_issue_page_mismatch"
    wrong = deepcopy(request)
    wrong["items"][0]["reuse_from"] = {"page_id":"main","prior_label":"First_Main"}
    assert start(wrong,state,code=1)["reason_code"]=="paper_prior_issue_page_mismatch"
    wrong = deepcopy(request)
    wrong["items"][1]["formats"]=["pdf"]
    assert start(wrong,state,code=1)["reason_code"]=="paper_prior_issue_scope"

    prior_json = original_state/"paper.json"
    seal_bytes = prior_json.read_bytes()
    altered = load_paper_checkpoint(original_state)
    altered["publication"]["result"]["items"][1]["panels"][0]["revision_token"]["revision"] += 1
    save_paper_checkpoint(original_state,altered)  # A valid state hash is not the previous approved review ID.
    assert start(request,state,code=1)["reason_code"]=="paper_prior_issue_invalid"
    prior_json.write_bytes(seal_bytes)
    specimen = Path(original["result"]["items"][1]["exports"][0]["path"])
    saved = specimen.read_bytes()
    specimen.write_bytes(saved+b"bad")
    assert start(request,state,code=1)["reason_code"]=="paper_prior_issue_artifacts"
    specimen.unlink()
    target = tmp_path/"Bytes outside issue.pdf"
    target.write_bytes(saved)
    specimen.symlink_to(target)
    assert start(request,state,code=1)["reason_code"]=="paper_prior_issue_artifacts"
    specimen.unlink()
    specimen.write_bytes(saved)
    assert not events and not state.exists() and not Path(request["out"]).exists() and archive.read_bytes()==scope

    reviewed = start(request,state)
    assert reviewed["status"]=="needs_review" and len(events)==1
    assert [row["artifact_origin"]["kind"] for row in reviewed["items"]]==["native","prior_issue","prior_issue"]
    adopted = reviewed["items"][1]
    assert adopted["artifact_origin"]=={"kind":"prior_issue","review_id":initial["review_id"],"page_id":"si",
                                       "prior_label":"First_SI"}
    assert adopted["expected_page"]["member_sha256"]==prior_si["expected_page"]["member_sha256"]
    renamed = archive.rename(tmp_path/"Relocated manuscript.sciplot")
    old_issued = Path(lineage["out"]).rename(tmp_path/"Intentionally offline issue")
    original_state.rename(tmp_path/"Intentionally offline receipt")
    completed=approve(state,reviewed["review_id"],"--project-file",renamed)
    assert completed["status"]=="complete" and len(events)==1 and renamed.read_bytes()==scope
    second=approve(state,reviewed["review_id"],"--project-file",renamed)
    assert second["result"]==completed["result"] and len(events)==1
    ordered=completed["result"]["items"]
    assert ordered[2]["policy"]=="exact"
    assert ordered[2]["expected_page"]==prior_main["expected_page"]
    for fmt in formats:
        before,= [x for x in original["result"]["items"][1]["exports"] if x["format"]==fmt]
        after,= [x for x in ordered[1]["exports"] if x["format"]==fmt]
        a,b=old_issued/before["relative_path"],Path(after["path"])
        assert a.stat().st_ino!=b.stat().st_ino and b.stat().st_nlink==1
        assert before["sha256"]==after["sha256"]==sha256(b.read_bytes()).hexdigest()
        assert a.read_bytes()==prior_bytes[fmt]==b.read_bytes()


def test_prior_evidence_requires_every_row_bind_to_exact_pdf_and_page(tmp_path):
    path = tmp_path/"Source Data.csv"
    token = {"project_id":"paper","page_id":"si","revision":2}
    proof = {"pdf_sha256":"a"*64,"data_rows":1}
    path.write_text("project_id,page_id,page_revision,pdf_sha256\npaper,si,2,"+"a"*64+"\n")
    _require_pdf_bound_rows(path,token,proof)
    with pytest.raises(ValueError,match="does not bind"):
        _require_pdf_bound_rows(path,token,{**proof,"pdf_sha256":"0"*64})
    with pytest.raises(ValueError,match="incomplete"):
        _require_pdf_bound_rows(path,token,{**proof,"data_rows":2})
