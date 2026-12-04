"""Native old saved coordinates, portable history, and installed-but-unacknowledged replay."""
import csv
import json

import pytest

from r10_native_cold_pair import _artifact_proof
from test_legacy_conversion import _original
from test_legacy_saved_plot import _tree
from test_project_history_recovery_native import _figure_item

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.project_lifecycle import legacy_portable
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed


def _cli(capsys):
    def call(*args, code=0):
        returned = main([*map(str,args),"--json"])
        output = capsys.readouterr()
        parsed = json.loads(output.out)
        assert returned == code, (args, parsed)
        return parsed
    return call


def _write(path, value):
    path.write_text(json.dumps(value))
    return path


def _open(c, path, plot_id=None):
    return c("plot","open",path,"--direct",*(("--figure",plot_id) if plot_id else ()))


def _edit(c, path, before, wire, label):
    expected = before["revision_token"]
    req = {"mode":"plan", "plot_id":before["plot_id"], "base_revision":before["revision"],
           "expected_project_id":before["project_id"], "expected_revision":expected,
           "property":"axis.label","target_id":"axis:x","value":label,"idempotency_key":f"edit-{label}"}
    action = c("plot","intent",path,"--request",_write(wire,req),"--direct")
    result = c("plot","intent",path,"--request",_write(wire,action["apply_request"]),"--direct")
    assert result["saved"] and result["revision"] == before["revision"]+1
    return _open(c,path,before["plot_id"])


@pytest.mark.comprehensive
def test_fresh_old_native_conversion_recovers_exact_unconfirmed_portable_without_the_vsz(tmp_path,capsys,monkeypatch):
    c=_cli(capsys)
    old, native = _original(tmp_path)
    original = _tree(old)
    native_hash=file_sha256(native)
    output=tmp_path/"Output.sciplot"
    real=legacy_portable.create_project_file
    calls=[]

    def installed_but_unacknowledged(path,store,**options):
        receipt=real(path,store,**options)
        calls.append(receipt)
        raise ProjectFileSaveUnconfirmed(receipt)

    monkeypatch.setattr(legacy_portable,"create_project_file",installed_but_unacknowledged)
    args=("project","legacy-convert",old,"--out",output)
    first=c(*args,code=1)
    assert first["reason_code"]=="legacy_portable_delivery_unconfirmed" and len(calls)==1 and output.is_file()
    pristine=file_sha256(output),output.stat().st_ino
    assert _tree(old)==original
    old.rename(tmp_path/"Offline originals")
    saved=c(*args)
    assert saved["status"]=="already_saved" and len(calls)==1 and (file_sha256(output),output.stat().st_ino)==pristine
    assert saved["original_vsz"]["sha256"]==native_hash and saved["original_vsz"]["embedded_member"].endswith(".vsz")
    moved=output.rename(tmp_path/"Moved project.sciplot")
    report=c(*args,"--moved-output",moved)
    assert report["revision_token"]==saved["revision_token"] and report["sha256"]==pristine[0] and not output.exists()
    foreign=tmp_path/"foreign.sciplot"
    foreign.write_bytes(b"not the native archive")
    assert c(*args,"--moved-output",foreign,code=1)["reason_code"]=="legacy_portable_destination_conflict"
    current=_open(c,moved)
    advanced=_edit(c,moved,current,tmp_path/"intent.json","Refined time (s)")
    assert advanced["scientific_hash"]==saved["scientific_hash"] and advanced["revision"]==1
    assert c(*args,"--moved-output",moved)["revision_token"]==saved["revision_token"]
    assert len(calls)==1


