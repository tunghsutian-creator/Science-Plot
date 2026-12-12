"""Real two-laboratory correction with local manuscript preservation."""
import csv
import json
from statistics import mean, stdev
from pathlib import Path
from time import monotonic

from PIL import Image
from openpyxl import load_workbook
import pymupdf
import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from test_archive_historical_page_publication import _triplet
from test_project_transfer_native_portfolio import _line_source, transfer_fixture


def _apply_intent(f, archive, token, key, prop, value, *, target="axis:x"):
    cli, wire=f["cli"],f["wire"]
    request={"mode":"plan","plot_id":token["plot_id"],"base_revision":token["revision"],
        "expected_project_id":f["catalog"](archive)["project_id"],"expected_revision":token,
        "idempotency_key":key,"property":prop,"target_id":target,"value":value}
    pending=cli("plot","intent",archive,"--request",wire(request),"--direct")
    return cli("plot","intent",archive,"--request",wire(pending["apply_request"]),"--direct")["revision_token"]


def _replace_curve(f, archive, token, raw):
    cli=f["cli"]
    summary=f["plot"](archive,token["plot_id"])
    layer,=(key for key,val in summary["edit_targets"].items() if val["kind"]=="layer")
    command=["plot","replace-series-source",archive,raw,"--plot-id",token["plot_id"],
             "--revision",token["revision"],"--expected-generation",summary["generation"],"--x-column",0,
             "--y-column",1,"--layer-id",layer,"--direct"]
    reviewed=cli(*command)["apply_request"]
    commit=cli(*command,"--apply","--plan-id",reviewed["plan_id"],"--source-sha256",reviewed["source_sha256"])
    assert commit["revision"]==token["revision"]+1
    updated=f["plot"](archive,token["plot_id"])["revision_token"]
    assert updated["scientific_hash"]!=token["scientific_hash"]
    return updated


def _correct_group(f, archive, token, raw):
    """Run the scientific correction owner against the fully original XLSX."""
    cli=f["cli"]
    originals=cli("project","sources",archive)
    old,=[x for x in originals["sources"] if x["sha256"]==f["sb"]]
    request={"mode":"review","shared_source":{k:old[k] for k in ("source_id","sha256")},
        "source":str(raw),"expected_project_id":originals["project_id"],
        "expected_generation":originals["generation"],"idempotency_key":"verified workbook cells"}
    def submit(payload):
        return cli("plot","replace-series-source",archive,"--request",f["wire"](payload),"--direct")
    proposal=submit(request)
    assert proposal["status"]=="needs_review"
    submit(proposal["apply_request"])
    updated=f["plot"](archive,token["plot_id"])["revision_token"]
    assert updated["revision"]==token["revision"]+1 and updated["scientific_hash"]!=token["scientific_hash"]
    return updated


def prepare_reconciliation(root,samples,capfd):
    f=transfer_fixture(root,samples,capfd)
    cli,wire,recv,a,b=(f[k] for k in ("cli","wire","recv","a","b"))
    intake=root/"Initial independent intake"
    reviewed=cli("project","transfer-review",intake,"--request",wire(f["request"]))
    adopted=cli("project","transfer-approve",intake,"--review-id",reviewed["review_id"])["result"]
    def inherited(pin):
        return next(row["revision_token"] for row in adopted["figures"] if row["origin_revision"] == pin)
    old_a,main_a,main_b,unchanged_b=(inherited(pin) for pin in (f["a0"],f["a1"],f["b0"],
                       f["plot"](b,f["shared_id"])["revision_token"]))
    local_style=_apply_intent(f,recv,main_a,"receiver local style","axis.label","Manuscript-local elapsed time (s)")
    local_group=_apply_intent(f,recv,main_b,"receiver group caption","axis.label","Manuscript-local strength (MPa)",target="axis:y")
    conflicting_raw=_line_source(root/"recipient retest.csv",samples,17)
    conflicting=_replace_curve(f,recv,old_a,conflicting_raw)
    assert f["plot"](recv,unchanged_b["plot_id"])["revision_token"]==unchanged_b
    compose=f["compose"]
    compose(recv,"main",[f["panel"](local_style["plot_id"],"from-a",1)],rev=0)
    compose(recv,"si",[f["panel"](local_group["plot_id"],"from-b",1)],rev=0)
    prior_main,prior_si=(f["page"](recv,name) for name in ("main","si"))
    old_main_file=f["page_export"](recv,prior_main,root/"original-manuscript-main")
    old_si_file=f["page_export"](recv,prior_si,root/"original-manuscript-si")
    untouched_page=f["page"](recv,"main-a")
    purposely_old=f["page"](recv,"main-b")
    # Both independent labs actually revise their data under the same scientific layout,
    # and A independently changes a presentation field that the manuscript already owns.
    new_a=_line_source(root/"donor-a corrected.csv",samples,24)
    donor_a_data=_replace_curve(f,a,f["a1"],new_a)
    donor_a=_apply_intent(f,a,donor_a_data,"different lab caption","axis.label","Donor lab elapsed time (s)")
    wb_from=root/"B identified and corrected.xlsx"
    wb_from.write_bytes(f["original_workbook"])
    wb=load_workbook(wb_from)
    sheet=wb["Strength observations"]
    sheet["C2"]=0.15
    sheet["C3"]=0.60
    wb.save(wb_from)
    wb.close()
    donor_b=_correct_group(f,b,f["b0"],wb_from)
    fresh_raw=_line_source(root/"new independent result.csv",samples,81.25)
    new_figure=f["line"](a,fresh_raw,root/"build-additional-donor-a")
    fresh=f["plot"](a,new_figure)["revision_token"]
    donor_control=f["plot"](b,f["shared_id"])["revision_token"]
    corrected_a_sha,corrected_b_sha=file_sha256(new_a),file_sha256(wb_from)
    for original in (new_a,wb_from,fresh_raw,conflicting_raw):
        original.unlink()
    return {**f,**locals()}


