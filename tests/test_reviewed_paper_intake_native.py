"""Public heterogeneous paper intake from measured originals, no seeded members."""

import csv
import json
from pathlib import Path
from time import perf_counter
from zipfile import ZipFile

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from test_dma_archive_review import _source as _dma_source
from test_ftir_stack_archive_review import _source as _ftir_source
from test_task_ordinary_categorical_native import _cli


def strength_legend(samples):
    """The eight-sample paper uses a shared condition key at its fixed size."""
    if samples != 8:
        return {}
    return {"series_styles": [{"label": "Dry", "color": "#94B6EF"},
                              {"label": "Wet", "color": "#4472C4"}]}


def measured_fixture(root, samples):
    from openpyxl import Workbook
    root = root.resolve()
    points = 19 if samples == 2 else 281
    xy = root / "Time balance.csv"
    with xy.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerows(
            [("Time", "Mass", "Mass"), ("s", "%", "%"), ("Pressure step", "Pressure step", "Pressure step")]
            + [(i if i != 9 else 8, None if i == 6 else 55-i*.125, 4901+i) for i in range(points)]
        )
    dsc = root / "Cooling instrument.tsv"
    with dsc.open("w", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t")
        writer.writerows([("Temperature", "Heat Flow"), ("C", "W/g"), ("Cooling", "Cooling")]
                         + [(40-i*.25, None if i == 7 else -3+0.125*i) for i in range(points)])
    spectrum = _ftir_source(root / "Infrared scans.csv", samples+1, points, mode="Absorbance")
    dma = _dma_source(root / "Dynamic mechanical.csv", samples, points)
    workbook = root / "Original strength and scalar grid.xlsx"
    book = Workbook()
    bars = book.active
    bars.title = "Strength observations"
    bars.append(("Sample", "Condition", "Strength (MPa)", "Restricted memo"))
    n = 4 if samples == 2 else 260
    for i in range(samples):
        for j, condition in enumerate(("Dry", "Wet")):
            for k in range(n):
                bars.append((f"{i+1:02}", condition, None if k == 2 else i+j+k*.5-2, "OMIT-MEMO-263813"))
    grid = book.create_sheet("Selected field ")
    grid.append(("X position", "Unselected notes", "Y height", "Z response"))
    grid.append(("mm", "", "mm", "Pa"))
    w, h = ((4, 3) if samples == 2 else (41, 31))
    field = []
    for y in reversed(range(h)):
        for x in reversed(range(w)):
            if (x, y) != (w-1, h-1):
                value = None if (x,y) == (1,1) else (y*w+x)*.0625
                grid.append((x, "OMIT-MEMO-263813", y, value))
                field.append((x,y,value))
    secret = book.create_sheet("Not part of paper")
    secret.append(("OMIT-WORKSHEET-41953", 7818269))
    secret.sheet_state = "hidden"
    book.save(workbook)
    book.close()
    categorical = {**strength_legend(samples), "source_sha256":file_sha256(workbook),"mode":"mean_sample_sd_n",
        "sample_column":0,"condition_column":1,"value_columns":[{"column_index":2}],
        "category_order":[f"{i+1:02}" for i in range(samples)],"condition_order":["Dry","Wet"],
        "table_selection":{"sheet":bars.title,"header_rows":[0],"data_start_row":1,
                           "data_end_row":1+samples*2*n}}
    heatmap = {"table_selection":{"sheet":grid.title,"header_rows":[0],"unit_row":1,
                 "data_start_row":2,"data_end_row":2+len(field)},
               "column_indices":{"x":0,"y":2,"z":3},
               "grid":{"x_values":list(range(w)),"y_values":list(range(h))}}
    return {"root":root,"samples":samples,"points":points,"n":n,"field":field,
            "originals":(xy,dsc,spectrum,dma,workbook),"categorical":categorical,"heatmap":heatmap}


def guide_items(f, destination):
    xy,dsc,ftir,dma,workbook = f["originals"]
    def intent(x,y,rule=None,**x_options):
        return {"x":{"quantity":x,**x_options},"y":{"quantity":y},
                **({"rule_id":rule} if rule else {})}
    def item(key,label,source,**spec):
        return {"id":key,"label":label,
                "request":{"version":1,"action":"create",**({"source":str(source)} if {"categorical","heatmap"} & spec.keys() else {"sources":[str(source)]}),
                           **destination,**spec}}
    return [
        item("balance","Mass during pressure step",xy,intent=intent("time","mass")),
        item("cooling","Cooling calorimetry",dsc,intent=intent("temperature","heat_flow","dsc_curve")),
        item("spectrum","Selected infrared spectra",ftir,choose_columns=True,curve_display="stacked_offset",
             intent=intent("wavenumber","absorbance","ftir_spectrum",direction="descending")),
        item("modulus","Calibrated DMA",dma,intent=intent("temperature","storage_modulus","dma_temperature_sweep",unit="°C")),
        item("strength","Measured replicate strength",workbook,missing_values="exclude",categorical=f["categorical"]),
        item("field","Regular measured map",workbook,heatmap=f["heatmap"]),
    ]


def intake_request(f, target, previous=None):
    target = str(target)
    fence = {} if previous is None else {"expected_project_id":previous["project_id"],
                                        "expected_generation":previous["generation"]}
    def page(id_, name, arrangement, width, height):
        return {"id":id_,"name":name,"width_mm":width,"height_mm":height,"rows":1,"columns":3,
                "panels":[{"item_id":key,"row":0,"column":column} for column,key in enumerate(arrangement)]}
    si = page("si","SI",("spectrum","strength","field"),250,110)
    if f["samples"]==8:
        # Eight end labels need their real, wider native frame. Leave no
        # fallback to overlay, hidden labels or silently dropped spectra.
        si.update(rows=2,height_mm=220,panels=[
            {"item_id":"spectrum","row":0,"column":0,"column_span":3},
            {"item_id":"strength","row":1,"column":0,"column_span":2},
            {"item_id":"field","row":1,"column":2}])
    return {"version":1,"title":"Independent measured instruments",
            "archive_review":{"project_file":target,**fence,"pages":[
                page("main","Main",("balance","cooling","modulus"),245,106),
                si]},
            "items":guide_items(f,{})}


def wire(root,name,request):
    path = root / (name+".json")
    path.write_text(json.dumps(request,ensure_ascii=False),encoding="utf-8")
    return path


def custody(root,target,originals,approved):
    assert len(approved["figures"]) == 6 and len(approved["pages"]) == 2
    # Scientific ownership is two selected logical tables, but byte custody is
    # one original shared workbook, not two rewritten tables or external links.
    with ZipFile(target) as archive:
        for original in originals:
            raw = original.read_bytes()
            stored = [member for member in archive.infolist() if member.file_size == len(raw)
                      and archive.read(member) == raw]
            assert len(stored) >= 1, original
    assert target.is_file()
    assert not [path for path in root.glob("*.sciplot") if path != target]


def preview_integrity(preview,samples=2):
    import pymupdf
    records = preview["previews"]
    assert sorted(record["kind"] for record in records) == ["figure"]*6+["page"]*2
    page_geometry = {}
    for record in records:
        path = Path(record["path"])
        assert file_sha256(path) == record["sha256"], record
        with pymupdf.open(path) as doc:
            assert doc.page_count == 1
            page = doc[0]
            assert page.get_drawings() or page.get_image_info()
            if record["kind"] == "page":
                page_geometry[record["label"]] = (page.rect.width,page.rect.height)
    expected = sorted((width*72/25.4,height*72/25.4) for width,height in ((245,106),(250,220 if samples==8 else 110)))
    for actual, requested in zip(sorted(page_geometry.values()),expected,strict=True):
        assert actual == pytest.approx(requested,abs=.02)


def _responses(f, pending):
    questions = {item["id"]:item["task"]["question"] for item in pending["items"]
                 if item.get("task",{}).get("question")}
    responses = pending["next_step"]["responses_template"]
    assert {item["item_id"] for item in responses} >= {"balance","spectrum"}, pending
    for item in responses:
        key, answer = item["item_id"],item["response"]
        question = questions[key]
        assert answer["expected_question_id"] == question["question_id"]
        observed = question["plan"]
        expected_source = {"balance":f["originals"][0],"spectrum":f["originals"][2],
                           "modulus":f["originals"][3]}[key]
        assert [source["sha256"] for source in observed["sources"]] == [file_sha256(expected_source)]
        decisions = {field["field"]:field for field in observed["decisions"]}
        if key == "spectrum":
            assert len(decisions["blocks"]["options"]) == f["samples"]+1
            answer["choices"] = {"blocks":decisions["blocks"]["options"][:f["samples"]]}
        elif key == "balance":
            for key_, decision in decisions.items():
                options = decision["options"]
                assert len(options)>=2
                answer.setdefault("choices",{})[key_] = options[0]
        else:
            assert answer["confirm_plan"] is True
    return responses


def _select_record(records, label, suffix):
    return next(path for path in records if path.suffix == suffix and label.replace(" ","_") in path.stem)


def _public_issue(f, target, receipt, current, older):
    import pymupdf
    from PIL import Image
    from test_project_history_recovery_native import _figure_item, _page_item, _issue
    from test_project_transfer_reconcile_native import _physical_csv

    def pin(record):
        return record["page_token"]
    root = f["root"]
    pages = list(receipt["pages"])
    main = next(page for page in pages if page.get("name",page.get("label")) == "Main")
    si = next(page for page in pages if page.get("name",page.get("label")) == "SI")
    # Later edit made Main's current graph out of sync with intended page. Its
    # reviewed r0 composition is selected accurately, never silently rebuilt.
    packet = _issue({"root":root,"rid":receipt["project_id"],"cli":_cli,
                     "wire":lambda request:wire(root,"release",request)},
                    target,"First issued assembled paper",
                    [_page_item(pin(main),"Main_original",policy="exact"),
                     _page_item(_cli("compose","archive-inspect",target,"--page",si["page_id"])["page_token"],"Supporting_layouts"),
                     _figure_item(current,"Current_independent_exhibit"),
                     _figure_item(older,"Original_independent_exhibit",policy="exact")])
    paths = list(packet["folder"].rglob("*.*"))
    def artifact(label, suffix):
        return _select_record(paths,label,suffix)
    by_archive = {"Main_original":(245,106),"Supporting_layouts":(250,220 if f["samples"]==8 else 110)}
    for label,(width,height) in by_archive.items():
        with pymupdf.open(artifact(label,".pdf")) as doc:
            page = doc[0]
            assert page.get_drawings() and page.rect.width == pytest.approx(width*72/25.4,abs=2)
            assert page.rect.height == pytest.approx(height*72/25.4,abs=2)
        with Image.open(artifact(label,".tiff")) as image:
            assert image.mode == "RGB" and image.info["dpi"] == (300,300)
            assert image.width == pytest.approx(width*300/25.4,abs=8)
            assert image.height == pytest.approx(height*300/25.4,abs=8)
        csv_text = artifact(label,".csv").read_text(encoding="utf-8")
        assert "OMIT-" not in csv_text
    def scientific_rows(label):
        return [{k:v for k,v in r.items() if k!="presentation_hash"}
                for r in _physical_csv(artifact(label,".csv"))]
    assert scientific_rows("Current_independent_exhibit") == scientific_rows("Original_independent_exhibit")
    with pymupdf.open(artifact("Current_independent_exhibit",".pdf")) as current_pdf, \
         pymupdf.open(artifact("Original_independent_exhibit",".pdf")) as historic_pdf:
        assert "Elapsed processing time" in current_pdf[0].get_text()
        assert "Elapsed processing time" not in historic_pdf[0].get_text()
    assert len(paths)==12
    with artifact("Main_original",".csv").open(newline="",encoding="utf-8") as stream:
        raw_main = list(csv.DictReader(stream))
    with artifact("Supporting_layouts",".csv").open(newline="",encoding="utf-8") as stream:
        raw_si = list(csv.DictReader(stream))
    xy,dsc,ftir,dma,workbook = f["original_hashes"]
    assert {r["source_sha256"] for r in raw_main if r["source_sha256"]} == {xy,dsc,dma}
    assert {r["source_sha256"] for r in raw_si if r["source_sha256"]} == {ftir,workbook}
    mass = {int(r["column_0"]) for r in raw_main if r["source_sha256"]==xy and r["column_0"]}
    assert mass == {0,1}
    assert not [row for row in raw_main if row["source_sha256"]==xy and row["raw_value"] and
                float(row["raw_value"]) >=4901]
    assert any(r["source_sha256"]==dsc and r["raw_value"] and float(r["raw_value"])==-3 for r in raw_main)
    assert any(r["source_sha256"]==dma and r["raw_unit"]=="K" and r["mapped_unit"]=="°C" for r in raw_main)
    spectral_columns = {int(r["column_0"]) for r in raw_si if r["source_sha256"]==ftir and r["column_0"]}
    assert spectral_columns == set(range(f["samples"]*2))
    assert {r["sheet"] for r in raw_si if r["source_sha256"]==workbook and r["sheet"]} == {
        "Strength observations","Selected field "}
    from statistics import mean, stdev
    strength = [r for r in raw_si if r["sheet"]=="Strength observations"]
    assert {int(r["row_0"]) for r in strength if r["column_0"]=="2"} == set(range(1,1+f["samples"]*2*f["n"]))
    for i in range(f["samples"]):
        for j,condition in enumerate(("Dry","Wet")):
            physical = [r for r in strength if r["condition"]==condition and r["sample"]==f"{i+1:02}"]
            selected = [i+j+k*.5-2 for k in range(f["n"]) if k!=2]
            assert [float(r["raw_value"]) for r in physical if r["record"]=="replicate"]==selected
            assert [r["row_0"] for r in physical if r["record"]=="excluded"]==[str(3+(i*2+j)*f["n"])]
            assert {r["record"]:float(r["statistic_value"]) for r in physical
                    if r["record"] in {"mean","sample_sd","n"}} == pytest.approx(
                        {"mean":mean(selected),"sample_sd":stdev(selected),"n":len(selected)})
    field_rows = {int(r["row_0"]) for r in raw_si if r["sheet"]=="Selected field " and r["column_0"]=="3"}
    assert field_rows == set(range(2,2+len(f["field"])))
    z = {int(r["row_0"]):None if r["raw_value"]=="" else float(r["raw_value"]) for r in raw_si
         if r["sheet"]=="Selected field " and r["column_0"]=="3"}
    assert z=={index:value for index,(_,_,value) in enumerate(f["field"],start=2)}


def staged_review(f, operation, state):
    root = f["root"]
    started_at = perf_counter()
    pending = _cli("task","group","start","--group-dir",state,
                   "--request",wire(root,"intake-request",operation))
    question_duration = perf_counter()-started_at
    answers = _responses(f,pending)
    stale = [{**answers[0],"response":{**answers[0]["response"],"expected_question_id":"1"*64}},*answers[1:]]
    refusal = _cli("task","group","resume",state,"--responses",wire(root,"stale-answers",stale),success=False)
    assert refusal["reason_code"] == "stale_group_response", refusal
    started_at = perf_counter()
    preview = _cli("task","group","resume",state,"--responses",wire(root,"exact-data-answers",answers))
    preview_duration = perf_counter()-started_at
    assert preview["status"] == "needs_review", preview
    preview_integrity(preview,f["samples"])
    return preview,question_duration,preview_duration


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples",[2,8])
def test_native_six_instrument_group_from_raw_to_offline_issued_paper(tmp_path,samples):
    from test_project_transfer_reconcile_native import _apply_intent

    f = measured_fixture(tmp_path,samples)
    root = f["root"]
    target,state = root/"Unopened measured paper.sciplot",root/"Review exact native paper"
    previous,control,initial = None,None,None
    if samples==8:
        from test_project_transfer_native_portfolio import _line_source
        baseline = root/"Existing unrelated calibration.csv"
        _line_source(baseline,2,123.)
        previous = _cli("task","create",baseline,"--rule","ordinary_xy","--x","time","--y","force",
                        "--project-file",target,"--task-dir",root/"Unrelated existing plot")
        if previous["status"] == "needs_input":
            q = previous["question"]["question_id"]
            previous = _cli("task","resume",root/"Unrelated existing plot","--response",
                            wire(root,"control-confirm",{"expected_question_id":q,"confirm_plan":True}))
        control = previous["result"]["revision_token"]
        previous = previous["result"]
        _cli("compose","archive-apply",target,"--page","control-untouched","--operations",
             json.dumps([{"op":"create_page","name":"Unrelated existing page","rows":1,"columns":1,
                          "width_mm":160,"height_mm":97},
                         {"op":"add_figure","id":"calibration","plot_id":control["plot_id"],"row":0,"column":0}]))
        control_page = _cli("compose","archive-inspect",target,"--page","control-untouched")["page_token"]
        previous = _cli("project","catalog",target)
        initial = (file_sha256(target),target.stat().st_ino)

    preview,question_s,review_s = staged_review(f,intake_request(f,target,previous),state)
    assert ((file_sha256(target),target.stat().st_ino) if initial else None)==initial
    assert target.exists() is bool(initial)
    started_at = perf_counter()
    approved = _cli("task","group","resume",state,"--review",
                    wire(root,"approve-native",{"review_id":preview["review_id"],"action":"approve"}))
    approve_s = perf_counter()-started_at
    assert approved["status"] == "complete", approved
    receipt = approved["result"]
    custody(root,target,f["originals"],receipt)

    if previous:
        current_control_page = _cli("compose","archive-inspect",target,"--page","control-untouched")["page_token"]
        assert {k:v for k,v in current_control_page.items() if k!="generation"} == {k:v for k,v in control_page.items() if k!="generation"}
        assert receipt["project_id"]==previous["project_id"]
        assert receipt["generation"]!=previous["generation"]
        assert _cli("plot","open",target,"--figure",control["plot_id"],"--direct")["revision_token"]==control
    past = next(figure["revision_token"] for figure in receipt["figures"] if figure["figure_id"]=="balance")

    f["original_hashes"] = [file_sha256(original) for original in f["originals"]]
    for original in f["originals"]:
        original.rename(root/("offline "+original.name))
    moved = target.rename(root/"Offline renamed paper.sciplot")
    acquired_at = perf_counter()
    relocated = _cli("task","group","inspect",state,"--recipient",moved)
    receipt_s = perf_counter()-acquired_at
    assert relocated["status"] == "complete"
    assert relocated["result"]["project_file"] == str(moved)
    assert relocated["result"]["project_id"] == receipt["project_id"]
    assert relocated["result"]["pages"] == receipt["pages"]
    assert [r["revision_token"] for r in relocated["result"]["figures"]] == [r["revision_token"] for r in receipt["figures"]]
    current = _apply_intent({"cli":_cli,"catalog":lambda path:_cli("project","catalog",path),
                             "wire":lambda request:wire(root,"later-edit",request)},
                            moved,past,"elaborate-time-title","axis.label","Elapsed processing time")
    assert current["plot_id"]==past["plot_id"] and current["revision"]==past["revision"]+1
    assert current["scientific_hash"]==past["scientific_hash"]
    started_at = perf_counter()
    _public_issue(f,moved,receipt,current,past)
    release_s = perf_counter()-started_at
    print(f"R08 native {samples}: plan={question_s:.3f}s review={review_s:.3f}s "
          f"save={approve_s:.3f}s moved-receipt={receipt_s:.3f}s separate-paper={release_s:.3f}s",flush=True)
