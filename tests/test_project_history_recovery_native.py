"""Native scientific issue recovery preserves later good work and prior packets."""

import json
from pathlib import Path
import subprocess
from time import monotonic

from openpyxl import load_workbook
from PIL import Image
import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from test_archive_historical_page_publication import _triplet
from test_project_transfer_native_portfolio import _bar_source, _line_source
from test_project_transfer_reconcile_native import (
    _apply_intent, _correct_group, _make_v2, _page_geometry, _physical_csv, _replace_curve,
    prepare_reconciliation,
)


def _head(f, archive, plot):
    return f["plot"](archive,plot)["revision_token"]


def _rebind(identity, revision):
    return {"op":"rebind_figure","id":identity,"expected_plot_revision":revision}


def _tree(path):
    return {str(member.relative_to(path)):file_sha256(member) for member in path.rglob("*") if member.is_file()}


def _page_item(token, label, *, policy="current", superseded=False):
    return {"kind":"page","policy":policy,"expected_page":token,"label":label,
            "formats":["pdf","tiff_300","source_data"],**({"history_role":"superseded"} if superseded else {})}


def _figure_item(token, label, *, policy="current", superseded=False):
    return {"kind":"figure","policy":policy,"plot_id":token["plot_id"],"expected_revision":token,"label":label,
            "formats":["pdf","tiff_300","source_data"],**({"history_role":"superseded"} if superseded else {})}


def _issue(f, recv, name, items, *, recovery=None):
    root=f["root"]
    output,state=root/name,root/(name+" review")
    cli,wire=f["cli"],f["wire"]
    request={"version":1,"mode":"review","title":name,"project_file":str(recv),"expected_project_id":f["rid"],
             "out":str(output),"items":items,**({"recovery_key":recovery} if recovery else {})}
    fence=file_sha256(recv),recv.stat().st_ino
    pending=cli("task","paper","start","--request",wire(request),"--paper-dir",state)
    assert not output.exists()
    finished=cli("task","paper","approve",state,"--review-id",pending["review_id"])
    assert finished["status"]=="complete" and (file_sha256(recv),recv.stat().st_ino)==fence
    assert len(_tree(output))==3*len(items)
    return {"folder":output,"paper_dir":state,"review_id":pending["review_id"],"members":_tree(output)}


def _local_workbook(f, path, samples):
    count=_bar_source(path,samples)
    digest=file_sha256(path)
    fields={"source_sha256":digest,"mode":"mean_sample_sd_n","sample_column":0,"condition_column":1,
            "value_columns":[{"column_index":2}],"category_order":[f"{i+1:02}" for i in range(samples)],
            "condition_order":["Dry","Wet"],"table_selection":{"sheet":"Strength observations","header_rows":[0],
                    "data_start_row":1,"data_end_row":1+samples*2*count}}
    recv=f["recv"]
    result=f["cli"]("task","start","--task-dir",f["root"]/"Local instrument build","--request",
                    f["wire"]({"version":1,"action":"create","source":str(path),"append_to":str(recv),
                    "expected_generation":f["catalog"](recv)["generation"],"missing_values":"exclude","categorical":fields}))
    assert result["status"]=="complete"
    return result["result"]["revision_token"],digest,count


def prepare_restore_study(root,samples,capfd):
    f=prepare_reconciliation(root,samples,capfd)
    cli,wire,recv,a,b=(f[k] for k in ("cli","wire","recv","a","b"))
    # Real R06 after the independent R05 intake; its accepted origin is the
    # scientific authority for the later deliberately wrong donor correction.
    episode=root/"Prior reconciled study"
    request=_make_v2(f)
    preview=cli("project","transfer-review",episode,"--request",wire(request))
    joined=cli("project","transfer-approve",episode,"--review-id",preview["review_id"])["result"]
    return prepare_after_reconciled(f,samples,joined,request["transfer_key"])