@pytest.mark.comprehensive
def test_prepare_real_reconciliation_donor_checkpoints(tmp_path,capfd):
    f=prepare_reconciliation(tmp_path,2,capfd)
    assert f["donor_a"]["revision"]==3
    assert f["donor_b"]["revision"]==1
    assert f["local_style"]["revision"]==f["local_group"]["revision"]==f["conflicting"]["revision"]==1
    assert f["conflicting"]["scientific_hash"]!=f["old_a"]["scientific_hash"]
    assert f["local_style"]["scientific_hash"]==f["main_a"]["scientific_hash"]
    assert f["local_group"]["scientific_hash"]==f["main_b"]["scientific_hash"]
    (tmp_path/"pending-reconciliation.json").write_text(json.dumps(_make_v2(f)))


def _make_v2(f):
    def pin(token, label):
        return {"kind":"figure","policy":"current","plot_id":token["plot_id"],
                "expected_revision":token,"label":label}
    def decide(action,pin,origin,local=None):
        return {"action":action,"donor_project_id":origin,"donor_revision":pin,**(
            {"base_transfer_key":f["request"]["transfer_key"],"recipient_revision":local} if local else {}),**(
            {"preserve_local_presentation":True} if action=="advance" else {})}
    return {"version":2,"recipient":str(f["recv"]),"expected_project_id":f["rid"],
            "expected_generation":f["catalog"](f["recv"])["generation"],
            "transfer_key":"two-revised-donor-studies","include_whole_originals":True,
            "donors":[{"project_file":str(f["a"]),"expected_project_id":f["aid"],
                       "items":[pin(f["donor_a"],"Corrected_A"),pin(f["fresh"],"New_A")]},
                      {"project_file":str(f["b"]),"expected_project_id":f["bid"],
                       "items":[pin(f["donor_b"],"Corrected_B"),pin(f["donor_control"],"Unchanged_B")]}],
            "decisions":[decide("advance",f["donor_a"],f["aid"],f["local_style"]),
                         decide("advance",f["donor_b"],f["bid"],f["local_group"]),
                         decide("keep",f["donor_a"],f["aid"],f["conflicting"]),
                         decide("advance",f["donor_control"],f["bid"],f["unchanged_b"]),
                         decide("import",f["fresh"],f["aid"])],
            "page_rebinds":[{"expected_page":f["prior_main"],"panels":[
                             {"panel_id":"from-a","recipient_plot_id":f["local_style"]["plot_id"]}]},
                            {"expected_page":f["prior_si"],"panels":[
                             {"panel_id":"from-b","recipient_plot_id":f["local_group"]["plot_id"]}]}]}


def _page_geometry(path):
    with pymupdf.open(path) as document:
        page,=document
        return page.rect,page.get_text(),page.get_drawings()


