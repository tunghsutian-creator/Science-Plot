"""Manual R10 whole-workflow cold A/B control; isolated native runtime per action.

Run this harness from an immutable source snapshot with its actual Qt backend.
Each runtime wrapper must accept Python's "-m sciplot_core.cli"; both wrappers
must target exact immutable checked-out source and real native dependencies.
"""
import argparse
from base64 import b64decode
from csv import DictReader
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
from shutil import copyfile
from statistics import geometric_mean, median
import subprocess
from time import perf_counter

from sciplot_core.foundation.file_hashing import file_sha256
from test_reviewed_paper_intake_native import _responses, intake_request, measured_fixture, wire
from test_project_history_recovery_native import _figure_item, _page_item


_MODES = ("draw", "edit", "paper", "legacy")
_STUDY_LAYOUTS = ("b-main", "b-si", "b-paired", "c-main", "c-si", "c-paired")
_DROP_INDEPENDENT_IDENTITIES = {
    "project_id", "plot_id", "scientific_hash", "presentation_hash", "source_id",
}


class Cold:
    def __init__(self, runtime, folder):
        self.runtime, self.folder = runtime, folder
        self.phases = {}
        self.started = perf_counter()
        self.host_load_before = os.getloadavg()

    def __call__(self, phase, *args):
        start = perf_counter()
        result = subprocess.run(
            [str(self.runtime), "-m", "sciplot_core.cli", *map(str, args), "--json"],
            check=False, capture_output=True, text=True, timeout=360,
        )
        elapsed = perf_counter() - start
        self.host_load_after = os.getloadavg()
        self.phases[phase] = {"elapsed_s":elapsed, "fresh_cli_processes":1}
        (self.folder/(phase+".json")).write_text(result.stdout, encoding="utf-8")
        if result.returncode:
            raise RuntimeError((phase,result.returncode,result.stdout,result.stderr))
        return json.loads(result.stdout)


def _snapshot(path):
    return {"path":str(path),"sha256":file_sha256(path),"bytes":path.stat().st_size,"inode":path.stat().st_ino}


def _pdf_proof(path):
    import pymupdf
    with pymupdf.open(path) as document:
        assert document.page_count == 1
        page = document[0]
        pixels = page.get_pixmap(dpi=150,alpha=True)
        paths = page.get_drawings()
        text = page.get_text()
        images = page.get_image_info()
        assert paths or images, path
        return {
            "physical_pt":tuple(page.rect), "text":text,
            "native_vectors":hashlib.sha256(repr(paths).encode()).hexdigest(),
            "native_images":hashlib.sha256(repr(images).encode()).hexdigest(),
            "rgba_150":hashlib.sha256(pixels.samples).hexdigest(),
        }


def _artifact_proof(folder, *, independent_identities=False):
    from PIL import Image
    evidence = {}
    for pdf in sorted(folder.glob("*.pdf")):
        pdf_sha = file_sha256(pdf)
        # The normal named handoff owns the filenames. Anchor Source Data to
        # the *consumer's* delivered PDF, never compare two arbitrary rasters.
        tif, = folder.glob(pdf.stem+"*.tiff")
        candidates=tuple(folder.glob(pdf.stem+"*.csv"))
        if not candidates and (folder/"Source Data.csv").is_file() and len(tuple(folder.glob("*.pdf")))==1:
            candidates=(folder/"Source Data.csv",)
        data, = candidates
        with Image.open(tif) as image:
            assert image.info["dpi"] == (300.,300.) and image.mode == "RGB",tif
            pixels = (image.size,hashlib.sha256(image.tobytes()).hexdigest())
        with data.open(newline="",encoding="utf-8") as stream:
            rows=list(DictReader(stream))
        assert rows and all(r["pdf_sha256"]==pdf_sha for r in rows),data
        ignore = {"pdf_sha256"}|(_DROP_INDEPENDENT_IDENTITIES if independent_identities else set())
        physical=[{k:v for k,v in r.items() if k not in ignore} for r in rows]
        evidence[pdf.name]={"tiff":tif.name,"source_data":data.name,"pdf":_pdf_proof(pdf),"rgb_300":pixels,
            "scientific_rows":len(rows),
            "physical_csv_sha256":hashlib.sha256(json.dumps(physical,ensure_ascii=False,sort_keys=True).encode()).hexdigest()}
    assert evidence
    assert {path.name for path in folder.iterdir() if path.is_file()}=={
        v for key,r in evidence.items() for v in (key,r["tiff"],r["source_data"])}
    return evidence


