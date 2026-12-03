from statistics import stdev

import pytest
from openpyxl import load_workbook

from workbook_correction_fixture import write_workbook


@pytest.mark.parametrize("samples", [2, 8])
def test_correction_witnesses_keep_native_physical_rows(tmp_path, samples):
    books = [load_workbook(write_workbook(tmp_path/f"v{i}.xlsx", samples, corrected=i))
             for i in (0, 1)]
    before, after = books
    changes = {(s, c.coordinate) for s in before.sheetnames for row in before[s] for c in row
               if c.value != after[s][c.coordinate].value}
    assert changes == {("Runs","B3"), ("Runs","C3"), ("Repeat","B2"),
                       ("DMA","B4"), ("IR","B5"), ("Witness","B1")}
    values = [after["Repeat"][f"B{i}"].value for i in (2,3,4)]
    assert len(values) == 3 and sum(values)/3 == pytest.approx(46/3)
    assert stdev(values) == pytest.approx((52/3)**0.5)
    assert after["DMA"]["A4"].value - 273.15 == pytest.approx(2)
    assert after["DMA"]["B4"].value / 1000 == pytest.approx(.9)
    if samples == 8:
        assert sum(1 for sheet in ("DMA","IR") for row in after[sheet] for cell in row
                   if isinstance(cell.value, (int, float))) > 4000
    for book in books:
        book.close()


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples", [2, 8])
def test_five_workbook_heads_native_admission(tmp_path, samples, capsys):
    make_archive(tmp_path, samples, capsys)


