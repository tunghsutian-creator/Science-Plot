"""One offline categorical study: edit, rebind only the chosen paper, release current and historical data."""
import json
from statistics import stdev
from time import monotonic

from openpyxl import Workbook
import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from test_archive_historical_page_publication import _triplet
from test_selected_paper_source_data import _publication
from test_task_ordinary_categorical_native import _cli


@pytest.mark.comprehensive
@pytest.mark.parametrize("size", [2, 8])
def test_categorical_handoff_current_and_exact_history(tmp_path, size):
    times = {}
    def cold(label, *args, success=True):
        start = monotonic()
        result = _cli(*args, success=success)
        times[label] = round(monotonic()-start, 3)
        return result
    def wire(name, obj):
        path = tmp_path / (name+".json")
        path.write_text(json.dumps(obj))
        return path
    def page(name, ops, revision=None):
        return cold(name+" compose "+str(revision), "compose", "archive-apply", archive, "--page", name,
                    *(("--expected-revision",revision) if revision is not None else ()), "--operations", json.dumps(ops))
    def publish(name, rev, dest, old=False):
        return _triplet(cold(dest, "compose","archive-export-source-data",archive,"--page",name,
            "--expected-revision",rev,"--out",tmp_path/dest,"--project-id",pid,"--formats","pdf,tiff_300,source_data",
            *(("--source-policy","exact_saved_bindings","--expected-generation",cold("history generation","project","catalog",archive)["generation"]) if old else ())))
    archive = tmp_path / "Categorical.sciplot"
    src = tmp_path / "Lab.xlsx"
    wb = Workbook()
    wb.remove(wb.active)
    order = [f"S{i:02}" for i in range(size)]
    for mode in ("given_values", "mean_sample_sd_n"):
        ws = wb.create_sheet(mode)
        ws.append(["Sample","Condition","Strength (MPa)","Ignore"])
        for i, sample in enumerate(order):
            for j, condition in enumerate(["Dry","Wet"]):
                for k in range(1 if mode=="given_values" else 3):
                    ws.append([sample,condition,1+i*3+j*13+k,"NOT DISCLOSED"])
    wb.save(src)
    sha = file_sha256(src)
    prior = []
    for mode in ("given_values","mean_sample_sd_n","given_values"):
        dest = ({"append_to":str(archive),"expected_generation":prior[-1]["generation"]} if prior
                else {"project_file":str(archive)})
        binding = {"source_sha256":sha,"mode":mode,"sample_column":0,"condition_column":1,
                   "value_columns":[{"column_index":2}],"category_order":order,"condition_order":["Dry","Wet"],
                   "table_selection":{"sheet":mode,"header_rows":[0],"data_start_row":1,
                     "data_end_row":wb[mode].max_row}}
        task = f"create{len(prior)}"
        req = wire(task, {"version":1,"action":"create","source":str(src),"categorical":binding,**dest})
        if mode == "mean_sample_sd_n" and size == 8:
            # The default sample hues need 16 distinct swatches. A fixed
            # 60 mm panel must refuse the crowding without appending a plot.
            before = file_sha256(archive)
            refused = cold("dense", "task", "start", "--request", req, "--task-dir",
                           tmp_path / "dense-draft", success=False)
            assert refused["blocker"]["reason_code"] == "figure_layout_legend_no_space"
            issue, = refused["blocker"]["issues"]
            assert issue["entry_count"] == 16 and issue["required_size_mm"][1] > issue["available_size_mm"][1]
            assert file_sha256(archive) == before
            # Specify one color per condition for this eight-sample paper.
            binding["series_styles"] = [{"label": "Dry", "color": "#94B6EF"},
                                        {"label": "Wet", "color": "#4472C4"}]
            req = wire(task+"-conditions", {"version": 1, "action": "create", "source": str(src),
                                            "categorical": binding, **dest})
        saved = cold(task,"task","start","--request",req,"--task-dir",tmp_path/(task+"task"))
        assert saved["status"]=="complete", saved
        prior.append(saved["result"])
    pid = prior[0]["project_id"]
    for name, indexes in (("paper",[0,1]),("si",[2])):
        ops = [{"op":"create_page","name":name,"rows":1,"columns":len(indexes),"width_mm":180,"height_mm":100}]
        ops += [{"op":"add_figure","id":"panel"+str(n),"plot_id":prior[n]["plot_id"],"row":0,"column":i}
                for i,n in enumerate(indexes)]
        assert page(name,ops)["revision"] == 0
    src.unlink()
    archive = archive.rename(tmp_path/"Offline.sciplot")
    old_rows, old_visual = publish("paper",0,"before")
    _, si_visual = publish("si",0,"unselected-before")
    saved_si = cold("si0","compose","archive-inspect",archive,"--page","si")
    targets = []
    for n, previous in enumerate(prior[:2]):
        opened = cold(f"open{n}","plot","open",archive,"--direct","--figure",previous["plot_id"])
        state = opened["edit_targets"]["figure:main"]["categorical_display"]["current"]
        series = next(iter(state["series_styles"]))
        edit = {"category_aliases":{order[0]:"Control"},"series_styles":{series:{"label":"Air",
            "color":"#117733",**({"marker":"diamond","marker_fill_mode":"open"} if n==0 else {})}},
            "legend":{"location":"top-right","columns":1}}
        targets.append({"revision_token":previous["revision_token"],"edits":[{"property":"categorical.display",
                        "target_id":"figure:main","value":edit}]})
    req = {"mode":"plan","idempotency_key":"Paper categorical cohort","expected_project_id":pid,
           "expected_generation":opened["generation"],"targets":targets}
    def submit(label, req): return cold(label,"project","style-cohort",archive,"--request",wire(label,req))
    plan = submit("review",req)
    assert {p["panel_id"] for p in plan["page_bindings"]} == {"panel0","panel1"}
    submit("apply",plan["apply_request"])
    current_si = cold("si1","compose","archive-inspect",archive,"--page","si")
    assert (current_si["revision"], current_si["panels"]) == (saved_si["revision"], saved_si["panels"])
    _, si_after = publish("si",0,"unselected-after")
    assert si_visual == si_after
    rejected = cold("stale refusal","compose","archive-export-source-data",archive,"--page","paper",
                    "--expected-revision",0,"--project-id",pid,"--out",tmp_path/"stale","--formats","pdf,tiff_300,source_data",success=False)
    assert rejected["reason_code"] == "assembly_archive_source_stale" and not (tmp_path/"stale").exists()
    historical_rows, historical_visual = publish("paper",0,"history",True)
    assert old_visual == historical_visual
    assert [{k:v for k,v in r.items() if k!="pdf_sha256"} for r in old_rows] == [
        {k:v for k,v in r.items() if k!="pdf_sha256"} for r in historical_rows]
    assert page("paper",[{"op":"rebind_figure","id":"panel"+str(i),"expected_plot_revision":1} for i in range(2)],0)["revision"]==1
    rows, visual = publish("paper",1,"current")
    assert old_visual != visual and "Control" in visual[1] and "Air" in visual[1]
    assert len(rows) == len(old_rows) and {r["plot_revision"] for r in rows} == {"1"}
    for n, previous in enumerate(prior[:2]):
        opened = cold(f"reopen{n}","plot","open",archive,"--figure",previous["plot_id"],"--direct")
        assert opened["scientific_hash"]==previous["scientific_hash"] and opened["revision"]==1
        dest = tmp_path/f"figure{n}"
        result = cold(f"publication{n}","plot","export",archive,"--direct","--output-dir",dest,"--plot-id",opened["plot_id"],
              "--project-id",pid,"--revision",1,"--revision-token",wire(f"token{n}",opened["revision_token"]),"--tiff","--source-data")
        items, _, data = _publication(result,opened,dest)
        assert "NOT DISCLOSED" not in data
        observations = [r for r in items if r["record"] in ("replicate","coordinate")]
        reps = 1 if n==0 else 3
        assert len(observations)==size*2*reps
        for row in observations:
            idx = int(row["row_0"])-1
            assert row["source_sha256"]==sha and row["sheet"]==("given_values","mean_sample_sd_n")[n]
            assert row["sample"]==order[idx//(2*reps)] and row["condition"]==("Dry","Wet")[(idx//reps)%2]
            assert int(row["column_0"])==2 and float(row["raw_value"])==1+3*(idx//(2*reps))+13*((idx//reps)%2)+idx%reps
        if n:
            for r in items:
                first=1+3*order.index(r["sample"])+13*("Dry","Wet").index(r["condition"])
                expected={"mean":first+1,"sample_sd":stdev([first,first+1,first+2]),"n":3}
                if r["record"] in expected:
                    assert float(r["statistic_value"])==expected[r["record"]]
    print("R01 individual-process timings (seconds):",json.dumps(times,sort_keys=True))