def _approve_release(c,project,project_id,items,*,name="paper"):
    suffix="" if name=="paper" else " "+name
    state,output=c.folder/("External reviewed handoff"+suffix),c.folder/("Selected exact handoff"+suffix)
    spec={"version":1,"mode":"review","title":"Controlled native output",
          "project_file":str(project),"expected_project_id":project_id,"out":str(output),"items":items}
    before=_snapshot(project)
    pending=c(name+"_review","task","paper","start","--request",wire(c.folder,name+"-request",spec),
              "--paper-dir",state)
    assert pending["status"]=="needs_review" and not output.exists()
    approved=c(name+"_approve","task","paper","approve",state,"--review-id",pending["review_id"])
    assert approved["status"]=="complete" and _snapshot(project)==before
    return output


def _draw(c, input_):
    target,state=c.folder/"Measured native figures.sciplot",c.folder/"Exact authoring review"
    f=input_["measured"]
    pending=c("draw_source_plan","task","group","start","--group-dir",state,
              "--request",wire(c.folder,"author-request",intake_request(f,target)))
    answers=_responses(f,pending)
    assert not target.exists()
    reviewed=c("draw_native_review","task","group","resume",state,"--responses",
               wire(c.folder,"data-answers",answers))
    assert reviewed["status"]=="needs_review" and not target.exists()
    saved=c("draw_approve","task","group","resume",state,"--review",
            wire(c.folder,"approve-native",{"review_id":reviewed["review_id"],"action":"approve"}))
    assert saved["status"]=="complete" and target.is_file()
    rendered=reviewed["previews"]
    # The user's clock ends at the actual committed project, not a speculative
    # optional journal handoff; detailed source-data verification follows.
    end=perf_counter()
    c.user_phase_keys = set(c.phases)
    c.host_load_at_end=c.host_load_after
    assert [row["kind"] for row in rendered].count("page")==2 and len(rendered)==8
    exact={r["label"]:_pdf_proof(Path(r["path"])) for r in rendered}
    for r in rendered:
        assert file_sha256(Path(r["path"]))==r["sha256"]
    output=_approve_release(c,target,saved["result"]["project_id"],
        [_page_item(row["page_token"],row["page_id"]) for row in saved["result"]["pages"]])
    return end, {"preview_pdfs":exact,"delivery":_artifact_proof(output,independent_identities=True)}


