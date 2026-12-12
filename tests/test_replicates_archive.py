"""Original mechanical repeats join an existing frequency figure in one relocatable file."""
import pytest

import json
import math
import os
import subprocess
import sys

from sciplot_core._paths import REPO_ROOT
from sciplot_core.plot_engine.content_store import resolve_provenance_value
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.project_lifecycle.context import repository_scope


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
        "missing_values":"exclude","categorical":{"sample_column":0,"condition_column":None,"value_columns":[{"column_index":1}],
            "mode":"mean_sample_sd_n","series_styles":[{"label":"01","color":"#123456"}],
            "table_selection":{"sheet":None,"header_rows":[0],"data_start_row":1,"data_end_row":6}}})["result"]
    source.unlink()
    original.unlink()
    return project,freq,mech


def evidence(path, plot_id):
    with project_file_figure(path,plot_id) as (_,owner,document),repository_scope(owner),owner.backend_scope(),owner.query_scope(owner.attachment.root):
        return resolve_provenance_value(owner.attachment.root,document,"replicate_evidence")


@pytest.mark.comprehensive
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
    # A low-level managed client cannot replace 01 by 1 or relabel these values as kPa.
    from copy import deepcopy
    import pytest
    from sciplot_core.plot_engine.categorical_replicates import resolve_document_replicates
    from sciplot_core.plot_engine.content_store import resolve_document_content

    with project_file_figure(moved,mech["plot_id"]) as (_,owner,doc),repository_scope(owner),owner.backend_scope(),owner.query_scope(owner.attachment.root):
        science=resolve_document_content(owner.attachment.root,doc)["scientific"]
        for field,wrong in [("sample","1"),("y_unit","kPa")]:
            altered=deepcopy(science)
            altered["mappings"]["layer:group:0"][field]=wrong
            with pytest.raises(ValueError,match="original specimen"):
                resolve_document_replicates(altered)
    with project_file_figure(moved,freq["plot_id"]) as (_,owner,doc):
        assert doc["scientific_hash"]==freq["scientific_hash"]
        assert doc["revision"]==0


def batch(root, project, request):
    src=root/"decision.json"
    src.write_text(json.dumps(request))
    return cli(root,"project","batch-data",project,"--request",src)


