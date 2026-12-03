"""Historic native handoff names converted coordinates without claiming instrument data."""
import csv
import json
from pathlib import Path

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
from test_legacy_conversion import _original
from test_legacy_saved_plot import _tree


@pytest.mark.comprehensive
def test_portable_legacy_issues_physical_coordinates_and_keeps_prior_publication(tmp_path,capsys):
    old, native = _original(tmp_path)
    previous = _tree(old)
    native_bytes = native.read_bytes()
    native_sha = file_sha256(native)

    def call(*args,code=0):
        status = main([*map(str,args),"--json"])
        reply = json.loads(capsys.readouterr().out)
        assert status==code,(args,reply)
        return reply

    def payload(value):
        path = tmp_path/"wire.json"
        path.write_text(json.dumps(value))
        return path

    archive = tmp_path/"Converted exact native.sciplot"
    conversion = call("project","legacy-convert",old,"--out",archive)
    pid,plot = conversion["project_id"],conversion["plot_id"]
    coordinate_sha = conversion["coordinate_sha256"]
    member = conversion["original_vsz"]["embedded_member"]
    assert conversion["original_vsz"]["sha256"]==native_sha
    assert _tree(old)==previous
    with project_file_read_session(archive,logical=True) as session:
        observed = session.store.observe_members((member,),projection=False)
        assert observed.members[member].data==native_bytes
    original_token = call("plot","open",archive,"--direct")["revision_token"]

    def compose(revision,operations):
        return call("compose","archive-apply",archive,"--page","paper",
                    *(("--expected-revision",revision) if revision is not None else ()),
                    "--operations",json.dumps(operations))

    def issue(items,label):
        root,out = tmp_path/(label+" review"),tmp_path/label
        state = call("task","paper","start","--request",payload(
            {"version":1,"mode":"review","project_file":str(archive),"expected_project_id":pid,
             "title":label,"out":str(out),"items":items}),"--paper-dir",root)
        issue = call("task","paper","approve",root,"--review-id",state["review_id"])
        return root,issue["result"]["items"]

    def select(label,token,policy="current"):
        return {"kind":"page","policy":policy,"label":label,"expected_page":token,
                "formats":["pdf","tiff_300","source_data"]}

    compose(None,[{"op":"create_page","name":"Saved measurement","rows":1,"columns":1,"width_mm":125,"height_mm":94},
                  {"op":"add_figure","id":"coordinates","plot_id":plot,"row":0,"column":0}])
    page = call("compose","archive-inspect",archive,"--page","paper")["page_token"]
    old_issue, [original] = issue([select("Saved",page)],"Issued first revision")
    issued_bytes = {row["path"]:Path(row["path"]).read_bytes() for row in original["exports"]}

    old.rename(tmp_path/"Moved offline original tree")
    archive = archive.rename(tmp_path/"Moved portable.sciplot")
    edit = call("plot","intent",archive,"--direct","--request",payload({
        "mode":"plan","plot_id":plot,"base_revision":0,"expected_revision":original_token,"expected_project_id":pid,
        "property":"axis.label","target_id":"axis:x","value":"Elapsed time (s)","idempotency_key":"offline-edited-caption"}))
    changed = call("plot","intent",archive,"--direct","--request",payload(edit["apply_request"]))
    assert changed["revision"]==1
    compose(0,[{"op":"rebind_figure","id":"coordinates","expected_plot_revision":1}])
    current = call("compose","archive-inspect",archive,"--page","paper")["page_token"]
    _, (latest, previous) = issue([select("Revised",current),select("Earlier",page,"exact")],"Retained history")
    sealed = call("task","paper","inspect",old_issue)
    assert sealed["status"]=="complete" and not sealed["source_versions_current"]
    assert call("task","paper","approve",old_issue,"--review-id",sealed["review_id"],
                "--project-file",archive)["result"]["items"]==[original]
    assert all(Path(path).read_bytes()==content for path,content in issued_bytes.items())

    def evidence(item,revision):
        files = {row["format"]:row for row in item["exports"]}
        with Path(files["source_data"]["path"]).open() as source:
            rows = list(csv.DictReader(source))
        assert len(rows)==6 and {row["plot_revision"] for row in rows}=={str(revision)}
        assert {row["source_sha256"] for row in rows}=={coordinate_sha}
        assert {row["pdf_sha256"] for row in rows}=={files["pdf"]["sha256"]}
        assert all(native_sha in row["notes"] and "not original instrument data" in row["notes"] for row in rows)
        assert {(row["quantity"],row["raw_unit"],float(row["raw_value"]),int(row["row_0"])) for row in rows}=={
            ("x","s",0.,2),("x","s",1.,3),("x","s",2.,4),("y","V",1.,2),("y","V",3.,3),("y","V",2.,4)}
        return files

    evidence(original,0)
    old_files, current_files = evidence(previous,0),evidence(latest,1)
    import fitz
    from PIL import Image

    with fitz.open(old_files["pdf"]["path"]) as before,fitz.open(current_files["pdf"]["path"]) as after:
        assert before[0].rect==after[0].rect
        assert "Elapsed time" not in before[0].get_text() and "Elapsed time" in after[0].get_text()
        assert before[0].get_drawings() and after[0].get_drawings()
    for path in (old_files["tiff_300"]["path"],current_files["tiff_300"]["path"]):
        with Image.open(path) as image:
            assert image.info["dpi"]==(300.0,300.0)