def _edit(c,input_):
    target=c.folder/"Editable saved study.sciplot"
    # Local copies retain exact registered logical identity/current generation.
    copyfile(input_["archive"],target)
    c.started=perf_counter()
    cat=c("edit_catalog","project","catalog",target)
    item=next(r for r in cat["items"] if r["figure_id"]=="balance")
    old=c("edit_open","plot","open",target,"--figure",item["plot_id"],"--direct")
    layer,=(key for key,rules in old["edit_targets"].items() if "series.display_label" in rules["properties"])
    request={"mode":"plan","plot_id":item["plot_id"],"base_revision":old["revision"],
             "expected_project_id":cat["project_id"],"expected_revision":old["revision_token"],
             "idempotency_key":"controlled-native-reviewed-local-style","edits":[
                 {"target_id":"axis:x","property":"axis.label","value":"Elapsed processing time (s)"},
                 {"target_id":layer,"property":"series.display_label","value":"Measured pressure balance"},
                 {"target_id":layer,"property":"style.line.color","value":"#275577"}]}
    before=_snapshot(target)
    preview=c("edit_native_review","plot","intent",target,
              "--request",wire(c.folder,"edit-request",request),"--direct")
    assert preview["status"]=="needs_review" and preview["before_preview"]["sha256"]!=preview["preview"]["sha256"]
    assert _snapshot(target)==before
    saved=c("edit_approve","plot","intent",target,
            "--request",wire(c.folder,"edit-approve-request",preview["apply_request"]),"--direct")
    exact=saved["revision_token"]
    assert exact["revision"]==old["revision"]+1 and exact["scientific_hash"]==old["revision_token"]["scientific_hash"]
    output=_approve_release(c,target,cat["project_id"],[_figure_item(exact,"Current_measured")])
    end=perf_counter()
    c.user_phase_keys=set(c.phases)
    c.host_load_at_end=c.host_load_after
    result=_artifact_proof(output)
    assert any("Elapsed processing time" in item["pdf"]["text"]
               for name,item in result.items() if "Current_measured" in name)
    history=_approve_release(c,target,cat["project_id"],[
        _figure_item(old["revision_token"],"Historical_measured",policy="exact")],name="compare_exact_history")
    old_proof=_artifact_proof(history)
    assert all("Elapsed processing time" not in item["pdf"]["text"] for item in old_proof.values())
    from PIL import Image
    visual={}
    for key in ("before_preview","preview"):
        exact_image=preview[key]
        image=b64decode(exact_image["base64"],validate=True)
        assert exact_image["mime_type"]=="image/png" and hashlib.sha256(image).hexdigest()==exact_image["sha256"]
        with Image.open(BytesIO(image)) as native:
            visual[key]=(native.size,hashlib.sha256(native.convert("RGBA").tobytes()).hexdigest())
    return end,{"current":result,"historical":old_proof,"before_after_native":visual}


def _paper(c,input_):
    target=input_["archive"]
    pages=[c(f"paper_pin_{name}","compose","archive-inspect",target,"--page",name)["page_token"]
           for name in _STUDY_LAYOUTS]
    output=_approve_release(c,target,pages[0]["project_id"],
                            [_page_item(page,page["page_id"],policy="exact" if page["page_id"].startswith("b-") else "current")
                             for page in pages])
    end=perf_counter()
    return end,_artifact_proof(output)


def _legacy(c,input_):
    target=input_["archive"]
    cat=c("legacy_catalog","project","catalog",target)
    item=next(r for r in cat["items"] if r["figure_id"]=="cooling")
    figure=c("legacy_open","plot","open",target,"--figure",item["plot_id"],"--direct")
    output=c.folder/"Legacy standalone delivery"
    c("legacy_native_export","plot","export",target,"--plot-id",item["plot_id"],"--revision",figure["revision"],
      "--project-id",cat["project_id"],"--revision-token",wire(c.folder,"legacy-revision",figure["revision_token"]),
      "--output-dir",output,"--direct","--tiff","--source-data","--saved-revision")
    editable=c.folder/"Legacy independently editable VSZ"
    c("legacy_editable_vsz","plot","export",target,"--plot-id",item["plot_id"],"--revision",figure["revision"],
      "--project-id",cat["project_id"],"--revision-token",wire(c.folder,"legacy-vsz-revision",figure["revision_token"]),
      "--output-dir",editable,"--direct","--editable-vsz")
    end=perf_counter()
    vsz,=editable.glob("*.vsz")
    program=vsz.read_bytes().splitlines()
    assert program[0].startswith(b"# Veusz saved document")
    durable_program=b"\n".join(line for line in program if not line.startswith(b"# Saved at "))
    assert (b"ImportString(" in durable_program or b"SetData(" in durable_program) and b"Add(" in durable_program
    return end,{"paper":_artifact_proof(output),"editable_vsz_name":vsz.name,
                "editable_vsz_program_sha256":hashlib.sha256(durable_program).hexdigest()}