@pytest.mark.comprehensive
def test_correction_and_independent_batch_rebind_columns_and_scope(tmp_path):
    root=tmp_path.resolve()
    project,freq,mech=mixed_archive(root)
    source=root/"different layout.csv"
    source.write_text("Strength (MPa),Sample\n14,01\n24,1\n18,01\n,1\n20,1\n")
    wire={"operation":"correct_batch","mode":"plan","base_revision":0,"plot_id":mech["plot_id"],
          "expected_generation":mech["generation"],"source":str(source),"replace_samples":["01"]}
    # Use the actual paper and SI page readers, not synthetic page dictionaries.
    for key,plot in [("paper",mech),("si",freq)]:
        ops = [{"op":"create_page","name":key,"rows":1,"columns":1,"width_mm":116,"height_mm":94},
               {"op":"add_figure","id":"panel1","plot_id":plot["plot_id"],"row":0,"column":0}]
        cli(root,"compose","archive-apply",project,"--page",key,"--operations",json.dumps(ops))
    with project_file_figure(project,mech["plot_id"]) as (session,_,_):
        wire["expected_generation"]=session.opened_generation
    (root/"scratch").mkdir()
    wire["source"]=str(root)+"/scratch/../"+source.name
    before=project.read_bytes()
    planned=batch(root,project,wire)
    from hashlib import sha256
    from sciplot_core.project_lifecycle.batch_data import prepare_batch_data

    captured = root / "sealed-repeats.csv"
    captured.write_bytes(source.read_bytes())
    source.write_text("Not the claimed retest,Neither a sample nor a modulus\n")
    with project_file_figure(project, mech["plot_id"], exact_plot_id=True) as (session, owner, document):
        joined = prepare_batch_data(project, {**wire, "source": str(source)}, session=session, owner=owner,
                                    document=document, sealed_path=captured,
                                    sealed_sha256=sha256(captured.read_bytes()).hexdigest())
    paper_panel = [{"page_id": "paper", "name": "paper", "panels": ["panel1"]}]
    assert planned["impact"]["referencing_pages"] == paper_panel
    # The held preparation defers page reads until the whole checkpoint is reviewed.
    assert joined.impact == {**planned["impact"], "referencing_pages": []}
    assert joined.source_sha256 == planned["apply_request"]["source_sha256"]
    assert project.read_bytes() == before
    source.write_bytes(captured.read_bytes())
    fresh = root / "next strengths.csv"
    fresh.write_text("Strength (MPa),Sample\n19,01\n24,1\n18,01\n,1\n20,1\n")
    catalog = cli(root, "project", "catalog", project)
    target = {"plot_id": mech["plot_id"], "base_revision": 0}
    checkpoint = {
        "mode": "review", "expected_project_id": catalog["project_id"],
        "expected_generation": wire["expected_generation"], "idempotency_key": "Scoped retest page lookup",
        "operations": [
            {**target, "kind": "scoped_retest", "source": str(source), "replace_samples": ["01"]},
            {**target, "kind": "new_runs", "source": str(fresh), "figure_id": "additional-strength"},
        ],
    }
    request = root / "checkpoint.json"
    request.write_text(json.dumps(checkpoint))
    review = cli(root, "plot", "replace-series-source", project, "--request", request, "--direct")
    retest, = [use for use in review["uses"] if use["action"] == "scoped_retest"]
    assert retest["plot_id"] == mech["plot_id"]
    assert retest["impact"] == planned["impact"]
    assert sorted((row["page_id"], row["panel_id"], row["status"]) for row in review["page_impact"]) == [
        ("paper", "panel1", "current"), ("si", "panel1", "unaffected"),
    ]
    assert planned["impact"]["role_columns"]=={"sample":1,"value":0}
    rebound=next(group for group in planned["impact"]["source_groups_rebound"] if group["sample"]=="1")
    assert rebound["original_cells_changed"] and [p["value"] for p in rebound["observations_before"]]==[20,24]
    assert [p["value"] for p in rebound["observations_after"]]==[24,20]
    assert rebound["excluded_before"]==[{"row_index":4,"column_index":1}]
    assert rebound["excluded_after"]==[{"row_index":4,"column_index":0}]
    assert [g["sample"] for g in planned["impact"]["changed_groups"]]==["01"]
    assert project.read_bytes()==before
    other=root/"next.sciplot"
    new={k:v for k,v in wire.items() if k!="replace_samples"}|{"operation":"new_batch","out":str(other)}
    saved=batch(root,project,batch(root,project,new)["apply_request"])
    assert project.read_bytes()==before and other.is_file() and saved["plot_id"]!=mech["plot_id"]
    corrected=batch(root,project,planned["apply_request"])
    assert corrected["revision"]==1 and corrected["plot_id"]==mech["plot_id"]
    source.unlink()
    page=cli(root,"compose","archive-export-pdf",project,"--page","si","--expected-revision","0","--out",root/"si.pdf")
    assert page["panels"][0]["evidence"]["scientific_data_preserved"] and (root/"si.pdf").is_file()
    assert [(p["page_id"],p["change"]) for p in cli(root,"compose","archive-list",project)["source_issues"]]==[("paper","scientific")]
    assert [g["mean"] for g in evidence(project,mech["plot_id"])["groups"]]==[16,22]
    assert [g["mean"] for g in evidence(other,saved["plot_id"])["groups"]]==[16,22]
    from sciplot_core.plot_ir.figure_document import figure_spec
    for archive, plot in ((project,corrected),(other,saved)):
        with project_file_figure(archive,plot["plot_id"]) as (_,_,doc):
            assert figure_spec(doc)["views"][0]["layers"][0]["marks"][0]["style"]["fill_color"] == "#123456"
    with project_file_figure(project,freq["plot_id"]) as (_,_,doc):
        assert doc["scientific_hash"]==freq["scientific_hash"]


@pytest.mark.comprehensive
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


