"""Original mechanical repeats join an existing frequency figure in one relocatable file."""
import json
import math
import os
import subprocess
import sys
from pathlib import Path

from sciplot_core._paths import REPO_ROOT
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure


def cli(root, *args):
    proc = subprocess.run([str(REPO_ROOT / "skill/scripts/sciplot"), *map(str,args), "--json"],
                          env={**os.environ,"SCIPLOT_PYTHON":sys.executable}, cwd=root,
                          text=True,capture_output=True,timeout=90)
    assert proc.returncode==0, proc.stdout+proc.stderr
    return json.loads(proc.stdout)


def start(root, name, wire):
    req=root/(name+".json")
    req.write_text(json.dumps({"version":1,"action":"create",**wire}))
    return cli(root,"task","start","--request",req,"--task-dir",root/(name+"-task"))


def mixed_archive(root):
    source = root/"frequency.csv"
    source.write_text("Angular Frequency,Storage Modulus\nE2,E2\nrad/s,Pa\n1,30\n10,50\n100,70\n")
    project=root/"paper.sciplot"
    freq=start(root,"frequency",{"project_file":str(project),"sources":[str(source)],
        "intent":{"rule_id":"rheology_frequency_sweep","x":{"quantity":"angular_frequency","unit":"rad/s"},
                  "y":{"quantity":"storage_modulus","unit":"Pa"}}})["result"]
    original=root/"raw strengths.csv"
    original.write_text("Sample,Strength (MPa)\n01,10\n1,20\n01,14\n1,\n1,24\n")
    mech=start(root,"strength",{"append_to":str(project),"expected_generation":freq["generation"],"source":str(original),
        "missing_values":"exclude","categorical":{"sample_column":0,"value_columns":[{"column_index":1}],
            "mode":"mean_sample_sd_n","table_selection":{"sheet":None,"header_rows":[0],"data_start_row":1,"data_end_row":6}}})["result"]
    source.unlink()
    original.unlink()
    return project,freq,mech


def evidence(path, plot_id):
    with project_file_figure(path,plot_id) as (_,owner,document),owner.query_scope(owner.attachment.root):
        return resolve_provenance_value(owner.attachment.root,document,"replicate_evidence")


def test_raw_replicates_append_to_frequency_and_reopen_without_originals(tmp_path):
    root=tmp_path.resolve()
    project,freq,mech=mixed_archive(root)
    moved=root/"moved.sciplot"
    project.rename(moved)
    groups=evidence(moved,mech["plot_id"])["groups"]
    assert [(g["sample"],g["unit"],g["n"],g["mean"],g["sample_sd"]) for g in groups]==[
        ("01","MPa",2,12.,math.sqrt(8)),("1","MPa",2,22.,math.sqrt(8))]
    assert groups[1]["observations"]==[{"row_index":2,"column_index":1,"value":20},
                                       {"row_index":5,"column_index":1,"value":24}]
    assert groups[1]["excluded"]==[{"row_index":4,"column_index":1}]
    with project_file_figure(moved,freq["plot_id"]) as (_,owner,doc):
        assert doc["scientific_hash"]==freq["scientific_hash"]
        assert doc["revision"]==0


def batch(root, project, request):
    src=root/"decision.json"
    src.write_text(json.dumps(request))
    return cli(root,"project","batch-data",project,"--request",src)


def test_correction_and_independent_batch_rebind_columns_and_scope(tmp_path):
    root=tmp_path.resolve()
    project,freq,mech=mixed_archive(root)
    source=root/"different layout.csv"
    source.write_text("Strength (MPa),Sample\n14,01\n20,1\n18,01\n,1\n24,1\n")
    wire={"operation":"correct_batch","mode":"plan","base_revision":0,"plot_id":mech["plot_id"],
          "expected_generation":mech["generation"],"source":str(source),"replace_samples":["01"]}
    before=project.read_bytes()
    planned=batch(root,project,wire)
    assert planned["impact"]["role_columns"]=={"sample":1,"value":0}
    assert [g["sample"] for g in planned["impact"]["changed_groups"]]==["01"]
    assert project.read_bytes()==before
    other=root/"next.sciplot"
    new={k:v for k,v in wire.items() if k!="replace_samples"}|{"operation":"new_batch","out":str(other)}
    saved=batch(root,project,batch(root,project,new)["apply_request"])
    assert project.read_bytes()==before and other.is_file() and saved["plot_id"]!=mech["plot_id"]
    corrected=batch(root,project,planned["apply_request"])
    assert corrected["revision"]==1 and corrected["plot_id"]==mech["plot_id"]
    source.unlink()
    assert [g["mean"] for g in evidence(project,mech["plot_id"])["groups"]]==[16,22]
    assert [g["mean"] for g in evidence(other,saved["plot_id"])["groups"]]==[16,22]
    with project_file_figure(project,freq["plot_id"]) as (_,_,doc):
        assert doc["scientific_hash"]==freq["scientific_hash"]


def test_batch_rejects_unselected_samples_conflicting_units_and_stale_bytes(tmp_path):
    import pytest
    from sciplot_core.project_lifecycle.batch_data import run_batch_data
    from sciplot_core.project_lifecycle.errors import EngineError

    root=tmp_path.resolve()
    project,_,mech=mixed_archive(root)
    snapshot=project.read_bytes()
    new=root/"changed.csv"
    wire={"operation":"correct_batch","mode":"plan","base_revision":0,"plot_id":mech["plot_id"],
          "expected_generation":mech["generation"],"source":str(new),"replace_samples":["01"]}
    new.write_text("Sample,Strength (MPa)\n01,12\n1,21\n01,16\n1,\n1,24\n")
    with pytest.raises(EngineError,match="unapproved sample"):
        run_batch_data(project,wire)
    new.write_text("Sample,Strength (kPa)\n01,12\n1,20\n01,16\n1,\n1,24\n")
    with pytest.raises(EngineError,match="unit"):
        run_batch_data(project,wire)
    new.write_text("Sample,Strength (MPa)\n01,12\n01,16\n")
    with pytest.raises(ValueError,match="categor|identit"):
        run_batch_data(project,wire)
    new.write_text("Sample,Strength (MPa)\n01,12\n1,20\n01,16\n1,\n1,24\n")
    plan=run_batch_data(project,wire)
    new.write_text(new.read_text().replace("01,16","01,17"))
    with pytest.raises(EngineError,match="scope changed"):
        run_batch_data(project,plan["apply_request"])
    assert project.read_bytes()==snapshot