def prepare_after_reconciled(f,samples,joined,base_transfer_key):
    root=f["root"]
    cli,wire,recv,a,b=(f[k] for k in ("cli","wire","recv","a","b"))
    original_a=next(item["revision_token"] for item in joined["figures"] if item["action"]=="advance"
                    and item["origin_project_id"]==f["aid"])
    original_a=_head(f,recv,original_a["plot_id"])
    donor_b=next(item["revision_token"] for item in joined["figures"] if item["action"]=="advance"
                    and item["origin_project_id"]==f["bid"])
    safe_import=next(item["revision_token"] for item in joined["figures"] if item["action"]=="import")
    local_book=root/"Local instrument correct.xlsx"
    good_b, good_b_sha, local_count = _local_workbook(f,local_book,samples)
    original_b = local_book.read_bytes()
    trusted_art=root/"registered crop.png"
    canvas=Image.new("RGB",(37,28),(46,130,187))
    canvas.paste((230,141,17),(8,6,26,21))
    canvas.save(trusted_art)
    art_sha=file_sha256(trusted_art)
    compose=f["compose"]
    page=f["page"]
    compose(recv,"main",[
        {"op":"set_grid","rows":2,"columns":2,"row_weights":[1.,.75],"column_weights":[1.1,1.]},
        {"op":"set_page","width_mm":185,"height_mm":152},
        {"op":"add_asset","id":"trusted-art","row":1,"column":1,"source":{"kind":"archive_asset_import","binding":{
            "path":str(trusted_art),"expected_sha256":art_sha}}},
        {"op":"set_crop","id":"trusted-art","crop":[.12,.17,.83,.86]}],rev=page(recv,"main")["revision"])
    compose(recv,"si",[
        {"op":"set_grid","rows":2,"columns":2,"row_weights":[1.,.8],"column_weights":[1.,1.]},
        {"op":"set_page","width_mm":185,"height_mm":153},
        {**f["panel"](good_b["plot_id"],"local-workbook",1),"row":1}],rev=page(recv,"si")["revision"])
    good_main,good_si=(page(recv,name) for name in ("main","si"))
    trusted=_issue(f,recv,"Trusted issue",[_page_item(good_main,"Trusted_Main"),_page_item(good_si,"Trusted_SI"),
            _figure_item(original_a,"Trusted_Donor_Curve"),_figure_item(good_b,"Trusted_Local_Workbook"),
            _figure_item(safe_import,"Independent_Control")])
    good_main_native=f["page_export"](recv,good_main,root/"Trusted Main control")
    good_si_native=f["page_export"](recv,good_si,root/"Trusted SI control")
    a_path=root/"Later scientifically wrong donor curve.csv"
    _line_source(a_path,samples,61.25)
    donor_error=_replace_curve(f,a,f["donor_a"],a_path)
    error_episode=root/"Accepted but erroneous donor change"
    incoming={"version":2,"recipient":str(recv),"expected_project_id":f["rid"],
            "expected_generation":f["catalog"](recv)["generation"],"transfer_key":"incorrect-donor-run-accepted",
            "include_whole_originals":True,"donors":[{"project_file":str(a),"expected_project_id":f["aid"],
                "items":[{"kind":"figure","policy":"current","plot_id":donor_error["plot_id"],
                          "expected_revision":donor_error,"label":"Wrong_Donor_Curve"}]}],
            "decisions":[{"action":"advance","donor_project_id":f["aid"],"donor_revision":donor_error,
                          "base_transfer_key":base_transfer_key,"recipient_revision":original_a,
                          "preserve_local_presentation":True}],"page_rebinds":[]}
    wrong_preview=cli("project","transfer-review",error_episode,"--request",wire(incoming))
    committed=cli("project","transfer-approve",error_episode,"--review-id",wrong_preview["review_id"])
    bad_a,=[obj["revision_token"] for obj in committed["result"]["figures"]]
    bad_book=root/"Local instrument wrong units assumption.xlsx"
    bad_book.write_bytes(original_b)
    book=load_workbook(bad_book)
    original_sheet=book["Strength observations"]
    original_sheet["C2"]=0.31
    original_sheet["C3"]=1.40
    book.save(bad_book); book.close()
    bad_b=_correct_group({**f,"sb":good_b_sha},recv,good_b,bad_book)
    bad_a_sha=file_sha256(a_path); bad_b_sha=file_sha256(bad_book)
    assert bad_a["scientific_hash"]!=original_a["scientific_hash"] and bad_b["scientific_hash"]!=good_b["scientific_hash"]
    # This local style is good and must survive the correction; the historical
    # reference manifest still identifies earlier valid data and exact layout.
    styled_a=_apply_intent(f,recv,bad_a,"Retain latest local label","axis.label","Retained manuscript caption (s)")
    compose(recv,"main",[
        {"op":"set_page","width_mm":203,"height_mm":164},
        {"op":"move_panel","id":"from-a","row":1,"column":0,"swap":False},
        {"op":"set_crop","id":"trusted-art","crop":[.35,.15,.97,.95]},
        _rebind("from-a",styled_a["revision"])],rev=good_main["revision"])
    compose(recv,"si",[
        {"op":"set_page","width_mm":196,"height_mm":169},
        _rebind("local-workbook",bad_b["revision"])],rev=good_si["revision"])
    bad_main,bad_si=(page(recv,name) for name in ("main","si"))
    erroneous=_issue(f,recv,"Erroneous issue preserved",[_page_item(bad_main,"Issued_Wrong_Main"),
        _page_item(bad_si,"Issued_Wrong_SI"),_figure_item(styled_a,"Issued_Wrong_Donor_Curve"),
        _figure_item(bad_b,"Issued_Wrong_Local_Workbook"),_figure_item(safe_import,"Issued_Independent_Control")])
    bad_main_native=f["page_export"](recv,bad_main,root/"Erroneous Main control")
    bad_si_native=f["page_export"](recv,bad_si,root/"Erroneous SI control")
    # Legitimate later science under a different existing ID, plus wholly new
    # plot and layout, are not an implicit part of a correction target.
    control_input=_line_source(root/"Legitimate local retest.csv",samples,40.5)
    safe_newer=_replace_curve(f,recv,f["r1"],control_input)
    new_input=_line_source(root/"New experiment untouched.csv",samples,80.25)
    new_good_id=f["line"](recv,new_input,root/"Build good unseen experiment")
    new_good=_head(f,recv,new_good_id)
    compose(recv,"new-evidence",[f["grid"]("New Evidence"),f["panel"](new_good_id)])
    later_page=page(recv,"new-evidence")
    for raw in (local_book,trusted_art,a_path,bad_book,control_input,new_input):
        raw.unlink()
    a.rename(a.with_suffix(".offline")); b.rename(b.with_suffix(".offline"))
    recv=recv.rename(root/"Manuscript awaiting exact recovery.sciplot")
    return {**f,**locals()}