@pytest.mark.comprehensive
def test_existing_standalone_r1_preserves_old_and_current_native_delivery_after_all_legacy_paths_move(tmp_path,capsys):
    from managed_plot_helpers import patch

    c=_cli(capsys)
    old,native=_original(tmp_path)
    standalone=tmp_path/"Legacy converted directory"
    original=_tree(old)
    legacy = c("project","legacy-convert",native,"--out",standalone)
    initial=_open(c,legacy["plot"])
    newer=c("plot","patch",legacy["plot"],"--request",_write(tmp_path/"old-patch.json",
                patch(initial,"legacy-style","axis.label","Elapsed time (s)","axis:x")),"--direct")
    assert newer["revision"]==1 and newer["scientific_hash"]==initial["scientific_hash"]
    before=_tree(standalone)
    assert _tree(old)==original
    exact_path=tmp_path/"Retained with its original.sciplot"
    exact=c("project","bundle-export",legacy["plot"],"--out",exact_path,"--single-file")
    assert exact["original_vsz"]["custody"]=="embedded_exact"
    from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
    with project_file_read_session(exact_path,logical=True) as opened:
        member=exact["original_vsz"]["embedded_member"]
        assert opened.store.observe_members((member,),projection=False).members[member].data==native.read_bytes()
    original_vsz=native.read_bytes()
    native.write_bytes(original_vsz+b"\n# This is a different saved native document.\n")
    changed=c("project","bundle-export",legacy["plot"],"--out",tmp_path/"Unverified original.sciplot","--single-file")
    assert changed["original_vsz"]["custody"]=="not_embedded_unverified"
    assert changed["original_vsz"]["embedded_member"] is None
    assert changed["revision_token"]==exact["revision_token"]
    native.write_bytes(original_vsz)
    old.rename(tmp_path/"Offline original VSZ")
    legacy_replayed=c("project","legacy-convert",native,"--out",standalone)
    assert legacy_replayed["status"]=="already_saved" and legacy_replayed["revision"]==1
    output=tmp_path/"Preserved.sciplot"
    args=("project","bundle-export",legacy["plot"],"--out",output,"--single-file")
    pack=c(*args)
    assert pack["original_vsz"]["embedded_member"] is None
    assert pack["original_vsz"]["custody"]=="not_embedded_missing"
    assert _tree(standalone)==before
    assert [x["revision"] for x in pack["retained_revisions"]]==[0,1]
    assert pack["plot_id"]==legacy["plot_id"]
    assert pack["revision_token"]["presentation_hash"]==newer["presentation_hash"]
    original_token, previous_token = pack["retained_revisions"]
    standalone.rename(tmp_path/"Offline former workspace")
    moved=output.rename(tmp_path/"Moved history.sciplot")
    now=_open(c,moved)
    assert now["revision_token"]==previous_token
    assert c(*args,"--moved-output",moved)["revision_token"]==previous_token
    edited=_edit(c,moved,now,tmp_path/"on-portable.json","Independent native label")
    assert edited["revision"]==2 and edited["scientific_hash"]==initial["scientific_hash"]
    state,out=tmp_path/"Publication review",tmp_path/"Publication outputs"
    req={"version":1,"mode":"review","title":"Selected exact saved native coordinates",
         "project_file":str(moved),"expected_project_id":pack["project_id"],"out":str(out),
         "items":[_figure_item(original_token,"Prior",policy="exact"),
                  _figure_item(previous_token,"Preserved",policy="exact"),
                  _figure_item(edited["revision_token"],"Current")]}
    proof=c("task","paper","start","--request",_write(tmp_path/"paper.json",req),"--paper-dir",state)
    assert c("task","paper","approve",state,"--review-id",proof["review_id"])["status"]=="complete"
    assert len(_artifact_proof(out))==3
    physical={}
    for file in out.glob("*.csv"):
        with file.open(newline="") as stream:
            rows=list(csv.DictReader(stream))
        assert {row["source_sha256"] for row in rows}=={pack["coordinate_sha256"]}
        physical[file.name.split("_")[1]]={(int(row["row_0"]),int(row["column_0"]),float(row["raw_value"]),row["raw_unit"]) for row in rows}
    exact={(row,0,x,"s") for row,x in zip(range(2,5),(0.,1.,2.), strict=True)}
    exact|={(row,1,y,"V") for row,y in zip(range(2,5),(1.,3.,2.), strict=True)}
    assert all(value==exact for value in physical.values())
