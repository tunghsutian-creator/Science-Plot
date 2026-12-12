"""Real independent acquisitions and paired scientific release/reissue controls."""

import csv
import json
from statistics import mean, stdev
from time import perf_counter

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from test_task_ordinary_categorical_native import _cli


def _session(root):
    def wire(name, payload):
        out = root / f"{name}.wire.json"
        out.write_text(json.dumps(payload, ensure_ascii=False))
        return out

    def call(name, *args, success=True):
        started = perf_counter()
        response = _cli(*args, success=success)
        (root / f"{name}.json").write_text(json.dumps(response, ensure_ascii=False))
        with (root/"timing.jsonl").open("a") as handle:
            handle.write(json.dumps({"step":name,"seconds": perf_counter()-started})+"\n")
        return response

    return call, wire


def _instrument(file, names, side, repeats, points, *, corrected=False):
    from openpyxl import Workbook

    b=Workbook()
    strength=b.active
    strength.title="Measured strength"
    dma=b.create_sheet("Measured DMA")
    tstamp=("2025-11-04T10:03:30Z","2025-11-04T12:15:30Z")[side]
    tail=("Instrument Run ID","Acquisition Timestamp","Protocol ID")
    records=[(f"LOAD-RUN-{side+1}",tstamp,"Tensile23C-2mmMin"),
             (f"DMA-RUN-{side+1}",tstamp,"DMA-1Hz-2Kmin")]
    strength.append(("Sample","Condition","Strength (MPa)",*tail))
    actual={}
    for i,sample in enumerate(names):
        for j,condition in enumerate(("Dry","Wet")):
            values=[]
            for k in range(repeats):
                value=19 + 2*i - 1.5*j + .25*k + 1.75*side
                if corrected and (i,j,k)==(0,0,0):
                    value += 12
                strength.append((sample,condition,value,*records[0]))
                values.append(value)
            actual[(sample,condition)]=values

    tags=[("K","kPa") if side==0 else ("°C","GPa") for _ in names]
    dma.append([x for s, (xu,yu) in zip(names,tags,strict=True)
                for x in (f"Temperature ({xu})",f"{s} Storage Modulus ({yu})")]+list(tail))
    dma_actual={}
    for j in range(points):
        # Same physical ramp, but neither a sample-only blank nor an
        # intentionally displaced last coordinate can become a made-up pair.
        t=j*.5
        if side and j==points-1:
            t+=.25
        row=[]
        for i,sample in enumerate(names):
            value=5 + .15*i - .12*j + 1.25*side
            if corrected and (i,j)==(0,2):
                value += .75
            if side and i==0 and j==4:
                value=None
            row += [t+273.15 if side==0 else t,
                    None if value is None else value*(1000 if side==0 else .001)]
            dma_actual[sample,t]=value
        dma.append(row+list(records[1]))
    b.save(file)
    b.close()
    return {"file":file,"sha":file_sha256(file),"strength":actual,"dma":dma_actual,"records":records}


def _scalar(file, side):
    from openpyxl import Workbook

    b=Workbook()
    sheet=b.active
    sheet.title="Measured scalar map"
    sheet.append(("X position","Y height","Z response"))
    sheet.append(("mm","mm","Pa"))
    for y in range(3):
        for x in range(5):
            z=None if side and (x,y)==(2,1) else (3*x+y)*.25 + side
            sheet.append((x,y,z))
    b.save(file)
    b.close()
    return {"source":str(file),"heatmap":{"table_selection":{"sheet":sheet.title,"header_rows":[0],
        "unit_row":1,"data_start_row":2,"data_end_row":17},"column_indices":{"x":0,"y":1,"z":2},
        "grid":{"x_values":list(range(5)),"y_values":list(range(3))}}}


def _record(workbook, family, names):
    column=3 if family=="strength" else 2*len(names)
    return {"source_sha256":workbook["sha"],"sheet":"Measured strength" if family=="strength" else "Measured DMA",
            "header_row":0,"run_column":column,"record_column":column+1,"record_kind":"timestamp",
            "protocol_column":column+2}


