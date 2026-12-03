"""A true paper checkpoint: correct old originals, admit new work and rebind explicitly."""
import json

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from test_archive_historical_page_publication import _triplet
from test_frequency_batch import _instrument
from test_workbook_correction_fixture import make_archive
from workbook_correction_fixture import write_workbook


def make_checkpoint_paper(root, samples, capsys):
    archive, original, workbook, ids, cli = make_archive(root, samples, capsys)
    path = root / "request.json"

    def wire(value):
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    raw = root / "strength.csv"
    raw.write_text("Sample,Strength (MPa)\n01,10\n1,20\n01,14\n1,\n1,24\n", encoding="utf-8")
    old_strength = file_sha256(raw)
    catalog = cli("project", "catalog", archive)
    result = cli("task", "start", "--request", wire({
        "version":1,"action":"create","append_to":str(archive),"expected_generation":catalog["generation"],
        "source":str(raw),"missing_values":"exclude","categorical":{"sample_column":0,"condition_column":None,
        "value_columns":[{"column_index":1}],"mode":"mean_sample_sd_n",
        "table_selection":{"sheet":None,"header_rows":[0],"data_start_row":1,"data_end_row":6}}}),
        "--task-dir",root/"strength-task")
    assert result["status"] == "complete", result
    ids["Retest"] = result["result"]["plot_id"]

    frequency = root/"frequency-donor.csv"
    _instrument(frequency, ["E2"])
    catalog = cli("project", "catalog", archive)
    result = cli("task","start","--request",wire({"version":1,"action":"create","append_to":str(archive),
        "expected_generation":catalog["generation"],"sources":[str(frequency)],
        "intent":{"rule_id":"rheology_frequency_sweep","x":{"quantity":"angular_frequency","unit":"rad/s"},
                  "y":{"quantity":"storage_modulus","unit":"Pa"}}}),"--task-dir",root/"frequency-task")
    assert result["status"] == "complete", result
    ids["Donor"] = result["result"]["plot_id"]

    fix = write_workbook(root/"corrected.xlsx",samples,corrected=True)
    retest = root/"strength-retested.csv"
    retest.write_text("Sample,Strength (MPa)\n01,100\n1,20\n01,104\n1,\n1,24\n",encoding="utf-8")
    fresh = root/"next-strength.csv"
    fresh.write_text("Sample,Strength (MPa)\n01,150\n01,154\n1,130\n1,134\n",encoding="utf-8")
    new_frequency = root/"new-frequency.csv"
    _instrument(new_frequency, ["Lot3"], unit="kPa")

    def page(name, keys):
        return cli("compose","archive-apply",archive,"--page",name,"--operations",json.dumps([
                {"op":"create_page","name":name,"rows":2,"columns":3,"width_mm":230,"height_mm":160},
                *[{"op":"add_figure","id":key,"plot_id":ids[key],"row":i//3,"column":i%3}
                  for i,key in enumerate(keys)]]))
    page("main",("RunsB","Repeat","Retest","DMA"))
    page("si",("RunsC","IR"))
    page("control",("Control",))
    old_original = file_sha256(original)
    raw.unlink()
    original.unlink()
    frequency.unlink()
    archive = archive.rename(root/"offline-checkpoint.sciplot")
    return archive, ids, cli, wire, workbook, fix, retest, fresh, new_frequency, old_original, old_strength


@pytest.mark.comprehensive
def test_checkpoint_paper_donor_and_retest_baseline(tmp_path, capsys):
    prepared = make_checkpoint_paper(tmp_path, 2, capsys)
    archive, ids, cli = prepared[:3]
    assert len(ids) == 8
    catalog = cli("project","catalog",archive)
    receipt = cli("compose","archive-export-source-data",archive,"--page","main","--expected-revision",0,
                  "--out",tmp_path/"previous","--project-id",catalog["project_id"],"--formats","pdf,tiff_300,source_data")
    rows, _ = _triplet(receipt)
    assert {(r["panel_id"],r["plot_revision"]) for r in rows} == {(i,"0") for i in ("RunsB","Repeat","Retest","DMA")}
    assert {r["source_sha256"] for r in rows if r["panel_id"]=="Retest" and r["record"]=="replicate"} == {prepared[-1]}


def checkpoint_request(prepared):
    archive, ids, cli, _, workbook, fix, retest, fresh, new_frequency, *_ = prepared
    cat = cli("project","catalog",archive)
    return {"mode":"review","expected_project_id":cat["project_id"],"expected_generation":cat["generation"],
            "idempotency_key":"One experiment checkpoint",
            "operations":[
                {"kind":"workbook_correction","shared_source":workbook,"source":str(fix)},
                {"kind":"scoped_retest","plot_id":ids["Retest"],"base_revision":0,"source":str(retest),
                 "replace_samples":["01"]},
                {"kind":"new_runs","plot_id":ids["Retest"],"base_revision":0,"source":str(fresh),
                 "figure_id":"next-strength"},
                {"kind":"new_runs","plot_id":ids["Donor"],"base_revision":0,"source":str(new_frequency),
                 "figure_id":"next-frequency","mapping":{"layer:response:0":{"sample":"Lot3","result":"FS 180 °C"}}}]}


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples",[2,8])
def test_joined_checkpoint_reissues_only_selected_current_and_historical_paper(tmp_path, samples, capsys, monkeypatch):
    from collections import Counter
    from time import monotonic
    from sciplot_core.project_lifecycle import project_file_checkpoint_inputs
    from sciplot_core.project_lifecycle.project_file import ProjectFileSession

    prepared = make_checkpoint_paper(tmp_path,samples,capsys)
    archive, ids, cli, wire, _, fix, retest, fresh, new_frequency, old_original, old_strength = prepared
    request = checkpoint_request(prepared)
    pid = request["expected_project_id"]

    def publish(page, rev, name, history=False, code=0):
        result = cli("compose","archive-export-source-data",archive,"--page",page,"--expected-revision",rev,
            "--out",tmp_path/name,"--project-id",pid,"--formats","pdf,tiff_300,source_data",
            *(("--source-policy","exact_saved_bindings","--expected-generation",
               cli("project","catalog",archive)["generation"]) if history else ()),code=code)
        if code != 0:
            return result
        assert {p.suffix for p in (tmp_path/name).iterdir()} == {".pdf",".tiff",".csv"}
        return _triplet(result)

    old = {name:publish(name,0,"before-"+name) for name in ("main","si","control")}
    pristine = file_sha256(archive)

    def correct(payload):
        return cli("plot","replace-series-source",archive,"--request",wire(payload),"--direct")

    writes = []
    save_to_archive = ProjectFileSession.save

    def count_save(session, **kwargs):
        writes.append(session.path)
        return save_to_archive(session, **kwargs)

    captures = Counter()
    capture = project_file_checkpoint_inputs._capture_host

    def count_capture(path):
        captures[path] += 1
        return capture(path)

    physical = {p.resolve(): 1 for p in (fix, retest, fresh, new_frequency)}
    monkeypatch.setattr(project_file_checkpoint_inputs, "_capture_host", count_capture)
    monkeypatch.setattr(ProjectFileSession, "save", count_save)
    start = monotonic()
    reviewed = correct(request)
    review_s = monotonic()-start
    assert file_sha256(archive) == pristine and writes == []
    assert captures == physical
    start = monotonic()
    saved = correct(reviewed["apply_request"])
    save_s = monotonic()-start
    assert writes == [archive]
    verified = {p: 2 for p in physical}
    assert captures == verified
    advanced = {"RunsB","RunsC","Repeat","Retest","DMA","IR"}
    assert {item["plot_id"] for item in saved["modified"]} == {ids[k] for k in advanced}
    created = [item["plot_id"] for item in saved["created"]]
    assert len(set(created)) == 2 and not set(created)&set(ids.values())
    assert all(item["revision"] == 1 for item in saved["modified"])
    assert all(item["revision"] == 0 for item in saved["created"])
    fixed_shas = {file_sha256(p) for p in (fix,retest,fresh,new_frequency)}

    for p in (fix,retest,fresh,new_frequency):
        p.unlink()
    archive = archive.rename(tmp_path/"offline-after-save.sciplot")
    committed = file_sha256(archive)
    replay = correct({**reviewed["apply_request"],"mode":"lookup"})
    assert replay["modified"] == saved["modified"] and replay["created"] == saved["created"]
    assert file_sha256(archive) == committed and len(writes) == 1
    assert captures == verified
    def pixel_bytes(folder):
        from PIL import Image
        path, = folder.glob("*.tiff")
        with Image.open(path) as image:
            return image.size, image.mode, image.tobytes()

    def stable(triplet):
        rows, appearance = triplet
        return [{k:v for k,v in row.items() if k!="pdf_sha256"} for row in rows], appearance
    assert stable(publish("control",0,"still-control")) == stable(old["control"])
    assert pixel_bytes(tmp_path/"still-control") == pixel_bytes(tmp_path/"before-control")
    for name in ("main","si"):
        fail = publish(name,0,"stale-"+name,code=1)
        assert fail["reason_code"] == "assembly_archive_source_stale"
        assert stable(publish(name,0,"historic-"+name,history=True)) == stable(old[name])
        assert pixel_bytes(tmp_path/("historic-"+name)) == pixel_bytes(tmp_path/("before-"+name))

    for name, panels, added, col in (
            ("main",["RunsB","Repeat","Retest","DMA"],created[0],1),("si",["RunsC","IR"],created[1],2)):
        assert cli("compose","archive-apply",archive,"--page",name,"--expected-revision",0,"--operations",json.dumps(
            [{"op":"rebind_figure","id":key,"expected_plot_revision":1} for key in panels]+
            [{"op":"add_figure","id":"new","plot_id":added,"row":1,"column":col}]))["revision"]==1
    current_main, new_main = publish("main",1,"current-main")
    current_si, new_si = publish("si",1,"current-si")
    assert new_main != old["main"][1] and new_si != old["si"][1]
    assert {r["panel_id"] for r in current_main} == {"RunsB","Repeat","Retest","DMA","new"}
    assert {r["panel_id"] for r in current_si} == {"RunsC","IR","new"}
    all_current = current_main+current_si
    assert {r["source_sha256"] for r in all_current if r["source_sha256"]} == fixed_shas
    assert all(r["source_sha256"] not in {old_original,old_strength} and r["sheet"]!="Witness" for r in all_current)
    retested = [r for r in current_main if r["panel_id"]=="Retest" and r["sample"]=="01"]
    assert {float(r["raw_value"]) for r in retested if r["record"]=="replicate"} == {100.,104.}
    assert {r["record"]:float(r["statistic_value"]) for r in retested if r["record"] in {"mean","sample_sd","n"}} == pytest.approx(
        {"mean":102.,"sample_sd":8**.5,"n":2.})
    new_values = [float(r["raw_value"]) for r in current_si if r["panel_id"]=="new" and r["quantity"]=="y" and r["raw_value"]]
    assert len(new_values) > 2 and new_values[0] == pytest.approx(.7)
    with capsys.disabled():
        print(f"R03 cohort {samples}: native review {review_s:.3f}s; one save {save_s:.3f}s")