def make_archive(root, samples, capsys):
    import json
    from contextlib import closing

    from sciplot_core.cli import main
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_lifecycle.project_file import create_project_file
    from sciplot_core.project_lifecycle.project_file_append import project_file_append_xy
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_store.repository import FileProjectStore
    from test_project_file_source_correction import _request, _workbook

    source = write_workbook(root / "study.xlsx", samples)
    sha = file_sha256(source)
    other = root / "other" / source.name
    _workbook(other, modulus=71)
    project = root / "build"
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    ids = {}
    with closing(PlotService()) as service:
        for key, original, y in (("RunsB", source, 1), ("RunsC", source, 2), ("Control", other, 1)):
            folder = root / key
            folder.mkdir()
            request = _request(folder, original, key)
            if y == 2:
                request["data_binding"]["slots"]["modulus"]["y"].update(column="Reference", column_index=2)
                request["template_definition"]["figure_spec"]["views"][0]["layers"][0]["mappings"]["y"] = "column:2"
            result = service.create(request, project=project)
            assert result["ready_to_use"], result
            ids[key] = result["plot_id"]
    archive = root / "Study.sciplot"
    create_project_file(archive, store, expected_generation=store.snapshot()["generation"])

    def cli(*args, code=0):
        status = main([*map(str, args), "--json"])
        output = capsys.readouterr()
        assert status == code, (args, output.out, output.err)
        return json.loads(output.out)

    catalog = cli("project", "sources", archive)
    entry, = [s for s in catalog["sources"] if s["sha256"] == sha]
    selection = {k:entry[k] for k in ("source_id", "sha256")}
    path = root / "repeat.json"
    path.write_text(json.dumps({"version":1,"action":"create","append_to":str(archive),
        "expected_generation":catalog["generation"],"source":str(source),"categorical":{
        "sample_column":0,"condition_column":None,"value_columns":[{"column_index":1}],
        "mode":"mean_sample_sd_n","table_selection":{"sheet":"Repeat","header_rows":[0],
                                                   "data_start_row":1,"data_end_row":1+3*samples}}}))
    result = cli("task","start","--request",path,"--task-dir",root/"task")
    assert result["status"] == "complete", result
    ids["Repeat"] = result["result"]["plot_id"]
    for key, rule, axes in (("DMA","dma_temperature_sweep",({"quantity":"temperature","unit":"°C"},
                              {"quantity":"storage_modulus","unit":"MPa"})),
                             ("IR","ftir_spectrum",({"quantity":"wavenumber","direction":"descending"},
                              {"quantity":"transmittance"}))):
        catalog = cli("project", "sources", archive)
        path.write_text(json.dumps({**selection,"sheet":key,**({"rule_id":rule} if key=="DMA" else {})}))
        blocks = cli("project","sources",archive,"--query",path)["blocks"]
        assert len(blocks) == (samples if key=="DMA" else 2), blocks
        selected = [{ "block_id":b["block_id"], "table_id":b["candidate_id"]} |
                    {"x_column_index":2*i,"y_column_index":2*i+1} for i,b in enumerate(blocks)]
        options = {"expected_generation":catalog["generation"],"capabilities":COMPATIBILITY_CAPABILITIES}
        plan = project_file_append_xy(archive, {"mode":"plan","expected_project_id":catalog["project_id"],
            "idempotency_key":key,"rule_id":rule,"archived_source":selection,"blocks":selected,
            "x":axes[0],"y":axes[1],**({"curve_display":"stacked_offset"} if key=="IR" else {})}, **options)
        assert plan["status"] == "needs_review", plan
        appended = project_file_append_xy(archive, plan["apply_request"], **options)
        ids[key] = appended["plot_id"]
    return archive, source, selection, ids, cli


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples", [2, 8])
def test_atomic_corrected_workbook_selected_publication(tmp_path, samples, capsys):
    import json
    from time import monotonic
    from sciplot_core.foundation.file_hashing import file_sha256
    from test_archive_historical_page_publication import _triplet

    started = monotonic()
    archive, original, selection, ids, cli = make_archive(tmp_path, samples, capsys)
    fixed = write_workbook(tmp_path / "corrected.xlsx", samples, corrected=True)
    old_sha, new_sha = file_sha256(original), file_sha256(fixed)

    def page(name, *keys):
        return cli("compose","archive-apply",archive,"--page",name,"--operations",json.dumps([
            {"op":"create_page","name":name,"rows":1,"columns":len(keys),"width_mm":110*len(keys),"height_mm":95},
            *[{"op":"add_figure","id":key,"plot_id":ids[key],"row":0,"column":i} for i,key in enumerate(keys)]]))
    page("main","RunsB","Repeat","DMA","IR")
    page("si","RunsC")
    page("control","Control")
    catalog = cli("project","sources",archive)
    pid = catalog["project_id"]

    def publish(name, rev, dest, *, historic=False, code=0):
        result = cli("compose","archive-export-source-data",archive,"--page",name,"--expected-revision",rev,
            "--out",tmp_path/dest,"--project-id",pid,"--formats","pdf,tiff_300,source_data",
            *(( "--source-policy","exact_saved_bindings","--expected-generation",
                cli("project","catalog",archive)["generation"]) if historic else ()),code=code)
        return _triplet(result) if code==0 else result

    old_rows, old_draw = publish("main",0,"before")
    old_si, old_si_draw = publish("si",0,"before-si")
    assert old_sha in json.dumps(old_rows)
    ctrl_rows, ctrl_draw = publish("control",0,"before-control")
    original.unlink()
    archive = archive.rename(tmp_path / "Offline.sciplot")
    pristine = file_sha256(archive)
    request = tmp_path/"correction.json"

    def correct(payload):
        request.write_text(json.dumps(payload))
        return cli("plot","replace-series-source",archive,"--request",request,"--direct")

    review_request = {"mode":"review","shared_source":selection,"source":str(fixed),
        "expected_project_id":pid,"expected_generation":catalog["generation"],"idempotency_key":"Workbook cohort"}
    review_started = monotonic()
    review = correct(review_request)
    review_seconds = monotonic() - review_started
    assert review["unplotted_changed_cells"] == 1
    assert {u["plot_id"] for u in review["uses"]} == {value for key,value in ids.items() if key!="Control"}
    assert file_sha256(archive) == pristine
    approve_started = monotonic()
    approved = correct(review["apply_request"])
    approval_seconds = monotonic() - approve_started
    assert {t["plot_id"] for t in approved["modified"]} == {value for key,value in ids.items() if key!="Control"}
    fixed.unlink()
    updated = file_sha256(archive)
    assert updated != pristine
    assert correct({**review["apply_request"],"mode":"lookup"})["status"] in {"saved","already_saved"}
    assert file_sha256(archive) == updated
    assert publish("main",0,"stale",code=1)["reason_code"] == "assembly_archive_source_stale"
    history, old_again = publish("main",0,"historic",historic=True)
    assert old_again == old_draw
    def stable(rows):
        return [{k:v for k,v in r.items() if k!="pdf_sha256"} for r in rows]
    assert stable(history) == stable(old_rows)
    si_history, si_history_draw = publish("si",0,"historic-si",historic=True)
    assert stable(si_history) == stable(old_si) and si_history_draw == old_si_draw
    ctl, current_ctrl = publish("control",0,"after-control")
    assert current_ctrl == ctrl_draw and stable(ctl) == stable(ctrl_rows)
    cli("compose","archive-apply",archive,"--page","main","--expected-revision",0,"--operations",json.dumps(
       [{"op":"rebind_figure","id":key,"expected_plot_revision":1} for key in ("RunsB","Repeat","DMA","IR")]))
    current_started = monotonic()
    current, new_draw = publish("main",1,"updated")
    current_seconds = monotonic() - current_started
    assert old_sha not in json.dumps(current) and new_sha in json.dumps(current)
    for rows, corrected in ((history, False), (current, True)):
        runs = [r for r in rows if r["panel_id"] == "RunsB" and r["quantity"] == "y"]
        assert [
            float(r["raw_value"]) if r["raw_value"] else None for r in runs
        ] == [23 if corrected else 11, 5, None, 15]
        measured = [r for r in rows if r["panel_id"] == "Repeat" and r["sample"] == "E00"]
        values = [20 if corrected else 10, 12, 14]
        assert [float(r["raw_value"]) for r in measured if r["record"] == "replicate"] == values
        statistics = {r["record"]:float(r["statistic_value"]) for r in measured if r["record"] in {"mean","sample_sd","n"}}
        assert statistics == pytest.approx({"mean":sum(values)/3,"sample_sd":stdev(values),"n":3})
        coordinates = [r for r in rows if r["panel_id"] == "DMA" and r["quantity"] == "y"
                       and r["column_0"] == "1"]
        assert float(next(r["mapped_value"] for r in coordinates if r["row_0"] == "3")) == pytest.approx(.9 if corrected else 1/6)
        spectra = [r for r in rows if r["panel_id"] == "IR" and r["quantity"] == "y"
                   and r["column_0"] == "1"]
        point = next(r for r in spectra if r["row_0"] == "4")
        assert float(point["raw_value"]) == pytest.approx(78.5 if corrected else 80.05)
        assert float(point["mapped_value"]) == pytest.approx(float(point["raw_value"]))
        assert point["display_policy"] == "spectral_stack_v1"
    assert new_draw != old_draw
    assert {row["plot_revision"] for row in current} == {"1"}
    assert cli("compose","archive-inspect",archive,"--page","si")["revision"] == 0
    print(f"R02 cohort {samples}: review {review_seconds:.3f}s; approval {approval_seconds:.3f}s; "
          f"current publication {current_seconds:.3f}s; total {monotonic()-started:.3f}s")