def _intake(target, key, book, names, repeats, scalar, *, baseline=None, first=None):
    st={"source":str(book["file"]),"missing_values":"exclude","categorical":{
        "mode":"mean_sample_sd_n","sample_column":0,"condition_column":1,"value_columns":[{"column_index":2}],
        "source_sha256":book["sha"],"category_order":names,"condition_order":["Dry","Wet"],
        "table_selection":{"sheet":"Measured strength","header_rows":[0],"data_start_row":1,
                           "data_end_row":1+len(names)*2*repeats}}}
    if len(names) == 8:
        # Keep all sixteen strength groups and use a two-condition key on
        # both acquisitions. The default sixteen swatches exceed the frame.
        st["categorical"]["series_styles"] = [{"label": "Dry", "color": "#94B6EF"},
                                               {"label": "Wet", "color": "#4472C4"}]
    dma={"sources":[str(book["file"])],"intent":{"rule_id":"dma_temperature_sweep","x":{"quantity":"temperature","unit":"°C"},
        "y":{"quantity":"storage_modulus","unit":"MPa"},
        "selection":{"blocks":[{"source_id":"source:0","table_id":"table:1","block_id":f"block:{i}"}
                               for i in range(len(names))]}}}
    # Workbook sheets are enumerated by physical catalog title, so DMA is the first
    # discovered numeric DMA table, not an inferred label at approval time.
    studies=[(f"{key}-strength","Strength",st),(f"{key}-dma","DMA",dma),(f"{key}-map","Measured map",scalar)]
    group={"project_file":str(target),"pages":[{"id":key,"name":key,"rows":2,"columns":2,"width_mm":328,
         "height_mm":230,"panels":[{"item_id":i,"row":j//2,"column":j%2} for j,(i,_,_) in enumerate(studies)]}]}
    if baseline:
        group.update(expected_project_id=baseline["project_id"],expected_generation=baseline["generation"])
        comparison={}
        figures={row["figure_id"]:row["revision_token"] for row in baseline["figures"]}
        for item, _, _ in studies:
            typ=item.split("-",1)[1]
            ref=f"reference-{typ}"
            condition={"strength":"Tensile23C-2mmMin","dma":"DMA-1Hz-2Kmin","map":"calibrated Pa plane"}[typ]
            comparison[item]={"figure_id":ref,"expected_revision":figures[ref],
                              "condition":{"reference":condition,"observed":condition},"comparison":"match"}
            if typ!="map":
                comparison[item].update(specimens=[{"reference":s,"observed":s} for s in names],
                    acquisition={"reference":[_record(first,typ,names)],"observed":[_record(book,typ,names)]})
        group["reference_protocol"]={"generation":baseline["generation"],"items":comparison,
             "comparison_page":{"id":"paired","name":"Paired quantitative experiment","width_mm":235,"height_mm":360}}
    return {"version":1,"title":"Physically independent run originals","archive_review":group,
            "items":[{"id":i,"label":label,"request":{"version":1,"action":"create",**r}} for i,label,r in studies]}


def _stage(call, wire, root, name, payload):
    group=root/f"g-{name}"
    pending=call(f"{name}-start","task","group","start","--group-dir",group,"--request",wire(name,payload))
    while pending["status"]=="needs_input":
        answers=pending["next_step"]["responses_template"]
        for answer in answers:
            answer["response"]["confirm_plan"]=True
        pending=call(f"{name}-answers","task","group","resume",group,"--responses",wire(f"{name}-reply",answers))
    assert pending["status"]=="needs_review",pending
    done=call(f"{name}-approve","task","group","resume",group,"--review",wire(f"{name}-accept",
        {"action":"approve","review_id":pending["review_id"]}))
    assert done["status"]=="complete"
    return done["result"]


def _observation(root, samples):
    call,wire=_session(root)
    p=(root/"One authentic comparison study.sciplot").resolve()
    names=[f"S{i+1:02}" for i in range(samples)]
    repeats,points=(4,13) if samples==2 else (15,33)
    a=_instrument(root/"Reference original.xlsx",names,0,repeats,points)
    b=_instrument(root/"Observed original.xlsx",names,1,repeats,points)
    fixed=_instrument(root/"Explicit corrected acquisition.xlsx",names,1,repeats,points,corrected=True)
    scalar_a=_scalar(root/"Reference original grid.xlsx",0)
    scalar_b=_scalar(root/"Observed original grid.xlsx",1)
    prior=_stage(call,wire,root,"reference",_intake(p,"reference",a,names,repeats,scalar_a))
    paired=_stage(call,wire,root,"observed",_intake(p,"observed",b,names,repeats,scalar_b,baseline=prior,first=a))
    assert {r["kind"] for r in paired["comparisons"]}=={"grouped","dma","scalar"}
    return p, call, wire, names, a, b, fixed, paired


def _raw_rows(file):
    with file.open(newline="") as h:
        return list(csv.DictReader(h))


def _signature(path):
    return file_sha256(path),path.stat().st_ino


def _item(kind,label,policy,token,*,full=True):
    selection={"expected_page":token} if kind=="page" else {"plot_id":token["plot_id"],"expected_revision":token}
    return {"kind":kind,"label":label,"policy":policy,**selection,
            "formats":["pdf","tiff_300","source_data"] if full else ["pdf"]}


def _stage_paper(call,wire,root,p,pid,title,items,*,success=True):
    folder,stage=root/f"issued-{title}",root/f"paper-{title}"
    req={"version":1,"mode":"review","title":title,"project_file":str(p),"out":str(folder),
         "expected_project_id":pid,"items":items}
    result=call(f"review-{title}","task","paper","start","--paper-dir",stage,"--request",wire(title,req),
                success=success)
    assert not folder.exists()
    return result,stage,folder


def _paper(call,wire,root,p,pid,title,items):
    result,stage,folder=_stage_paper(call,wire,root,p,pid,title,items)
    assert result["status"]=="needs_review",result
    approved=call(f"approve-{title}","task","paper","approve",stage,"--review-id",result["review_id"])
    assert approved["status"]=="complete"
    return folder


def _physical_triplet(pdf):
    import pymupdf
    from PIL import Image

    with pymupdf.open(pdf) as doc:
        page,=doc
        vector=len(page.get_drawings())
        assert vector>0
    with Image.open(pdf.with_name(pdf.stem+"_300dpi.tiff")) as img:
        assert img.info["dpi"] == pytest.approx((300,300),abs=.02)
        pixels=img.tobytes()
    rows=_raw_rows(pdf.with_name(pdf.stem+"_Source Data.csv"))
    pdf_sha=file_sha256(pdf)
    assert rows and all(row["pdf_sha256"]==pdf_sha for row in rows)
    deltas=[row for row in rows if row["record"]=="comparison_difference"]
    return {"rows":rows,"deltas":deltas,"vector":vector,"pixels":pixels}


def _raw_signature(triplet):
    return [{k:v for k,v in row.items() if k!="pdf_sha256"} for row in triplet["rows"]]


def _paired_row(row):
    note=row["notes"]
    if not note:
        return True
    if note.startswith("{"):
        return json.loads(note).get("scope")=="paired"
    return note not in ("missing_measurement","no_exact_measured_partner")


def _independent_numbers(triplet, a, b, names):
    rows=triplet["rows"]
    for identity, expected in b["strength"].items():
        sample, condition=identity
        reference=a["strength"][identity]
        selected=[r for r in rows if (r["sample"],r["condition"])==identity]
        for role, values, book in (("reference",reference,a),("observed",expected,b)):
            replicas=[r for r in selected if r["record"]=="comparison_replicate" and r["series_label"]==role]
            assert [float(r["raw_value"]) for r in replicas] == pytest.approx(values)
            assert {r["source_sha256"] for r in replicas}=={book["sha"]}
            assert all(r["sheet"]=="Measured strength" and r["column_0"]=="2" and int(r["row_0"])>0
                       for r in replicas)
            stats={r["quantity"]:float(r["statistic_value"]) for r in selected
                   if r["record"]=="comparison_statistic" and r["series_label"]==role}
            assert stats==pytest.approx({"mean":mean(values),"sample_sd":stdev(values),"n":len(values)})
        grouped_delta,=[r for r in selected if r["record"]=="comparison_difference"]
        assert float(grouped_delta["statistic_value"])==pytest.approx(mean(expected)-mean(reference))

    for sample in names:
        coords=[r for r in rows if r["sample"]==sample and r["record"]=="comparison_coordinate"]
        drows=[r for r in coords if _paired_row(r)]
        assert any(not _paired_row(r) for r in coords)
        actual={float(r["mapped_value"]):r["point_index"] for r in drows
                if r["source_sha256"]==a["sha"] and r["raw_unit"]=="K" and r["quantity"]=="x"}
        common=sorted(t for (s,t), val in b["dma"].items() if s==sample and val is not None
                      and (s,t) in a["dma"])
        delta=[r for r in rows if r["sample"]==sample and not r["condition"]
               and r["record"]=="comparison_difference"]
        positions={r["point_index"] for r in delta}
        # Unmatched physical observation rows may have their own point indices;
        # only paired records correspond to an actual difference row.
        ids={t:i for t,i in actual.items() if i and i in positions}
        assert set(ids)==set(common), (sample, sorted(ids), common)
        assert len(delta)==len(common)
        for t in common:
            pair=[r for r in drows if r["point_index"]==ids[t] and r["quantity"]=="y"]
            assert {r["source_sha256"] for r in pair}=={a["sha"],b["sha"]}
            mapped={r["source_sha256"]:float(r["mapped_value"]) for r in pair}
            assert mapped==pytest.approx({a["sha"]:a["dma"][sample,t],b["sha"]:b["dma"][sample,t]})
            observed,=[r for r in pair if r["source_sha256"]==b["sha"]]
            assert observed["raw_unit"]=="GPa" and float(observed["raw_value"])*1000==pytest.approx(b["dma"][sample,t])
            d,=[r for r in delta if r["point_index"]==ids[t]]
            assert float(d["statistic_value"])==pytest.approx(b["dma"][sample,t]-a["dma"][sample,t])


def _name_parts(folder):
    return {path.stem.split("_",1)[1]:path for path in folder.glob("*.pdf")}


def _create_pages(call,wire,p,tokens):
    def page(name, plots, width):
        ops=[{"op":"create_page","name":name,"width_mm":width,"height_mm":125,"rows":1,"columns":len(plots)}]
        ops.extend({"op":"add_figure","id":f"fit-{i}","plot_id":plot,"row":0,"column":i}
                   for i,plot in enumerate(plots))
        call("create-"+name,"compose","archive-apply",p,"--page",name,"--operations",
             "@"+str(wire(name+"-ops",ops)))
    page("main",[tokens["grouped"]["plot_id"],tokens["dma"]["plot_id"]],360)
    page("si",[tokens["dma"]["plot_id"],tokens["grouped"]["plot_id"]],328)
    page("held-map",[tokens["scalar"]["plot_id"]],143)
    pages=call("exact-pages","compose","archive-list",p)
    return {item["page_id"]:item["page_token"] for item in pages["pages"]}


def _figure(call,p,label,token):
    response=call(label,"plot","open",p,"--figure",token["plot_id"],"--direct")
    return response["revision_token"]


def _raw_only_legacy(root,call,wire,p,pid,old_pins,tokens,comparisons,b,fixed):
    from shutil import copyfile

    clone=(root/"Measured legacy-only correction.sciplot").resolve()
    copyfile(p,clone)
    dma_operand=comparisons["dma"]["observed_revision"]
    style={"mode":"plan","plot_id":dma_operand["plot_id"],"base_revision":dma_operand["revision"],
           "expected_project_id":pid,"expected_revision":dma_operand,"idempotency_key":"caption-only",
           "property":"axis.label","target_id":"axis:y","value":"Storage modulus (MPa)"}
    style_plan=call("legacy-style-only-plan","plot","intent",clone,"--request",wire("style-only-plan",style),"--direct")
    style_saved=call("legacy-style-only-apply","plot","intent",clone,"--request",
                     wire("style-only-apply",style_plan["apply_request"]),"--direct")
    assert style_saved["revision_token"]["scientific_hash"]==dma_operand["scientific_hash"]
    assert style_saved["revision_token"]["revision"]==dma_operand["revision"]+1
    assert _figure(call,clone,"legacy-style-does-not-expire-measured-result",tokens["dma"])==tokens["dma"]
    source_page=call("legacy-current-before","compose","archive-inspect",clone,"--page","main")["page_token"]
    original=call("legacy-project","project","catalog",clone)
    packet,stage,out=_stage_paper(call,wire,root,clone,pid,"Late-approval-PDF-only",[
        _item("page","Main-PDF","current",source_page,full=False),
        _item("figure","Figure-PDF","current",tokens["grouped"],full=False)])
    assert packet["status"]=="needs_review"
    observed=comparisons["grouped"]["observed_revision"]
    operation={"operation":"correct_batch","mode":"plan","source":str(fixed["file"]),
           "expected_generation":original["generation"],"base_revision":observed["revision"],
           "plot_id":observed["plot_id"],"replace_samples":["S01"]}
    untouched=_signature(clone)
    plan=call("legacy-retest-plan","project","batch-data",clone,"--request",wire("legacy-retest",operation))
    assert plan["status"]=="ready" and _signature(clone)==untouched
    applied=call("legacy-retest","project","batch-data",clone,"--request",wire("legacy-apply",plan["apply_request"]))
    assert applied["status"]=="saved" and _signature(clone)!=untouched
    unchanged=_signature(clone)
    late=call("legacy-late-pdf","task","paper","approve",stage,"--review-id",packet["review_id"],success=False)
    pending_code="project_file_measured_comparison_pending"
    assert late["reason_code"]==pending_code and not out.exists() and _signature(clone)==unchanged
    visible=call("legacy-pending-standalone","plot","open",clone,"--figure",tokens["grouped"]["plot_id"],
                 "--direct",success=False)
    assert visible["reason_code"]==pending_code
    next_page=call("legacy-comparator-currentness","compose","archive-inspect",clone,"--page","main")["page_token"]
    for label,item in [
        ("Legacy-current-page",_item("page","Main-PDF","current",next_page,full=False)),
        ("Legacy-current-figure",_item("figure","Figure-PDF","current",tokens["grouped"],full=False)),
    ]:
        refused, _, _=_stage_paper(call,wire,root,clone,pid,label,[item],success=False)
        assert refused["reason_code"]==pending_code
    exact=_paper(call,wire,root,clone,pid,"Legacy-historical-fact",[
        _item("page","Exact-Historical-Main","exact",old_pins["main"]),
        _item("figure","Exact-Historical-Grouped","exact",tokens["grouped"])])
    assert _signature(clone)==unchanged
    authored=_physical_triplet(_name_parts(exact)["Exact-Historical-Grouped"])
    assert {r["source_sha256"] for r in authored["rows"] if r["series_label"]=="observed"} == {b["sha"]}


def _refresh_request(pid,sources,selected,old_pins,tokens,comparisons,a,fixed,names):
    actions=[{"expected_revision":tokens[k],"action":"refresh","operands":{
                 side:c[f"{side}_revision"] for side in ("reference","observed")},
              "acquisition":{"reference":[_record(a, "strength" if k=="grouped" else "dma",names)],
                             "observed":[_record(fixed, "strength" if k=="grouped" else "dma",names)]}}
             for k,c in comparisons.items() if k!="scalar"]
    return {"mode":"review","expected_project_id":pid,"expected_generation":sources["generation"],
             "idempotency_key":"sealed-original-paired-refresh",
             "operations":[{"kind":"workbook_correction","shared_source":selected,"source":str(fixed["file"])}],
             "comparison_updates":actions,
             "page_rebinds":[{"expected_page":old_pins[page],
                             "panels":[{"panel_id":f"fit-{i}","recipient_plot_id":tokens[k]["plot_id"]}
                                       for i,k in enumerate(order)]} for page,order in [
                                           ("main",("grouped","dma")),("si",("dma","grouped"))]]}




def _decision_controls(root, call, wire, p, request, before, comparisons, tokens, observed, fixed):
    from copy import deepcopy
    from shutil import copyfile

    def edit(name, archive, payload, *, success=True):
        return call(name,"plot","replace-series-source",archive,"--request",wire(name,payload),"--direct",success=success)

    # Losing a comparison in the prospective read must fail before adoption.
    from contextlib import closing
    from unittest.mock import patch

    from sciplot_core.panel_assembly.archive_selection import PageFigureReader
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.plot_protocol.rpc import invoke
    from sciplot_core.project_lifecycle import project_file_comparison_checkpoint as checkpoint
    from sciplot_core.project_lifecycle.errors import EngineError

    comparison_id = request["comparison_updates"][0]["expected_revision"]["plot_id"]
    prospective = []
    observe = checkpoint._current_observation
    head = PageFigureReader._head

    def remember_overlay(*args, **kwargs):
        session, state = observe(*args, **kwargs)
        prospective.append(session)
        return session, state

    def missing_comparison(reader, plot_id):
        if prospective and reader.session is prospective[0] and plot_id == comparison_id:
            return None
        return head(reader, plot_id)

    with (closing(PlotService()) as service,
          patch.object(checkpoint, "_current_observation", remember_overlay),
          patch.object(PageFigureReader, "_head", missing_comparison),
          pytest.raises(EngineError) as refused):
        invoke(service, "project.file-replace-series-source", {"target": str(p), "request": request})
    assert len(prospective) == 1 and _signature(p) == before
    assert refused.value.reason_code == "checkpoint_comparison_stale"
    assert refused.value.repair == {"action": "project.open", "plot_id": comparison_id,
                                    "role": "comparison", "missing_plot_id": comparison_id}

    old_acquisition=deepcopy(request)
    old_acquisition["idempotency_key"]="reject-obsolete-recorded-identity"
    for row in old_acquisition["comparison_updates"]:
        row["acquisition"]["observed"][0]["source_sha256"]=observed["sha"]
    refused=edit("old-acquisition-refused",p,old_acquisition,success=False)
    assert refused["status"]=="failed" and _signature(p)==before

    held=(root/"Explicit historical comparison.sciplot").resolve()
    copyfile(p,held)
    retained=_signature(held)
    keep=deepcopy(request)
    keep["page_rebinds"]=[]
    for row in keep["comparison_updates"]:
        row["action"]="keep_historical"
        row.pop("acquisition")
    keep["idempotency_key"]="retained-exact-historical-cancel"
    staged=edit("keep-cancelled-draft",held,keep)
    assert staged["status"]=="needs_review" and _signature(held)==retained
    assert all(row["status"]=="historical_only" for row in staged["comparison_impact"])
    rejected=edit("cancel-keep-review",held,{**staged["apply_request"],"mode":"cancel"})
    assert rejected["status"]=="cancelled" and _signature(held)==retained

    keep["idempotency_key"]="retained-exact-historical-adoption"
    staged=edit("keep-reviewed",held,keep)
    assert _signature(held)==retained and staged["status"]=="needs_review"
    saved=edit("keep-approved",held,staged["apply_request"])
    observed_ids={comparisons[k]["observed_revision"]["plot_id"] for k in ("grouped","dma")}
    assert {t["plot_id"] for t in saved["modified"]}==observed_ids
    assert _signature(held)!=retained and _signature(p)==before
    for k in ("grouped","dma"):
        pending=call("keep-pending-"+k,"plot","open",held,"--figure",tokens[k]["plot_id"],"--direct",success=False)
        assert pending["reason_code"]=="project_file_measured_comparison_pending"
    old=_paper(call,wire,root,held,request["expected_project_id"],"Historical-only-accepted",[
        _item("figure","Retained-exact-grouped","exact",tokens["grouped"])])
    old_rows=_physical_triplet(_name_parts(old)["Retained-exact-grouped"])
    assert any(row["series_label"]=="observed" and row["source_sha256"]==observed["sha"]
               for row in old_rows["rows"])
    assert all(row["source_sha256"]!=fixed["sha"] for row in old_rows["rows"])


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples",[2,8])
def test_native_comparison_refresh_rebinds_only_selected_and_recomputes_exact_pairs(tmp_path,samples):
    p,call,wire,names,a,b,fixed,paired=_observation(tmp_path,samples)
    pid=paired["project_id"]
    comparisons={entry["kind"]:entry for entry in paired["comparisons"]}
    figs={entry["figure_id"]:entry["revision_token"] for entry in paired["figures"]}
    tokens={k:figs[c["figure_id"]] for k,c in comparisons.items()}
    old_pins=_create_pages(call,wire,p,tokens)
    sources=call("source-authority","project","sources",p)
    selected,=[{k:source[k] for k in ("source_id","sha256")} for source in sources["sources"]
               if source["sha256"]==b["sha"]]
    before=_signature(p)
    old=_paper(call,wire,tmp_path,p,pid,"Original-native-comparison",[
        _item("page","MainOriginal","current",old_pins["main"]),
        _item("page","SIOriginal","current",old_pins["si"]),
        _item("page","ScalarOriginal","current",old_pins["held-map"]),
    ])
    old_paths=_name_parts(old)
    old_main=_physical_triplet(old_paths["MainOriginal"])
    _independent_numbers(old_main,a,b,names)
    exact_old={path.name:_signature(path) for path in old.iterdir() if path.is_file()}

    if samples==2:
        _raw_only_legacy(tmp_path,call,wire,p,pid,old_pins,tokens,comparisons,b,fixed)

    request=_refresh_request(pid,sources,selected,old_pins,tokens,comparisons,a,fixed,names)

    def edit(name,payload,*,success=True):
        return call(name,"plot","replace-series-source",p,"--request",wire(name,payload),"--direct",success=success)

    if samples==2:
        _decision_controls(tmp_path,call,wire,p,request,before,comparisons,tokens,b,fixed)

    from shutil import copyfile

    qt_copy=tmp_path/"Qt preadoption.sciplot"
    copyfile(p,qt_copy)
    wire("Qt checkpoint",request)
    copyfile(fixed["file"],tmp_path/"Qt correction witness.xlsx")
    pending=edit("checkpoint-review",request)
    assert pending["status"]=="needs_review" and _signature(p)==before
    report={row["plot_id"]:row for row in pending["comparison_impact"]}
    assert set(report)=={tokens[k]["plot_id"] for k in ("grouped","dma")}
    assert {row["action"] for row in report.values()}=={"refresh"}
    assert {row["status"] for row in report.values()}=={"refreshed"}
    for k in ("grouped","dma"):
        row=report[tokens[k]["plot_id"]]
        assert row["before"]["observed_revision"]==comparisons[k]["observed_revision"]
        assert row["after"]["reference_revision"]==comparisons[k]["reference_revision"]
        assert row["after"]["observed_revision"]["revision"]==comparisons[k]["observed_revision"]["revision"]+1
        assert {impact["role"] for impact in row["roles"]}=={"observed"}
    if samples==2:
        actual=fixed["file"].read_bytes()
        fixed["file"].write_bytes(b["file"].read_bytes())
        try:
            changed=edit("checkpoint-raw-changed",pending["apply_request"],success=False)
            assert changed["status"]=="failed" and _signature(p)==before
        finally:
            fixed["file"].write_bytes(actual)
    applied=edit("checkpoint-approve",pending["apply_request"])
    assert _signature(p)!=before
    signature=_signature(p)
    expected={tokens[k]["plot_id"] for k in ("grouped","dma")}|{
        comparisons[k]["observed_revision"]["plot_id"] for k in ("grouped","dma")}
    assert {entry["plot_id"] for entry in applied["modified"]}==expected
    for side in ("reference",):
        for c in comparisons.values():
            key=f"{side}_revision"
            assert _figure(call,p,"held-reference-"+c["kind"],c[key])==c[key]
    assert _figure(call,p,"unaffected-scalar-compare",tokens["scalar"])==tokens["scalar"]
    for original in (a["file"],b["file"],fixed["file"]):
        original.rename(original.with_suffix(".offline"))
    replay=edit("checkpoint-lookup",{**pending["apply_request"],"mode":"lookup"})
    assert replay["modified"]==applied["modified"] and _signature(p)==signature
    catalog=call("final-pages","compose","archive-list",p)
    current={item["page_id"]:item["page_token"] for item in catalog["pages"]}
    for k in ("held-map","paired"):
        assert current[k]["member_sha256"]==old_pins[k]["member_sha256"]
    for k in ("main","si"):
        assert current[k]["revision"]==old_pins[k]["revision"]+1
    assert {path.name:_signature(path) for path in old.iterdir() if path.is_file()}==exact_old
    packaged=_paper(call,wire,tmp_path,p,pid,"Refreshed-native-comparison",[
        _item("page","MainCurrent","current",current["main"]),
        _item("page","SICurrent","current",current["si"]),
        _item("page","MainArchived","exact",old_pins["main"]),
        _item("page","SIArchived","exact",old_pins["si"]),
        _item("page","ScalarStillCurrent","current",current["held-map"]),
    ])
    assert _signature(p)==signature
    pdfs=_name_parts(packaged)
    current_main=_physical_triplet(pdfs["MainCurrent"])
    _independent_numbers(current_main,a,fixed,names)
    _independent_numbers(_physical_triplet(pdfs["SICurrent"]),a,fixed,names)
    for before_name,history_name in [("MainOriginal","MainArchived"),("SIOriginal","SIArchived"),
                                       ("ScalarOriginal","ScalarStillCurrent")]:
        prior=_physical_triplet(old_paths[before_name])
        same=_physical_triplet(pdfs[history_name])
        assert _raw_signature(prior)==_raw_signature(same)
        assert prior["pixels"]==same["pixels"]