def _physical_csv(path):
    remove={"project_id","page_id","page_revision","pdf_sha256","plot_id","plot_revision","scientific_hash"}
    with Path(path).open(newline="",encoding="utf-8") as file:
        return [{k:v for k,v in row.items() if k not in remove} for row in csv.DictReader(file)]


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples",[2,8])
def test_real_reconciliation_advances_two_editable_branches_without_stealing_historical_pins(tmp_path,capfd,samples):
    f=prepare_reconciliation(tmp_path,samples,capfd)
    cli,wire,recv,a,b=(f[k] for k in ("cli","wire","recv","a","b"))
    operation=_make_v2(f)
    reviewed_dir=tmp_path/"Exact reconciliation"
    archives=(recv,a,b)
    before={path:(file_sha256(path),path.stat().st_ino) for path in archives}
    start=monotonic()
    ticket=cli("project","transfer-review",reviewed_dir,"--request",wire(operation))
    review_s=monotonic()-start
    assert ticket["status"]=="needs_review"
    assert len(ticket["previews"])==5 and sum("before_path" in row for row in ticket["previews"])==4
    assert all(file_sha256(Path(row["path"]))==row["sha256"] for row in ticket["previews"])
    assert all(file_sha256(Path(row["before_path"]))==row["before_sha256"]
               for row in ticket["previews"] if "before_path" in row)
    assert before == {path:(file_sha256(path),path.stat().st_ino) for path in archives}
    reports=ticket["result"]["reconciliation"]["decisions"]
    assert sorted(item["action"] for item in reports)==["advance","advance","import","keep","no_change"]
    states={item["recipient_revision"]["plot_id"]:item for item in reports if "recipient_revision" in item}
    conflict=states[f["conflicting"]["plot_id"]]
    styled=states[f["local_style"]["plot_id"]]
    assert conflict["local_science_changed"] and conflict["donor_science_changed"]
    assert styled["local_presentation_changed"] and styled["donor_presentation_changed"]
    assert not styled["local_science_changed"] and styled["donor_science_changed"]
    assert styled["presentation_policy"]=="preserve_compatible_local"
    start=monotonic()
    approved=cli("project","transfer-approve",reviewed_dir,"--review-id",ticket["review_id"])
    approve_s=monotonic()-start
    result=approved["result"]
    assert {path:(file_sha256(path),path.stat().st_ino) for path in (a,b)}=={path:before[path] for path in (a,b)}
    assert (file_sha256(recv),recv.stat().st_ino)!=before[recv]
    updated={entry["revision_token"]["plot_id"]:entry["revision_token"] for entry in result["figures"] if entry["action"]=="advance"}
    expected={f[key]["plot_id"]:f[key]["revision"]+1 for key in ("local_style","local_group")}
    assert {key:token["revision"] for key,token in updated.items()}==expected
    latest_a,latest_b=[updated[f[key]["plot_id"]] for key in ("local_style","local_group")]
    imported,=[entry["revision_token"] for entry in result["figures"] if entry["action"]=="import"]
    assert imported["revision"]==0 and imported["plot_id"] not in updated
    assert set(entry["page_token"]["page_id"] for entry in result["pages"])=={"main","si"}
    for key in ("conflicting","unchanged_b"):
        old=f[key]
        assert f["plot"](recv,old["plot_id"])["revision_token"]==old
    for name,key in (("main-a","untouched_page"),("main-b","purposely_old")):
        token=f["page"](recv,name)
        assert token=={**f[key],"generation":token["generation"]}
    a.rename(a.with_suffix(".offline"))
    b.rename(b.with_suffix(".offline"))
    recv=recv.rename(tmp_path/"Reconciled offline manuscript.sciplot")
    start=monotonic()
    assert cli("project","transfer-inspect",reviewed_dir,"--recipient",recv)["result"]==result
    reopen_s=monotonic()-start
    main,si=(f["page"](recv,name) for name in ("main","si"))
    assert main["revision"]==f["prior_main"]["revision"]+1 and si["revision"]==f["prior_si"]["revision"]+1
    main_native=f["page_export"](recv,main,tmp_path/"After main")
    si_native=f["page_export"](recv,si,tmp_path/"After si")
    main_rows,main_scene=_triplet(main_native)
    si_rows,si_scene=_triplet(si_native)
    assert "Manuscript-local elapsed time (s)" in main_scene[1] and "Donor lab elapsed time" not in main_scene[1]
    assert "Manuscript-local strength (MPa)" in si_scene[1]
    assert {row["source_sha256"] for row in main_rows if row["panel_id"]=="from-a"}=={f["corrected_a_sha"]}
    updated_a=[row for row in main_rows if row["panel_id"]=="from-a" and row["row_0"]=="3"]
    assert {(row["quantity"],row["raw_value"],row["raw_unit"]) for row in updated_a}=={("x","0.0","s"),("y","24.0","N")}
    included=[row for row in si_rows if row["panel_id"]=="from-b" and row["record"] in {"replicate","excluded"}]
    assert len(included)==samples*2*f["repeats"] and {row["source_sha256"] for row in included}=={f["corrected_b_sha"]}
    assert {(row["row_0"],row["raw_value"]) for row in included if row["row_0"] in {"1","2"}}=={("1","0.15"),("2","0.6")}
    measured=[.15,.60,*[value*.5 for value in range(3,f["repeats"])]]
    statistics={item["record"]:float(item["statistic_value"]) for item in si_rows if
                item["panel_id"]=="from-b" and item["sample"]=="01" and item["condition"]=="Dry"
                and item["record"] in {"n","mean","sample_sd"}}
    assert statistics==pytest.approx({"n":len(measured),"mean":mean(measured),"sample_sd":stdev(measured)})
    assert "OMIT PRIVATE" not in Path(si_native["source_data"]).read_text()
    assert all(row["plot_revision"]==str(latest_b["revision"]) for row in included)

    # An ordinary scoped local edit works again after the reconciliation and
    # cannot retroactively change either selected plot/book or retained layout.
    start=monotonic()
    followup=_apply_intent(f,recv,latest_a,"post-reconciliation manuscript edit","axis.label","Post-review elapsed time (s)")
    edit_s=monotonic()-start
    assert followup["revision"]==latest_a["revision"]+1 and followup["scientific_hash"]==latest_a["scientific_hash"]
    f["compose"](recv,"main",[{"op":"rebind_figure","id":"from-a",
          "expected_plot_revision":followup["revision"]}],rev=main["revision"])
    current_main=f["page"](recv,"main")
    main_followup=f["page_export"](recv,current_main,tmp_path/"After local follow-up Main")
    formats=["pdf","tiff_300","source_data"]
    pages=[("current",current_main,"Current_Main"),("current",si,"Current_SI"),("exact",f["prior_main"],"Historical_Main")]
    items=[{"kind":"page","policy":policy,"expected_page":token,"label":label,"formats":formats}
           for policy,token,label in pages]
    items += [{"kind":"figure","policy":policy,"plot_id":token["plot_id"],"expected_revision":token,
               "label":label,"formats":formats} for policy,token,label in (
        ("exact",latest_a,"Retained_Correction_A"),("current",followup,"Latest_Followup_A"))]
    output,state=tmp_path/"Paper release",tmp_path/"Paper release approval"
    fence=file_sha256(recv),recv.stat().st_ino
    req={"version":1,"mode":"review","title":"Reconciled scientific manuscript","project_file":str(recv),
         "expected_project_id":f["rid"],"out":str(output),"items":items}
    start=monotonic()
    pending=cli("task","paper","start","--request",wire(req),"--paper-dir",state)
    assert not output.exists()
    finished=cli("task","paper","approve",state,"--review-id",pending["review_id"])
    release_s=monotonic()-start
    assert finished["status"]=="complete" and (file_sha256(recv),recv.stat().st_ino)==fence
    files=list(output.iterdir())
    assert len(files)==15 and sum(i.suffix==".pdf" for i in files)==5
    def deliver(label,ext):
        member,=(path for path in files if label.lower() in path.name.lower() and path.suffix==ext)
        return member
    for expected_layout,label in ((f["old_main_file"],"Historical_Main"),(si_native,"Current_SI"),(main_followup,"Current_Main")):
        assert _page_geometry(deliver(label,".pdf"))==_page_geometry(expected_layout["pdf"])
        with Image.open(deliver(label,".tiff")) as img, Image.open(expected_layout["tiff"]) as control:
            assert img.info["dpi"]==control.info["dpi"]==(300.,300.) and img.tobytes()==control.tobytes()
        assert _physical_csv(deliver(label,".csv"))==_physical_csv(expected_layout["source_data"])
    assert "Post-review elapsed time (s)" in _page_geometry(deliver("Latest_Followup_A",".pdf"))[1]
    with capfd.disabled():
        print(f"R06 {samples} conditions: native review {review_s:.3f}s, one save {approve_s:.3f}s, "
              f"offline reopen {reopen_s:.3f}s, follow-up edit {edit_s:.3f}s, mixed exact release {release_s:.3f}s")
