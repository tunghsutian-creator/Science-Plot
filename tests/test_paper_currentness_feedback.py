"""Current review no longer tells users to approve an explicitly stale selection."""

import json
from hashlib import sha256
from pathlib import Path

import pytest
from PIL import Image

from sciplot_core.panel_assembly import native
from test_paper_portfolio_atomicity import tiny_paper


@pytest.mark.comprehensive
def test_stale_current_review_names_exact_page_then_keeps_explicit_history(tmp_path, capsys, monkeypatch):
    archive, pid, _, main, _, previous, call, layout, edit, _ = tiny_paper(tmp_path,capsys)
    art = tmp_path/"Independent SI art.png"
    Image.new("RGB",(24,18),(123,89,65)).save(art)
    layout("si",[{"op":"create_page","name":"Main","rows":1,"columns":1,"width_mm":115,"height_mm":84},
                 {"op":"add_asset","id":"independent","row":0,"column":0,
                  "source":{"kind":"archive_asset_import","binding":{
                      "path":str(art),"expected_sha256":sha256(art.read_bytes()).hexdigest()}}}])
    art.unlink()
    si = call("compose","archive-inspect",archive,"--page","si")["page_token"]
    formats = ["pdf","tiff_300","source_data"]
    active = {"kind":"page","policy":"current","label":"Latest","expected_page":main,"formats":formats}
    out, task = tmp_path/"Delivery", tmp_path/"Revision review"
    request = {"version":1,"mode":"review","title":"Latest manuscript","project_file":str(archive),
               "expected_project_id":pid,"out":str(out),"items":[active]}
    cmd = tmp_path/"request.json"
    cmd.write_text(json.dumps(request))
    review = call("task","paper","start","--request",cmd,"--paper-dir",task)
    assert review["status"]=="needs_review" and len(review["items"])==1
    preview = {row["path"]:Path(row["path"]).read_bytes() for row in review["items"][0]["exports"]}
    next_head = edit(previous,"Final revised caption (s)")
    saved = archive.read_bytes()
    def refuse_renderer(*_args,**_kwargs):
        pytest.fail("Selection diagnosis scheduled a native render")
    with monkeypatch.context() as watch:
        watch.setattr(native,"_reflow_managed_head",refuse_renderer)
        listing = call("compose","archive-list",archive)
        pages = {row["page_id"]:row for row in listing["pages"]}
        assert set(pages)=={"main","si"}
        assert pages["main"]["name"]==pages["si"]["name"]=="Main"
        assert pages["main"]["figure_pins"]=="stale" and pages["si"]["figure_pins"]=="current"
        assert pages["si"]["page_token"]["member_sha256"]==si["member_sha256"]
        issue, = listing["source_issues"]
        assert issue["page_id"]=="main" and issue["panel_id"]=="plot"
        assert issue["expected_page"]==pages["main"]["page_token"]
        assert issue["current_source"]["revision"]==next_head["revision"]
        assert issue["change"]=="presentation"
        assert issue["changed"]=={"scientific":False,"presentation":True}
        inspection = call("task","paper","inspect",task,code=1)
        assert inspection["status"]=="blocked" and inspection["recorded_status"]=="needs_review"
        assert "next_step" not in inspection and "items" not in inspection
        assert inspection["blocker"]["issues"]==[issue]
        refusal = call("task","paper","approve",task,"--review-id",review["review_id"],code=1)
        assert refusal["reason_code"]=="paper_selection_changed" and refusal["issues"]==[issue]
        assert not out.exists() and archive.read_bytes()==saved
        assert all(Path(path).read_bytes()==data for path,data in preview.items())
    # The same precise earlier paper page is still an explicit historic choice.
    moved = archive.rename(tmp_path/"Renamed archived study.sciplot")
    cmd.write_text(json.dumps({**request,"project_file":str(moved),"items":[{**active,"policy":"exact"}]}))
    history = tmp_path/"Retained issue"
    retained = call("task","paper","start","--request",cmd,"--paper-dir",history)
    final = call("task","paper","approve",history,"--review-id",retained["review_id"])
    assert final["status"]=="complete" and moved.read_bytes()==saved
    proof, = final["result"]["items"]
    assert proof["expected_page"]==main and proof["panels"][0]["revision_token"]==previous
    assert {row["format"] for row in proof["exports"]}==set(formats)