def restore_request(f):
    recv=f["recv"]
    return {"version":3,"recipient":str(recv),"expected_project_id":f["rid"],
            "expected_generation":f["catalog"](recv)["generation"],"transfer_key":"restore-verified-science",
            "trusted_issue":{"paper_dir":str(f["trusted"]["paper_dir"]),"review_id":f["trusted"]["review_id"]},
            "superseded_issue":{"paper_dir":str(f["erroneous"]["paper_dir"]),"review_id":f["erroneous"]["review_id"]},
            "figures":[{"label":"Recover_Donor_Curve","current":f["styled_a"],"restore":f["original_a"],
                        "appearance":"keep_current"},
                       {"label":"Recover_Local_Workbook","current":f["bad_b"],"restore":f["good_b"],
                        "appearance":"exact_old"}],
            "pages":[{"current":f["bad_main"],"restore":f["good_main"],"rebinds":[
                        {"panel_id":"from-a","plot_id":f["styled_a"]["plot_id"]}]},
                     {"current":f["bad_si"],"rebinds":[{"panel_id":"local-workbook","plot_id":f["bad_b"]["plot_id"]}]}]}


@pytest.mark.comprehensive
def test_prepare_two_issued_manuscripts_with_real_scientific_errors(tmp_path,capfd):
    f=prepare_restore_study(tmp_path,2,capfd)
    assert f["styled_a"]["scientific_hash"]!=f["original_a"]["scientific_hash"]
    assert f["bad_b"]["scientific_hash"]!=f["good_b"]["scientific_hash"]
    assert f["good_main_native"]["pdf_sha256"]!=f["bad_main_native"]["pdf_sha256"]
    assert f["good_si_native"]["pdf_sha256"]!=f["bad_si_native"]["pdf_sha256"]
    (tmp_path/"pending-recovery.json").write_text(json.dumps(restore_request(f)))


