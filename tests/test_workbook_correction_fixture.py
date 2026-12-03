from collections import defaultdict
from io import BytesIO
from statistics import mean, stdev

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
    physical_workbooks = original.read_bytes(), fixed.read_bytes()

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
    histories = [_check_exact_published_cells(rows, workbook, samples)
                 for rows, workbook in zip((history, current), physical_workbooks, strict=True)]
    assert all(offsets["E00"] != offsets["E01"] for offsets in histories)
    assert histories[0] != histories[1]
    assert new_draw != old_draw
    assert {row["plot_revision"] for row in current} == {"1"}
    assert cli("compose","archive-inspect",archive,"--page","si")["revision"] == 0
    print(f"R02 cohort {samples}: review {review_seconds:.3f}s; approval {approval_seconds:.3f}s; "
          f"current publication {current_seconds:.3f}s; total {monotonic()-started:.3f}s")



def _check_exact_published_cells(rows, workbook, samples):
    original = load_workbook(BytesIO(workbook))
    try:
        actual_rows = defaultdict(set)
        offsets = defaultdict(list)
        summaries = defaultdict(dict)
        plotted_summaries = defaultdict(dict)
        for item in rows:
            panel, family, record, sample = (item[k] for k in ("panel_id", "sheet", "record", "sample"))
            if record == "plotted_summary":
                assert panel == "Repeat" and not family
                plotted_summaries[sample][item["quantity"]] = float(item["plotted_value"])
                continue
            assert (panel, family) in {("RunsB", "Runs"), ("Repeat", "Repeat"), ("DMA", "DMA"), ("IR", "IR")}
            if not item["row_0"]:
                if record in {"mean", "sample_sd", "n"}:
                    summaries[sample][record] = float(item["statistic_value"])
                continue
            row, col = (int(item[k]) + 1 for k in ("row_0", "column_0"))
            assert (row, col) not in actual_rows[family]
            actual_rows[family].add((row, col))
            value = original[family].cell(row, col).value
            raw, mapped, plotted = (item[k] for k in ("raw_value", "mapped_value", "plotted_value"))
            if value is None:
                assert raw == mapped == plotted == ""
                continue
            assert float(raw) == pytest.approx(value)
            if family == "Repeat":
                assert sample == original[family].cell(row, 1).value and col == 2
                continue
            expected = value
            if family == "DMA":
                if col % 2:
                    assert (item["raw_unit"], item["mapped_unit"]) == ("K", "°C")
                    expected -= 273.15
                else:
                    assert (item["raw_unit"], item["mapped_unit"]) == ("kPa", "MPa")
                    expected /= 1000
            assert float(mapped) == pytest.approx(expected)
            if family == "IR" and col % 2 == 0:
                assert item["display_policy"] == "spectral_stack_v1" and sample == original[family].cell(3, col).value
                offsets[sample].append(float(plotted) - value)
            else:
                assert float(plotted) == pytest.approx(expected)
        assert actual_rows == {
            family: {(row, col) for row in range(first, original[family].max_row + 1) for col in columns}
            for family, first, columns in (("Runs", 3, range(1, 3)), ("Repeat", 2, [2]),
                ("DMA", 2, range(1, samples * 2 + 1)), ("IR", 4, range(1, 5)))
        }
        for i in range(samples):
            values = [original["Repeat"].cell(2+i*3+j, 2).value for j in range(3)]
            average, spread = mean(values), stdev(values)
            assert summaries[f"E{i:02}"] == pytest.approx({"mean": average, "sample_sd": spread, "n": 3})
            assert plotted_summaries[f"E{i:02}"] == pytest.approx({"y": average, "y_low": average-spread, "y_high": average+spread})
        for differences in offsets.values():
            assert differences == pytest.approx([mean(differences)] * len(differences))
        return {sample: mean(differences) for sample, differences in offsets.items()}
    finally:
        original.close()
