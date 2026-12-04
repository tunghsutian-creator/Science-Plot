"""Reuse the exact selected artifacts in real narrow and mixed native paper issues."""

from copy import deepcopy
from csv import DictReader
import json
from pathlib import Path

from PIL import Image
import pymupdf
import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from test_reviewed_paper_intake_native import _cli, intake_request, measured_fixture, staged_review, wire


NARROW = ["pdf", "source_data"]
FULL = ["pdf", "tiff_300", "source_data"]


def _signature(path):
    return file_sha256(path), path.stat().st_ino


def _inventory(folder):
    return {path.name:_signature(path) for path in folder.iterdir() if path.is_file()}


def _item(pin,label,policy,*,panel=None):
    return {"kind":"panel" if panel else "page","policy":policy,"label":label,"expected_page":pin,
            **({"panel_id":panel} if panel else {})}


def _layout(archive,page,revision,operations):
    return _cli("compose","archive-apply",archive,"--page",page,"--expected-revision",revision,
                "--operations",json.dumps(operations))


def _pin(archive,page):
    return _cli("compose","archive-inspect",archive,"--page",page)["page_token"]


def _measured_selection(root,samples):
    measured = measured_fixture(root,samples)
    archive, intake = root/"Native manuscript.sciplot", root/"Native group review"
    review,*_ = staged_review(measured,intake_request(measured,archive),intake)
    receipt = _cli("task","group","resume",intake,"--review",
                   wire(root,"initial-native-group-approve",{"review_id":review["review_id"],"action":"approve"}))["result"]

    image_path = root/"Before revision image.png"
    image = Image.new("RGB",(48,36),(15,104,191))
    image.paste((245,29,104),(10,9,35,27))
    image.save(image_path)
    artwork_sha = file_sha256(image_path)
    _layout(archive,"main",0,[
        {"op":"set_grid","rows":2,"columns":3},
        {"op":"set_page","width_mm":248,"height_mm":192},
        {"op":"add_asset","id":"archived-artwork","row":1,"column":0,"source":{"kind":"archive_asset_import",
                   "binding":{"path":str(image_path),"expected_sha256":artwork_sha}}},
        {"op":"set_crop","id":"archived-artwork","crop":[.25,.125,.875,.75]},
    ])
    prior = _pin(archive,"main")
    _layout(archive,"main",prior["revision"],[{"op":"set_page","width_mm":261,"height_mm":209}])
    old_archive = archive
    archive = archive.rename(root/"Paper original sources offline.sciplot")
    for original in (*measured["originals"],image_path):
        original.unlink()
    assert not old_archive.exists()
    si = _cli("compose","archive-inspect",archive,"--page","si")
    assert prior["page_id"] == "main" and _pin(archive,"main")["revision"] == prior["revision"]+1
    items = [_item(_pin(archive,"main"),"Current_Main","current"),_item(prior,"Prior_Main","exact")]
    if samples == 8:
        panel = next(p["id"] for p in si["panels"] if "strength" in p["id"])
        items += [_item(si["page_token"],"Supporting_Layout","current"),
                  _item(si["page_token"],"Measured_Occurrence","current",panel=panel)]
    return archive,receipt["project_id"],items,artwork_sha


def _artifacts(item):
    return {record["format"]:record for record in item["exports"]}


def _path(root,item,fmt):
    return root/_artifacts(item)[fmt]["relative_path"]


def _physical(item,directory,formats):
    exports = _artifacts(item)
    assert set(exports) == set(formats)
    assert list(item["formats"]) == formats
    paths = {fmt:directory/record["relative_path"] for fmt,record in exports.items()}
    assert all(file_sha256(paths[fmt]) == record["sha256"] for fmt,record in exports.items())
    pdf_sha = file_sha256(paths["pdf"])
    assert item["pdf_sha256"] == pdf_sha
    with pymupdf.open(paths["pdf"]) as doc:
        page, = doc
        assert page.get_drawings()
        media = page.get_image_info()
        size = page.rect.width,page.rect.height
    if "tiff_300" in formats:
        with Image.open(paths["tiff_300"]) as image:
            assert image.info["dpi"] == pytest.approx((300,300))
        assert item["tiff_source_pdf_sha256"] == pdf_sha and item["dpi"] == 300
    else:
        assert "tiff_source_pdf_sha256" not in item and "dpi" not in item
    pin = item["expected_page"]
    with paths["source_data"].open(newline="",encoding="utf-8") as handle:
        rows = list(DictReader(handle))
    assert rows and len(rows) == item["data_rows"]
    assert {(row["project_id"],row["page_id"],row["page_revision"],row["pdf_sha256"]) for row in rows} == {
        (pin["project_id"],pin["page_id"],str(pin["revision"]),pdf_sha)}
    if item["kind"] == "panel":
        assert {row["panel_id"] for row in rows} == {item["panel_id"]}
    return size,len(media),rows


