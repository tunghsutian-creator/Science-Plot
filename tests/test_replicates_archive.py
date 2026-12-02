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