def _trial(runtime,folder,mode,input_):
    folder.mkdir()
    c=Cold(runtime,folder)
    end,evidence={"draw":_draw,"edit":_edit,"paper":_paper,"legacy":_legacy}[mode](c,input_)
    assert all(_snapshot(path)==frozen for path,frozen in input_["originals"].items())
    # The verification-only fresh output reads after the wall clock are real,
    # but are never claimed as a speed reduction or included on just one side.
    wall=end-c.started
    timed=getattr(c,"user_phase_keys",set(c.phases))
    proof={"actual_user_wait_s":wall,
           "subprocess_phase_times_s":{k:v for k,v in c.phases.items() if k in timed},
           "validation_only_subprocess_phase_times_s":{k:v for k,v in c.phases.items() if k not in timed},
           "host_load_average_1_5_15":[c.host_load_before,c.host_load_at_end if hasattr(c,"host_load_at_end") else c.host_load_after],
           "outcome":evidence}
    (folder/"measured-proof.json").write_text(json.dumps(proof,ensure_ascii=False),encoding="utf-8")
    return proof


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("base",type=Path)
    parser.add_argument("candidate",type=Path)
    parser.add_argument("--small-archive",type=Path,required=True)
    parser.add_argument("--large-archive",type=Path,required=True)
    parser.add_argument("--pairs",type=int,default=5)
    parser.add_argument("--mode",choices=_MODES,action="append")
    parser.add_argument("--scale",choices=(2,8),type=int,action="append")
    args=parser.parse_args()
    root=args.root.resolve()
    root.mkdir()
    sides={s:p.resolve(strict=True) for s,p in {"A":args.base,"B":args.candidate}.items()}
    measurements={}
    for scale in (args.scale or (2,8)):
        originals=root/f"immutable-originals-{scale}"
        originals.mkdir()
        f=measured_fixture(originals,scale)
        archive=(args.small_archive if scale==2 else args.large_archive).resolve(strict=True)
        input_={"measured":f,"archive":archive,"originals":{p:_snapshot(p) for p in (*f["originals"],archive)}}
        for mode in (args.mode or _MODES):
            key=f"{mode}-{scale}"
            times={s:[] for s in sides}
            for turn in range(args.pairs):
                controls={}
                for side in ("AB" if turn%2==0 else "BA"):
                    proof=_trial(sides[side],root/f"{key}-{turn}-{side}",mode,input_)
                    elapsed=proof["actual_user_wait_s"]
                    controls[side]=proof["outcome"]
                    times[side].append(elapsed)
                    print(key,turn,side,round(elapsed,3),flush=True)
                assert controls["A"]==controls["B"],(key,turn,"different complete physical output evidence")
            centers={s:median(v) for s,v in times.items()}
            ratio=centers["B"]/centers["A"]
            summary={"runs_s":times,"medians_s":centers,"relative_decrease_pct":100*(1-ratio)}
            measurements[key]=summary
            print(key,json.dumps(summary),flush=True)
            (root/"partial-measurements.json").write_text(json.dumps(measurements,indent=2),encoding="utf-8")
    relevant=[row["medians_s"]["B"]/row["medians_s"]["A"] for k,row in measurements.items()
              if not k.startswith("legacy")]
    complete=args.pairs>=5 and len(relevant)==6
    pass_primary=len(relevant)==6 and all(x<=.85 for x in relevant)
    gain=100*(1-geometric_mean(relevant)) if relevant else None
    legacy=[row["relative_decrease_pct"] for k,row in measurements.items() if k.startswith("legacy")]
    pass_legacy=len(legacy)==2 and all(p>=-5 for p in legacy)
    docket={"measured_cells":measurements,"complete_six_cell_gate":complete,
            "all_primary_individually_pass":pass_primary,"geometric_decrease_pct":gain,
            "legacy_no_more_than_five_pct_regression":pass_legacy,
            "quantitative_gate_pass":bool(complete and pass_primary and gain>=25 and pass_legacy)}
    (root/"summary.json").write_text(json.dumps(docket,indent=2),encoding="utf-8")
    print(json.dumps(docket),flush=True)


if __name__=="__main__":
    main()