def _verified_prior_item(prior_item,actual,prior_dir,output,formats):
    before = _physical(prior_item,prior_dir,prior_item["formats"])
    now = _physical(actual,output,formats)
    assert before == now  # Same physical current/historical paper proof and all literal rows.
    assert prior_item["artwork"] == actual["artwork"]
    for fmt in formats:
        old,new = (_path(directory,item,fmt) for directory,item in ((prior_dir,prior_item),(output,actual)))
        assert old.read_bytes() == new.read_bytes() and old.stat().st_ino != new.stat().st_ino
        assert new.stat().st_nlink == 1


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples", [2,8])
def test_r32_authenticate_and_reuse_selected_output_formats_without_native_redraw(tmp_path,samples,capsys,monkeypatch):
    from sciplot_core.cli import main
    from sciplot_core.panel_assembly import archive_render
    from sciplot_core.panel_assembly import native
    from sciplot_core.project_lifecycle.project_file import ProjectFileSession
    from sciplot_core.task_paper_prior_issue import issued_inventory

    archive, pid, selections, artwork_sha = _measured_selection(tmp_path,samples)
    scope = 2 if samples == 2 else 4
    original_archive = _signature(archive)
    events, reflows, saves, durations = [],[],[],[]
    render, reflow, archive_save = archive_render.render_archive_page,native._reflow_managed_head,ProjectFileSession.save

    def record_render(session,document,*args,**kwargs):
        events.append((document["revision"],kwargs.get("panel_id")))
        return render(session,document,*args,**kwargs)

    def record_reflow(root,head,*args,**kwargs):
        reflows.append(head["document"]["plot_id"])
        return reflow(root,head,*args,**kwargs)

    def record_save(session,*args,**kwargs):
        saves.append(session.path)
        return archive_save(session,*args,**kwargs)

    monkeypatch.setattr(archive_render,"render_archive_page",record_render)
    monkeypatch.setattr(native,"_reflow_managed_head",record_reflow)
    monkeypatch.setattr(ProjectFileSession,"save",record_save)

    def invoke(label,*args,code=0):
        from time import perf_counter
        started = perf_counter()
        status = main([*map(str,args),"--json"])
        durations.append({"step":label,"seconds":perf_counter()-started})
        captured = capsys.readouterr()
        assert status == code, captured
        result = json.loads(captured.out)
        (tmp_path/f"{label}.receipt.json").write_text(json.dumps(result))
        return result

    def start(label,items,*,origins=None,code=0):
        state, out = tmp_path/f"{label} approval", tmp_path/f"{label} released"
        body = {"version":1,"mode":"review","title":label,"project_file":str(archive),
                "expected_project_id":pid,"out":str(out),"items":items}
        if origins is not None:
            used = dict.fromkeys(item["reuse_from"]["issue_id"] for item in items if "reuse_from" in item)
            body["reuse_issues"] = {key:origins[key] for key in used}
        result = invoke(label,"task","paper","start","--request",wire(tmp_path,label,body),"--paper-dir",state,code=code)
        assert not out.exists()
        return result,state,out

    def approve(label,stage,*,moved=None):
        held,state,out = stage
        additional = ["--project-file",str(moved)] if moved else []
        approved = invoke(label,"task","paper","approve",state,"--review-id",held["review_id"],*additional)
        assert approved["status"] == "complete"
        return approved["result"]["items"],out

    def issued(label,items,formats):
        count = len(events)
        stage = start(label,[{**item,"formats":formats} for item in items])
        assert stage[0]["status"] == "needs_review"
        finished, directory = approve(label+"-installed",stage)
        assert len(events)-count == scope
        return {"paper_dir":str(stage[1]),"review_id":stage[0]["review_id"],"delivery_dir":str(directory)},finished

    narrow_input = [{**row,"label":selections[1-index]["label"]} if index<2 else row
                    for index,row in enumerate(selections)]
    narrow_ref, narrow_items = issued("native-narrow",narrow_input,NARROW)
    full_ref, full_items = issued("native-full",selections,FULL)
    narrow_dir = Path(narrow_ref["delivery_dir"]).rename(tmp_path/"Filed exact narrow issue")
    narrow_ref["delivery_dir"] = str(narrow_dir)
    full_dir = Path(full_ref["delivery_dir"])
    narrow_base,full_base = _inventory(narrow_dir),_inventory(full_dir)
    assert len(narrow_base) == 2*scope and len(full_base) == 3*scope
    for ref, directory, formats in ((narrow_ref,narrow_dir,NARROW),(full_ref,full_dir,FULL)):
        choices = issued_inventory(Path(ref["paper_dir"]),directory,pid)
        assert choices["review_id"] == ref["review_id"] and len(choices["items"]) == scope
        assert all(set(item["formats"]) == set(formats) for item in choices["items"])
    assert len(reflows) >= 2*scope
    events.clear()
    reflows.clear()

    def adopt(items,issue,formats):
        return [{**selected,"formats":formats,"reuse_from":{
                    "issue_id":issue,"prior_label":prior["label"],"page_id":selected["expected_page"]["page_id"],
                    **({"panel_id":selected["panel_id"]} if "panel_id" in selected else {})}}
                for selected,prior in zip(selections,items,strict=True)]

    origins = {"narrow":narrow_ref,"full":full_ref}
    narrow_ready = adopt(narrow_items,"narrow",NARROW)
    full_to_full = adopt(full_items,"full",FULL)
    full_ready = adopt(full_items,"full",NARROW)

    wrong = deepcopy(full_ready)
    wrong[0]["reuse_from"]["issue_id"] = "narrow"
    assert start("wrong-same-label",wrong,origins=origins,code=1)[0]["reason_code"] == "paper_prior_issue_page_mismatch"
    stale = deepcopy(full_ready)
    stale[1]["policy"] = "current"
    assert start("past-is-not-current",stale,origins=origins,code=1)[0]["reason_code"] == "assembly_revision_conflict"
    assert start("narrow-has-no-tiff",adopt(narrow_items,"narrow",FULL),
                 origins=origins,code=1)[0]["reason_code"] == "paper_prior_issue_formats"

    for fmt in FULL:
        original = _path(full_dir,full_items[0],fmt)
        exact = original.read_bytes()
        original.write_bytes(exact+b"not the approved source")
        try:
            select = full_to_full if fmt=="tiff_300" else full_ready
            assert start(f"tampered-{fmt}",select,origins=origins,code=1)[0]["reason_code"] == "paper_prior_issue_artifacts"
        finally:
            original.write_bytes(exact)
    original = _path(narrow_dir,narrow_items[0],"source_data")
    held_missing = original.rename(tmp_path/"Quarantined approved original.csv")
    try:
        assert start("requested-csv-missing",narrow_ready,origins=origins,code=1)[0]["reason_code"] == "paper_prior_issue_artifacts"
    finally:
        held_missing.rename(original)
    assert not events and not reflows and not saves and _signature(archive) == original_archive

    for key,prior,folder,items,formats in (
            ("narrow-to-narrow",narrow_items,narrow_dir,narrow_ready,NARROW),
            ("full-to-full",full_items,full_dir,full_to_full,FULL)):
        stage = start(key,items,origins=origins)
        actual,out = approve(key+"-installed",stage)
        assert len(_inventory(out)) == scope*len(formats)
        for old,new in zip(prior,actual,strict=True):
            assert new["artifact_origin"]["kind"] == "prior_issue"
            _verified_prior_item(old,new,folder,out,formats)

    no_tiff = _path(full_dir,full_items[0],"tiff_300")
    temporary = no_tiff.rename(tmp_path/"Unrequested media offline.tiff")
    bad_tiff = _path(full_dir,full_items[1],"tiff_300")
    taken = bad_tiff.read_bytes()
    bad_tiff.write_bytes(taken+b"unused corrupted media")
    try:
        stage = start("full-to-narrow",full_ready,origins=origins)
        actual,out = approve("select-narrow-full-source",stage)
        assert len(_inventory(out)) == scope*2
        for old,new in zip(full_items,actual,strict=True):
            assert new["artifact_origin"]["kind"] == "prior_issue"
            narrowed_old = {**old,"formats":NARROW,"exports":[entry for entry in old["exports"] if entry["format"] in NARROW]}
            for key in ("dpi","tiff_source_pdf_sha256"):
                narrowed_old.pop(key,None)
            _verified_prior_item(narrowed_old,new,full_dir,out,NARROW)
    finally:
        bad_tiff.write_bytes(taken)
        temporary.rename(no_tiff)
    assert not events and not reflows and not saves and _signature(archive) == original_archive
    assert _inventory(narrow_dir) == narrow_base and _inventory(full_dir) == full_base

    # Deliberately change the physical current Main, and only Main. This is
    # separate from paper delivery; count the native proof work independently.
    active_main = _pin(archive,"main")
    _layout(archive,"main",active_main["revision"],[{"op":"set_page","width_mm":287,"height_mm":222}])
    changed_baseline = _signature(archive)
    assert changed_baseline != original_archive
    selected = deepcopy(full_ready)
    selected[0] = {**selections[0],"expected_page":_pin(archive,"main"),"formats":NARROW}
    assert selected[0]["expected_page"]["revision"] == active_main["revision"]+1
    older_csv = _path(full_dir,full_items[1],"source_data")
    raw = older_csv.read_bytes()
    older_csv.write_bytes(raw+b"tampered requested history")
    try:
        refusal,_,_ = start("mixed-invalid-before-native",selected,origins=origins,code=1)
        assert refusal["reason_code"] == "paper_prior_issue_artifacts"
        assert not events and not reflows and not saves and _signature(archive) == changed_baseline
    finally:
        older_csv.write_bytes(raw)
    freshly_laid_out = start("mixed-one-genuine-change",selected,origins=origins)
    assert freshly_laid_out[0]["status"] == "needs_review"
    assert events == [(selected[0]["expected_page"]["revision"],None)] and reflows and not saves
    reflows_done = list(reflows)
    assert _signature(archive) == changed_baseline

    previous_narrow = narrow_dir.rename(tmp_path/"Original narrow issue relocated away")
    previous_full = full_dir.rename(tmp_path/"Original full issue relocated away")
    Path(narrow_ref["paper_dir"]).rename(tmp_path/"Prior narrow approval unavailable")
    Path(full_ref["paper_dir"]).rename(tmp_path/"Prior full approval unavailable")
    archive = archive.rename(tmp_path/"Moved exact manuscript after review.sciplot")
    actual,out = approve("mixed-exact-approved-after-rename",freshly_laid_out,moved=archive)
    assert actual[0]["artifact_origin"]["kind"] == "native"
    actual_current = _physical(actual[0],out,NARROW)
    assert actual_current[0] != _physical(full_items[0],previous_full,FULL)[0]
    assert actual[1]["expected_page"]["revision"] < actual[0]["expected_page"]["revision"]
    assert artwork_sha in json.dumps(actual[1]["artwork"])
    assert _physical(actual[1],out,NARROW)[1] > 0
    for old,new in zip(full_items[1:],actual[1:],strict=True):
        assert new["artifact_origin"]["kind"] == "prior_issue"
        _verified_prior_item(old,new,previous_full,out,NARROW)
    final = _inventory(out)
    repeated, same = approve("mixed-lookup-no-duplicate-install",freshly_laid_out,moved=archive)
    assert repeated == actual and same == out and _inventory(same) == final
    assert len(final) == scope*2 and _signature(archive) == changed_baseline
    assert len(events) == 1 and reflows == reflows_done and not saves
    assert _inventory(previous_narrow) == narrow_base and _inventory(previous_full) == full_base
    (tmp_path/"native-measurements.json").write_text(json.dumps({"scope":scope,"timings":durations,
        "native_page_renders":len(events),"changed_page_native_panel_renders":len(reflows),
        "final_artifacts":{name:hash for name,(hash,_inode) in final.items()}},indent=2))