@pytest.mark.comprehensive
def test_new_batch_metadata_and_identity_follow_its_own_original(tmp_path):
    from sciplot_core.foundation.file_hashing import file_sha256

    root=tmp_path.resolve()
    project=root/"manual.sciplot"
    old=root/"old.csv"
    old.write_text("Sample,Strength\nE0,10\nE0,14\nE2,20\nE2,24\n")
    def declare(path, col):
        return {"source_sha256":file_sha256(path),"sheet":None,"column_index":col,"field":"unit","value":"MPa",
                "evidence":{"kind":"user_statement","asserted_by":"instrument operator","statement":"Strength is in MPa."}}
    result=start(root,"manual",{"project_file":str(project),"source":str(old),
        "categorical":{"sample_column":0,"condition_column":None,"value_columns":[{"column_index":1}],
          "metadata_confirmations":[declare(old,1)],"mode":"mean_sample_sd_n",
          "table_selection":{"sheet":None,"header_rows":[0],"data_start_row":1,"data_end_row":5}}})["result"]
    old.unlink()
    new=root/"incoming.csv"
    new.write_text("Strength,Sample\n26,E5\n30,E5\n21,E6\n25,E6\n32,E7\n36,E7\n")
    out=root/"b.sciplot"
    wire={"operation":"new_batch","mode":"plan","base_revision":0,"plot_id":result["plot_id"],
          "expected_generation":result["generation"],"source":str(new),"out":str(out),"metadata_confirmations":[declare(new,0)]}
    original=project.read_bytes()
    plan=batch(root,project,wire)
    assert plan["impact"]["new_batch_groups"] == [["E5",""],["E6",""],["E7",""]]
    saved=batch(root,project,plan["apply_request"])
    assert original==project.read_bytes()
    assert [(g["sample"],g["mean"]) for g in evidence(out,saved["plot_id"])["groups"]]==[("E5",28),("E6",23),("E7",34)]


@pytest.mark.comprehensive
def test_correction_keeps_custom_ticks_and_previews_unselected_cell_reassignment(tmp_path):
    from sciplot_core.plot_ir.figure_document import figure_spec

    root=tmp_path.resolve()
    project,_,mech=mixed_archive(root)
    edit=root/"ticks.json"
    edit.write_text(json.dumps({"idempotency_key":"explicit-y-ticks","plot_id":mech["plot_id"],
        "base_revision":0,"mode":"apply","property":"axis.ticks","target_id":"axis:y","value":[0,22.5]}))
    cli(root,"plot","intent",project,"--request",edit,"--direct")
    new=root/"different measurements.csv"
    # For group 01 the set of readings stays the same, but which specimen row reports each
    # value changes. Its physical row and column positions did not move.
    new.write_text("Sample,Strength (MPa)\n01,14\n1,3\n01,10\n1,\n1,5\n")
    with project_file_figure(project,mech["plot_id"]) as (session,_,document):
        revision=document["revision"]
        generation=session.opened_generation
    wire={"operation":"correct_batch","mode":"plan","base_revision":revision,"plot_id":mech["plot_id"],
          "expected_generation":generation,"source":str(new),"replace_samples":["1"]}
    plan=batch(root,project,wire)
    assert [item["sample"] for item in plan["impact"]["changed_groups"]]==["1"]
    cells=next(g for g in plan["impact"]["source_groups_rebound"] if g["sample"]=="01")
    assert cells["original_cells_changed"]
    assert [x["row_index"] for x in cells["observations_before"]]==[1,3]
    assert [x["row_index"] for x in cells["observations_after"]]==[1,3]
    assert [x["value"] for x in cells["observations_after"]]==[14,10]
    batch(root,project,plan["apply_request"])
    with project_file_figure(project,mech["plot_id"]) as (_,_,doc):
        spec=figure_spec(doc)
        assert next(axis for axis in spec["views"][0]["axes"] if axis["id"]=="axis:y")["ticks"]==[0,22.5]
        assert next(scale for scale in spec["scales"] if scale["dimension"]=="y")["domain"][1]>=22.5