def _from_pdf_rows(path):
    import pymupdf
    with pymupdf.open(path) as document:
        return document[0].rect,document[0].get_text(),document[0].get_drawings()


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples",[2,8])
def test_recover_only_two_sealed_sciences_and_release_a_corrected_mixed_issue(tmp_path,capfd,samples):
    f=prepare_restore_study(tmp_path,samples,capfd)
    cli,wire,recv=(f[k] for k in ("cli","wire","recv"))
    request=restore_request(f)
    recovery_dir=tmp_path/"Exact correction"
    fence=file_sha256(recv),recv.stat().st_ino
    start=monotonic()
    reviewed=cli("project","transfer-review",recovery_dir,"--request",wire(request))
    review_s=monotonic()-start
    assert reviewed["status"]=="needs_review" and (file_sha256(recv),recv.stat().st_ino)==fence
    assert len(reviewed["previews"])==4
    assert all(file_sha256(Path(p["path"]))==p["sha256"] and
               file_sha256(Path(p["before_path"]))==p["before_sha256"] for p in reviewed["previews"])
    for earlier in (f["trusted"],f["erroneous"]):
        assert _tree(earlier["folder"])==earlier["members"]
    start=monotonic()
    confirmed=cli("project","transfer-approve",recovery_dir,"--review-id",reviewed["review_id"])
    approve_s=monotonic()-start
    result=confirmed["result"]
    assert (file_sha256(recv),recv.stat().st_ino)!=fence
    recovered={entry["revision_token"]["plot_id"]:entry for entry in result["figures"]}
    new_pages={entry["page_token"]["page_id"]:entry for entry in result["pages"]}
    assert set(new_pages)=={"main","si"}
    recv=recv.rename(tmp_path/"Manuscript corrected and moved.sciplot")
    start=monotonic()
    assert cli("project","transfer-inspect",recovery_dir,"--recipient",recv)["result"]==result
    reopen_s=monotonic()-start
    assert _head(f,recv,f["safe_newer"]["plot_id"])==f["safe_newer"]
    assert _head(f,recv,f["new_good"]["plot_id"])==f["new_good"]
    untouched=f["page"](recv,"new-evidence")
    assert untouched=={**f["later_page"],"generation":untouched["generation"]}
    new_a,new_b=[recovered[f[key]["plot_id"]]["revision_token"] for key in ("styled_a","bad_b")]
    for restored,current,good in ((new_a,f["styled_a"],f["original_a"]),(new_b,f["bad_b"],f["good_b"])):
        assert recovered[current["plot_id"]]["before_revision"]==current
        assert recovered[current["plot_id"]]["restored_revision"]==good
        assert restored["revision"]==current["revision"]+1 and restored["scientific_hash"]==good["scientific_hash"]
        assert _head(f,recv,restored["plot_id"])==restored
    assert recovered[f["styled_a"]["plot_id"]]["appearance"]=="keep_current"
    assert new_b["presentation_hash"]==f["good_b"]["presentation_hash"]
    corrected_main,corrected_si=(new_pages[name]["page_token"] for name in ("main","si"))
    assert corrected_main["revision"]==f["bad_main"]["revision"]+1
    assert corrected_si["revision"]==f["bad_si"]["revision"]+1
    assert new_pages["main"]["restored_page"]==f["good_main"]
    # Both correction targets now have their exact trusted source rows, and
    # the trusted artwork is back at its original physical placement/crop.
    renderer=f["page_export"]
    correct_main_files=renderer(recv,corrected_main,tmp_path/"Corrected Main control")
    correct_si_files=renderer(recv,corrected_si,tmp_path/"Corrected SI control")
    main_rows,main_scene=_triplet(correct_main_files)
    si_rows,si_scene=_triplet(correct_si_files)
    old_main_rows,old_main_scene=_triplet(f["good_main_native"])
    old_si_rows,_=_triplet(f["good_si_native"])
    _,bad_si_scene=_triplet(f["bad_si_native"])
    assert main_scene[0]==old_main_scene[0] and main_scene[3]==old_main_scene[3]==1
    assert si_scene[0]==bad_si_scene[0] and si_scene[0]!=main_scene[0]
    assert "Retained manuscript caption (s)" in main_scene[1]
    assert f["art_sha"] in json.dumps(main_rows)
    assert "OMIT PRIVATE" not in json.dumps(si_rows)
    # Compare measured data independently; legitimate later labels and
    # authority-specific IDs are not used to infer equality of the raw cells.
    def physical(rows,panel):
        exclude={"project_id","page_id","page_revision","plot_id","plot_revision","pdf_sha256"}
        return [{k:v for k,v in row.items() if k not in exclude} for row in rows if row["panel_id"]==panel]
    assert physical(main_rows,"from-a")==physical(old_main_rows,"from-a")
    assert physical(si_rows,"local-workbook")==physical(old_si_rows,"local-workbook")
    assert {row["source_sha256"] for row in si_rows if row["panel_id"]=="local-workbook" and row["record"] in ("replicate","excluded")}=={f["good_b_sha"]}
    assert sum(row["panel_id"]=="local-workbook" and row["record"] in ("replicate","excluded")
               for row in si_rows)==samples*2*f["local_count"]
    assert {row["plot_revision"] for row in main_rows if row["panel_id"]=="exhibit"}=={str(f["r1"]["revision"])}
    # Further local work must be possible under the corrected current head.
    start=monotonic()
    further=_apply_intent(f,recv,new_a,"Another legitimate local caption","axis.label","After scientific recovery (s)")
    edit_s=monotonic()-start
    assert further["revision"]==new_a["revision"]+1 and further["scientific_hash"]==new_a["scientific_hash"]
    assert cli("project","transfer-inspect",recovery_dir,"--recipient",recv)["result"]==result
    start=monotonic()
    from sciplot_core._paths import REPO_ROOT
    for index,wrong in enumerate((f["styled_a"],f["bad_a"])):
        assert wrong["scientific_hash"]==f["styled_a"]["scientific_hash"]
        rejected_output=tmp_path/f"Must not publish unmarked superseded result {index}"
        unmarked={"version":1,"mode":"review","title":"Explicit historical label required","project_file":str(recv),
                  "expected_project_id":f["rid"],"recovery_key":request["transfer_key"],"out":str(rejected_output),
                  "items":[_figure_item(wrong,"Not_marked",policy="exact")]}
        rejection=subprocess.run([str(REPO_ROOT/"skill/scripts/sciplot"),"task","paper","start","--request",
                                str(wire(unmarked)),"--paper-dir",str(tmp_path/f"Refused issue {index}"),"--json"],
                                capture_output=True,text=True,timeout=240,check=False)
        assert rejection.returncode != 0 and "paper_superseded_label_required" in rejection.stdout
        assert not rejected_output.exists()
    corrected=_issue(f,recv,"Corrected paper issue",[
        _page_item(corrected_main,"Corrected_Main",policy="exact"),
        _page_item(corrected_si,"Corrected_SI",policy="exact"),
        _figure_item(further,"Corrected_Donor_Curve"),
        _figure_item(new_b,"Corrected_Local_Workbook"),
        _figure_item(f["styled_a"],"Superseded_Wrong_Donor_Curve",policy="exact",superseded=True)],
        recovery=request["transfer_key"])
    release_s=monotonic()-start
    def by_label(label,extension):
        artifact,=(p for p in corrected["folder"].iterdir() if label.lower() in p.name.lower() and p.suffix==extension)
        return artifact
    for expected,label in ((correct_main_files,"Corrected_Main"),(correct_si_files,"Corrected_SI")):
        assert _from_pdf_rows(by_label(label,".pdf"))==_from_pdf_rows(expected["pdf"])
        with Image.open(by_label(label,".tiff")) as raster, Image.open(expected["tiff"]) as control:
            assert raster.info["dpi"]==control.info["dpi"]==(300.,300.) and raster.tobytes()==control.tobytes()
        assert _physical_csv(by_label(label,".csv"))==_physical_csv(expected["source_data"])
    for member in corrected["folder"].glob("*.csv"):
        rows=member.read_text()
        assert (f["bad_a_sha"] in rows)==("superseded_wrong_donor_curve" in member.name.lower())
        assert f["bad_b_sha"] not in rows and "OMIT PRIVATE" not in rows
    assert "After scientific recovery (s)" in _from_pdf_rows(by_label("Corrected_Donor_Curve",".pdf"))[1]
    assert all(_tree(earlier["folder"])==earlier["members"] for earlier in (f["trusted"],f["erroneous"]))
    with capfd.disabled():
        print(f"R07 {samples} samples: native review {review_s:.3f}s, save {approve_s:.3f}s, "
              f"exact receipt {reopen_s:.3f}s, follow-up {edit_s:.3f}s, corrected issue {release_s:.3f}s")
