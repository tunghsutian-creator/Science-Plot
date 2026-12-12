"""Independent synthetic repeat cohorts, exact cells and portable publication custody."""

import csv
import json
from pathlib import Path
from statistics import mean, stdev

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from test_reviewed_paper_intake_native import guide_items, measured_fixture, strength_legend, wire
from test_task_ordinary_categorical_native import _cli


def independent_cohort(root, samples, *, visit):
    """Independent *measured* exports, including intentionally incompatible C."""
    from openpyxl import Workbook
    assert visit in ("B", "C")
    base = root / f"Run {visit} independent originals"
    base.mkdir(parents=True)
    points = 19 if samples == 2 else 281
    proposed = {"root":base,"samples":samples,"points":points,"cohort":visit}
    compatible_b = visit == "B"
    delta = 3 if compatible_b else -5
    xy = base / "Pressure balance after maintenance.csv"
    with xy.open("w",newline="") as stream:
        writer = csv.writer(stream)
        writer.writerows([("Time","Mass"),("s","%"),("Pressure step","Pressure step")]
                         + [(i, None if i==6 else 54-i*.128+delta) for i in range(points)])
    dsc = base / "Independent cooling block.tsv"
    with dsc.open("w",newline="") as stream:
        writer = csv.writer(stream,delimiter="\t")
        writer.writerows([("Temperature","Heat Flow"),("C","W/g"),("Cooling","Cooling")]
                         + [(39-i*.25, None if i==10 else -3.25+i*.11+delta*.02) for i in range(points)])
    ftir = base / "Replacement infrared instrument run.csv"
    with ftir.open("w",newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([value for i in reversed(range(samples+1)) for value in ("Wavenumber","Absorbance")])
        writer.writerow([value for i in reversed(range(samples+1)) for value in ("cm^-1","a.u.")])
        writer.writerow([f"E{i:02}" for i in reversed(range(samples+1)) for _ in range(2)])
        for j in range(points):
            row = []
            for i in reversed(range(samples+1)):
                w = 400+j*3000/(points-1)+i*.25
                y = 63+2*i+14*abs((j/points-.47)*2)-5*(j%(7+i))/(7+i)+delta*.045
                row += [None,None] if i==0 and j==points//2 + 1 else [w,y]
            writer.writerow(row)
    dma = base / ("Calibrated DMA stock B.csv" if compatible_b else "Re-mounted DMA stock C.csv")
    expected_dma = {}
    with dma.open("w",newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([name for i in reversed(range(samples)) for name in (
            "Temperature (°C)" if i%2==0 else "Temperature (K)",
            f"DMA {i:02} Storage Modulus ({'GPa' if i%2==0 else 'kPa'})")])
        # Ref has repeated 4 and final size-4 keys. B doesn't measure those
        # two temperatures, so repeated originals must remain *unmatched*;
        # C retains naturally overlapping repeated keys but its changed gauge
        # must pre-empt numerical pairing entirely.
        coordinates = [n for n in range(1,points+3) if n not in {4,points-4}] if compatible_b else range(2,points+2)
        for j, kelvin_offset in enumerate(coordinates):
            t = float(kelvin_offset)
            values = []
            for i in reversed(range(samples)):
                y_mpa = (delta/100 if j==0 else .43/(j+1)+i/100)
                value = None if i==0 and j==5 else y_mpa
                values += [t if i%2==0 else t+273.15,
                           None if value is None else value*(.001 if i%2==0 else 1000)]
                expected_dma[i,t] = (j+1,value,2*(samples-1-i))
            writer.writerow(values)
    workbook = base / "Independent local workbook.xlsx"
    book = Workbook()
    secret = book.active
    secret.title = "Private first worksheet"
    secret.append(("OMIT-LATER-PRIVATE-WORKSHEET-86181","=1+1",821981))
    grid = book.create_sheet(f"Map {visit} ")
    grid.append(("Z response","Y height","UNSELECTED INTERNAL","X position"))
    grid.append(("Pa","mm","","mm"))
    w,h=((4,3) if samples==2 else (41,31))
    field = {}
    for y in range(h):
        for x in range(w):
            if (x,y)==((0,h-1) if compatible_b else (w-1,0)):
                continue
            z = (None if (x,y)==((2,1) if compatible_b else (1,2)) else
                 0.0 if (x,y)==(0,0) else (y*w+x)*.0625+delta)
            grid.append((z,y,"OMIT-LATER-COLUMN-96181",x))
            field[x,y] = (grid.max_row-1,z)
    bars = book.create_sheet(f"Observed {visit} replicates")
    bars.append(("Condition","Unused record","Strength (MPa)","Sample"))
    n=5 if samples==2 else 261
    expected_group={}
    for i in reversed(range(samples)):
        for j,condition in reversed(list(enumerate(("Dry","Wet")))):
            raw = []
            for k in range(n):
                value=None if k==1 else i+j+k*.475-2+delta
                bars.append((condition,"OMIT-LATER-COLUMN-96181",value,f"{i+1:02}"))
                raw.append((bars.max_row-1,value))
            values=[v for _,v in raw if v is not None]
            expected_group[(f"{i+1:02}",condition)]={"raw":raw,"mean":mean(values),
                "sd":stdev(values),"n":len(values)}
    book.active=1
    secret.sheet_state="veryHidden"
    book.save(workbook)
    book.close()
    categorical={**strength_legend(samples),"source_sha256":file_sha256(workbook),"mode":"mean_sample_sd_n","sample_column":3,
        "condition_column":0,"value_columns":[{"column_index":2}],
        "category_order":[f"{i+1:02}" for i in range(samples)],"condition_order":["Dry","Wet"],
        "table_selection":{"sheet":bars.title,"header_rows":[0],"data_start_row":1,"data_end_row":1+samples*2*n}}
    heatmap={"table_selection":{"sheet":grid.title,"header_rows":[0],"unit_row":1,
        "data_start_row":2,"data_end_row":2+len(field)},"column_indices":{"x":3,"y":1,"z":0},
        "grid":{"x_values":list(range(w)),"y_values":list(range(h))}}
    originals=(xy,dsc,ftir,dma,workbook)
    return proposed | {"categorical":categorical,"heatmap":heatmap,"originals":originals,
        "hashes":{str(p):file_sha256(p) for p in originals},"expected_group":expected_group,
        "expected_dma":expected_dma,"expected_field":field}


def measured_later_requests(f):
    requests = guide_items(f,{})
    for item in requests:
        chosen = item["request"]
        if item["id"]=="spectrum":
            # The independent file lists the intentionally unselected block
            # first; this exact binding is not the original leading subset.
            chosen.pop("choose_columns")
            rules=chosen["intent"]
            rules["selection"]={"blocks":[{"source_id":"source:0","table_id":"table:0","block_id":f"block:{j}"}
                                          for j in range(1,f["samples"]+1)]}
    return requests


def repeat_request(f, target, reference, current, *, separate=True):
    from test_reviewed_paper_intake_native import intake_request
    operation = intake_request(f,target,current)
    operation["title"] = f"Independent observed cohort {f['cohort']}"
    operation["items"] = measured_later_requests(f)
    roles_by_item = {record["figure_id"]:record["revision_token"] for record in reference["figures"]}
    roles = {}
    prefix = f["cohort"].lower()
    for item in operation["items"]:
        original = item["id"]
        item["id"] = prefix + "-" + original
        ids = {"spectrum":[f"E{i:02}" for i in range(f["samples"])],
               "modulus":[f"DMA {i:02}" for i in range(f["samples"])],
               "strength":[f"{i+1:02}" for i in range(f["samples"])]}.get(original)
        known_condition = {"balance":"50 mbar pressure step",
            "cooling":"Dry nitrogen cooling at 5 K/min",
            "spectrum":"ATR 32 scans",
            "modulus":"17 mm gauge dry DMA",
            "strength":"Room temperature",
            "field":"Pa at calibrated physical surface"}[original]
        incompatible = original=="modulus" and f["cohort"]=="C"
        roles[item["id"]] = {"figure_id":original,"expected_revision":roles_by_item[original],
             **({"specimens":[{"reference":label,"observed":label} for label in ids]} if ids else {}),
             "condition":{"reference":known_condition,
                          "observed":"21 mm gauge dry DMA" if incompatible else known_condition},
             "comparison":"separate" if incompatible and separate else "match"}
    scope = operation["archive_review"]
    scope["reference_protocol"] = {"generation":reference["generation"],"items":roles,
        "comparison_page":{"id":f"{prefix}-paired","name":f"Run {f['cohort']} independently paired",
                           "width_mm":235,"height_mm":290}}
    for page in scope["pages"]:
        page["id"] = prefix+"-"+page["id"]
        page["name"] = f"Run {f['cohort']} {page['name']}"
        for panel in page["panels"]:
            panel["item_id"] = prefix+"-"+panel["item_id"]
    return operation


def reference_fixture_native(root,samples):
    from test_reviewed_paper_intake_native import intake_request, staged_review
    original = root / "Protocol reference originals"
    original.mkdir()
    f = measured_fixture(original,samples)
    archive = root / "One editable independent experiment.sciplot"
    stage = root / "Reference scientific protocol"
    preview,*_ = staged_review(f,intake_request(f,archive),stage)
    done = _cli("task","group","resume",stage,"--review",
                wire(root,"reference-approved",{"review_id":preview["review_id"],"action":"approve"}))
    assert done["status"]=="complete"
    return f,archive,done["result"]


def raw_measured_control(reference, cohort, comparisons):
    """Expect each paired cell/arithmetic from independent raw candidate exports."""
    by_kind = {item["kind"]:item for item in comparisons if item["kind"] in {"dma","grouped","scalar"}}
    d,g,s=(by_kind[kind] for kind in ("dma","grouped","scalar"))
    names = ("reference","observed")
    # Owner emits rows from the exact corpus; this test separately derives
    # expected measured intersection and checks both stored cell coordinates.
    if cohort["cohort"] == "B":
        assert d["status"] == "comparable"
        raw_reference=list(csv.reader(reference["originals"][3].open()))
        refs={}
        for i in range(cohort["samples"]):
            for r,values in enumerate(raw_reference[1:],start=1):
                t = float(values[2*i]) - (0 if i%2 else 273.15)
                y = float(values[2*i+1]) * (1000 if i%2 else .001) if values[2*i+1] else None
                refs.setdefault((i,t),[]).append((r,y))
        expected={(i,t) for (i,t), (_,y,_) in cohort["expected_dma"].items()
                  if y is not None and len(refs.get((i,t),[]))==1 and refs[i,t][0][1] is not None}
        assert d["counts"]["matched"]==len(expected)
        assert {(int(p["sample"].removeprefix("DMA ")),p["x"]) for p in d["pairs"]}==expected
        sha_l,sha_r=file_sha256(reference["originals"][3]),file_sha256(cohort["originals"][3])
        for point in d["pairs"]:
            i,t = int(point["sample"].removeprefix("DMA ")),point["x"]
            old,new=(point[n] for n in names)
            r,y0=refs[i,t][0]
            rr,y1,c=cohort["expected_dma"][i,t]
            assert (old["y"],new["y"],point["delta"])==pytest.approx((y0,y1,y1-y0))
            assert (old["cells"]["y"]["row_0"],old["cells"]["y"]["column_0"],old["cells"]["y"]["sha256"])==(r,2*i+1,sha_l)
            assert (new["cells"]["y"]["row_0"],new["cells"]["y"]["column_0"],new["cells"]["y"]["sha256"])==(rr,c+1,sha_r)
        for temperature in (4,cohort["points"]-4):
            assert any(m["x"]==temperature and m["reason"]=="no_exact_measured_partner"
                       for m in d["unmatched"]["reference"])
        assert any(m["reason"]=="missing_measurement" for m in d["unmatched"]["observed"])
    else:
        assert d["status"]=="separate" and not d["pairs"] and d["counts"]["matched"]==0
        assert d["condition"]["observed"]!=d["condition"]["reference"]
    assert g["status"]==s["status"]=="comparable"
    assert g["counts"]["matched"]==cohort["samples"]*2
    assert g["axes"]["y"]["unit"]=="MPa"
    for row in g["pairs"]:
        i,j=int(row["sample"])-1,("Dry","Wet").index(row["condition"])
        earlier,later=(row[n] for n in names)
        base=[i+j+k*.5-2 for k in range(reference["n"]) if k!=2]
        expected=cohort["expected_group"][row["sample"],row["condition"]]
        assert (earlier["n"],earlier["mean"],earlier["sd"])==pytest.approx((len(base),mean(base),stdev(base)))
        assert (later["n"],later["mean"],later["sd"],row["delta"])==pytest.approx(
            (expected["n"],expected["mean"],expected["sd"],expected["mean"]-mean(base)))
        reconstructed=sorted((r["row_0"],r["value"]) for r in later["observations"]+later["excluded"])
        assert [r for r,y in reconstructed] == [r for r,y in expected["raw"]]
        assert [r for r,y in reconstructed if y is None] == [r for r,y in expected["raw"] if y is None]
        assert [y for _,y in reconstructed if y is not None] == pytest.approx(
            [y for _,y in expected["raw"] if y is not None])
        assert all(r["column_0"]==2 and r["sheet"]==f"Observed {cohort['cohort']} replicates"
                   for r in later["observations"]+later["excluded"])
    old_field={(x,y):(r,z) for r,(x,y,z) in enumerate(reference["field"],start=2)}
    later_field=cohort["expected_field"]
    exact={(x,y) for (x,y),(_,z) in old_field.items() if z is not None and later_field.get((x,y),(0,None))[1] is not None}
    assert {(p["x"],p["y"]) for p in s["pairs"]}==exact and s["counts"]["matched"]==len(exact)
    assert [s["axes"][axis]["unit"] for axis in ("x","y","z")]==["mm","mm","Pa"]
    for point in s["pairs"]:
        key = point["x"],point["y"]
        a,b=old_field[key],later_field[key]
        assert [(point[name]["cells"]["z"]["row_0"],point[name]["z"]) for name in names] == [a,b]
        assert point["delta"]==pytest.approx(b[1]-a[1])
    assert (0,0) in exact and any(p["reference"]["z"]==p["observed"]["z"]==0 for p in s["pairs"])
    assert any(r["reason"]=="blank_z" for r in s["unmatched"]["reference"])
    assert any(r["reason"]=="blank_z" for r in s["unmatched"]["observed"])


def repeat_answers(f,pending):
    """Consume exact offered question IDs, never recycle the reference answers."""
    by_id={row["id"]:row for row in pending["items"]}
    responses=pending["next_step"]["responses_template"]
    for item in responses:
        key=item["item_id"].split("-",1)[1]
        question=by_id[item["item_id"]]["task"]["question"]
        answer=item["response"]
        assert answer["expected_question_id"]==question["question_id"]
        assert key in {"spectrum","modulus"},question
        source = f["originals"][2 if key=="spectrum" else 3]
        assert any(row["sha256"]==f["hashes"][str(source)] for row in question["plan"]["sources"])
        if question["field"]=="stacked_ftir_blocks":
            offered,=[d["options"] for d in question["plan"]["decisions"] if d["field"]=="blocks"]
            assert len(offered)==f["samples"]+1
            answer["choices"]={"blocks":offered[1:]}
        else:
            assert question["field"]=="semantic_plan"
        answer["confirm_plan"]=True
    assert any(r["item_id"].endswith("modulus") for r in responses)
    return responses


def _prepared_repeat(f,target,reference,current,state,*,separate=True,expect="needs_review"):
    from time import perf_counter
    root=f["root"]
    before=(file_sha256(target),target.stat().st_ino)
    request=repeat_request(f,target,reference,current,separate=separate)
    start=perf_counter()
    pending=_cli("task","group","start","--group-dir",state,
                 "--request",wire(root,"request-"+state.name,request))
    plan=perf_counter()-start
    assert pending["status"]=="needs_input" and not pending.get("previews")
    assert {(row["item_id"].split("-",1)[1]) for row in pending["questions"]}=={"spectrum","modulus"}
    assert pending["reference_protocol"]["generation"]==reference["generation"]
    answers=repeat_answers(f,pending)
    start=perf_counter()
    preview=_cli("task","group","resume",state,"--responses",wire(root,"answers-"+state.name,answers),
                 success=expect!="blocked")
    review=perf_counter()-start
    assert preview["status"]==expect,preview.get("blocker",preview)
    assert (file_sha256(target),target.stat().st_ino)==before
    if expect=="blocked":
        assert preview["blocker"]["reason_code"]=="project_file_protocol_incompatible"
        return preview,plan,review
    _comparison_preview(preview,f)
    return preview,plan,review


def _comparison_preview(preview,cohort):
    import pymupdf
    compared=3 if cohort["cohort"]=="B" else 2
    assert len(preview["result"]["figures"])==6+compared
    assert len(preview["result"]["pages"])==3
    assert sum(item.get("role")=="comparison" for item in preview["previews"])==compared
    for item in preview["previews"]:
        path=Path(item["path"])
        assert file_sha256(path)==item["sha256"]
        with pymupdf.open(path) as doc:
            page=doc[0]
            assert page.get_drawings() or page.get_image_info()
            if item.get("item_id")==cohort["cohort"].lower()+"-paired":
                assert (page.rect.width,page.rect.height)==pytest.approx((235*72/25.4,290*72/25.4),abs=.02)


def _facts_from_exact_archive(target,receipt):
    """Resolve rather than substitute the durable exact source-side evidence."""
    from sciplot_core.panel_assembly.archive_comparison_rows import _read_exact
    from sciplot_core.panel_assembly.archive_selection import PageFigureReader
    from sciplot_core.project_lifecycle.contracts import RevisionToken
    from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
    figures={row["figure_id"]:row["revision_token"] for row in receipt["figures"]}
    rows=[]
    with project_file_read_session(target,logical=True) as session:
        owner=PageFigureReader(session,authenticate_native=False)
        for row in receipt["comparisons"]:
            if row["status"]!="comparable":
                rows.append({**row,"pairs":[]})
                continue
            selected=owner.selected_figure(RevisionToken.from_payload(figures[row["figure_id"]]),"exact")
            evidence=_read_exact(session,selected.owner,selected.envelope["document"])
            assert evidence["counts"]==row["counts"]
            rows.append(evidence)
    return rows


def _select_page(receipt,id_):
    return next(row["page_token"] for row in receipt["pages"] if row["page_id"]==id_)


def _paper_selected_repeat(root,target,reference,earlier,later):
    from test_project_history_recovery_native import _figure_item,_issue,_page_item
    f={"root":root,"rid":reference["project_id"],"cli":_cli,"wire":lambda request:wire(root,"issue-request",request)}
    edges={row["figure_id"]:row["revision_token"] for row in earlier["figures"]}
    now={row["figure_id"]:row["revision_token"] for row in later["figures"]}
    selected=_issue(f,target,"Issued independently compared experiment",[
        _page_item(_select_page(earlier,"b-paired"),"Earlier_matched",policy="exact"),
        _page_item(_select_page(later,"c-paired"),"Current_matched"),
        _figure_item(edges["compare-b-modulus"],"Earlier_exact_DMA",policy="exact"),
        _figure_item(now["c-modulus"],"Explicit_separate_DMA"),
        _figure_item(now["compare-c-field"],"Current_exact_XYZ")])
    return selected["folder"]


def _read_pair_csv(folder,earlier,later,expected_records):
    import pymupdf
    from PIL import Image
    for label,refs in (("Earlier_matched",earlier),("Current_matched",later)):
        csv_file,=folder.glob("*"+label+"*.csv")
        pdf_file,=folder.glob("*"+label+"*.pdf")
        tiff_file,=folder.glob("*"+label+"*.tiff")
        assert "OMIT-" not in csv_file.read_text()
        exact=list(csv.DictReader(csv_file.open(newline="")))
        matched=[row for row in exact if row["record"]=="comparison_difference"]
        assert len(matched)==sum(item["counts"]["matched"] for item in refs["comparisons"])
        for record in exact:
            operation=record["operation"]
            if not operation:
                continue
            fact=json.loads(operation)
            if fact.get("kind")=="measured_comparison":
                assert fact["role"] in {"reference","observed"} and fact["member"]["scientific_hash"]
                assert fact["scope"] in {"paired","unmatched"}
        with pymupdf.open(pdf_file) as doc:
            assert doc[0].get_drawings() and doc[0].rect.width==pytest.approx(235*72/25.4,abs=.02)
        with Image.open(tiff_file) as img:
            assert img.mode=="RGB" and img.info["dpi"]==(300.,300.)
        physical={r["source_sha256"] for r in exact if r["source_sha256"]}
        assert physical==expected_records[label]
    separate,=folder.glob("*Explicit_separate_DMA*.csv")
    assert "comparison_difference" not in separate.read_text()


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples",[2,8])
def test_two_independent_repeats_measured_then_issued_from_one_offline_project(tmp_path,samples):
    root=tmp_path.resolve()
    reference,target,baseline=reference_fixture_native(root,samples)
    verify_repeated_protocol(root,samples,reference,target,baseline)


def verify_repeated_protocol(root,samples,reference,target,baseline):
    from time import perf_counter
    b,c=(independent_cohort(root,samples,visit=key) for key in "BC")
    current=_cli("project","catalog",target)
    earlier_state=root/"Review B observed data"
    review_b,plan_b,elapsed_b=_prepared_repeat(b,target,baseline,current,earlier_state)
    start=perf_counter()
    approved_b=_cli("task","group","resume",earlier_state,"--review",
                    wire(root,"approve-b",{"review_id":review_b["review_id"],"action":"approve"}))
    save_b=perf_counter()-start
    result_b=approved_b["result"]
    assert approved_b["status"]=="complete" and result_b["generation"]!=baseline["generation"]
    raw_measured_control(reference,b,_facts_from_exact_archive(target,result_b))

    current=_cli("project","catalog",target)
    if samples==2:
        _prepared_repeat(c,target,baseline,current,root/"Incompatible condition cannot be paired",
                         separate=False,expect="blocked")
    later_state=root/"Review C observed data"
    review_c,plan_c,elapsed_c=_prepared_repeat(c,target,baseline,current,later_state)
    start=perf_counter()
    approved_c=_cli("task","group","resume",later_state,"--review",
                    wire(root,"approve-c",{"review_id":review_c["review_id"],"action":"approve"}))
    save_c=perf_counter()-start
    result_c=approved_c["result"]
    assert approved_c["status"]=="complete" and result_c["generation"]!=result_b["generation"]
    raw_measured_control(reference,c,_facts_from_exact_archive(target,result_c))
    for row in baseline["figures"]:
        assert _cli("plot","open",target,"--figure",row["revision_token"]["plot_id"],"--direct")[
            "revision_token"]==row["revision_token"]
    hashes={p:file_sha256(p) for f in (reference,b,c) for p in f["originals"]}
    for p in hashes:
        p.rename(p.with_name("offline "+p.name))
    moved=target.rename(root/"Portable offline repeated experiments.sciplot")
    start=perf_counter()
    for state,result in ((earlier_state,result_b),(later_state,result_c)):
        receipt=_cli("task","group","inspect",state,"--recipient",moved)
        assert receipt["status"]=="complete"
        assert receipt["result"]["comparisons"]==result["comparisons"]
        assert receipt["result"]["pages"]==result["pages"]
    reopen=perf_counter()-start
    start=perf_counter()
    package=_paper_selected_repeat(root,moved,baseline,result_b,result_c)
    expected={"Earlier_matched":{hashes[p] for f in (reference,b) for p in f["originals"][3:]},
              "Current_matched":{hashes[f["originals"][4]] for f in (reference,c)}}
    _read_pair_csv(package,result_b,result_c,expected)
    paper=perf_counter()-start
    print(f"R09 native {samples}: B plan/review/save={plan_b:.3f}/{elapsed_b:.3f}/{save_b:.3f}s, "
          f"C={plan_c:.3f}/{elapsed_c:.3f}/{save_c:.3f}s, two moved receipts={reopen:.3f}s, actual separate paper={paper:.3f}s",flush=True)
