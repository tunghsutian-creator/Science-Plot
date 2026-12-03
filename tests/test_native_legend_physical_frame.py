"""Physically audit the complete authored native legend, not a heuristic preview."""

import csv
import re

import pytest

from sciplot_core.foundation.file_hashing import file_sha256
from test_reviewed_paper_intake_native import wire
from test_task_ordinary_categorical_native import _cli


@pytest.mark.comprehensive
def test_full_eight_entry_legend_can_publish_without_shortening_and_remains_physically_bounded(tmp_path):
    import pymupdf

    target = tmp_path / "Original eight measured series.sciplot"
    sources, labels = [], [f"Measured {n:02d}" for n in range(1, 9)]
    rows = [(15, .2), (25, .35), (31, .3)]
    rows += [(38+k*.015, .5+k*.005) for k in range(64)]
    rows += [(38.30,.6),(45,.78),(46.4,.78),(53,None),(71,.4),(87,1.22),(91,None),(94,1.08)]
    for i,label in enumerate(labels):
        source = tmp_path / f"Trace-{i+1}.csv"
        with source.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerows([("Temperature", "Heat Flow"), ("C", "W/g"), (label, label)])
            writer.writerows((x+i*.08, None if y is None else y+i*.2) for x,y in rows)
        sources += ["--source", source]
    intent = {"rule_id": "ordinary_xy", "x": {"quantity":"temperature", "direction":"descending"},
              "y": {"quantity":"heat_flow"}}
    task = tmp_path / "Scientific authorship"
    created = _cli("task", "create", *sources, "--intent", wire(tmp_path,"intent",intent), "--full",
                   "--task-dir", task, "--project-file", target)
    if created["status"] == "needs_input":
        created = _cli("task", "resume", task, "--full", "--response", wire(tmp_path,"accept",{
            "confirm_plan": True, "expected_question_id": created["question"]["question_id"]}))
    assert created["status"] == "complete"
    plot, pid = [created["result"][k] for k in ("plot_id", "project_id")]
    before = _cli("plot", "open", target, "--figure", plot, "--direct")
    legend = before["edit_targets"]["guide:legend"]["legend"]
    assert legend["columns"] == 1 and legend["location"] == "inside-best"
    assert [row["label"] for row in legend["layers"] if row["visible"]] == labels

    def add(name, width, height):
        ops = [{"op":"create_page","name":name,"rows":1,"columns":1,"width_mm":width,"height_mm":height},
               {"op":"add_figure","id":"traces","row":0,"column":0,"plot_id":plot}]
        return _cli("compose","archive-apply",target,"--page",name,
                    "--operations","@"+str(wire(tmp_path, name+"-ops", ops)))

    def pin(name):
        return _cli("compose", "archive-inspect", target, "--page", name)["page_token"]

    def stage(name, selection, success=True):
        out, state = tmp_path / f"{name}-artifacts", tmp_path / f"{name}-paper"
        req = {"version":1,"mode":"review","title":name,"project_file":str(target),
               "expected_project_id":pid,"out":str(out),"items":[
                  {"kind":"page","label":key,"policy":"current","expected_page":token,
                   "formats":["pdf","tiff_300","source_data"]} for key,token in selection]}
        existing = file_sha256(target)
        drafted = _cli("task","paper","start","--paper-dir", state,"--request",wire(tmp_path,name,req),success=success)
        assert not out.exists() and file_sha256(target)==existing
        return drafted, out, state

    add("wide",205,139)
    add("tight",110,48)
    draft, _, _ = stage("physical-overflow", [("Too-small",pin("tight"))], success=False)
    assert draft["status"] in ("blocked","failed") and not draft.get("apply_request")
    enlarge = [{"op":"set_page","width_mm":110,"height_mm":64}]
    changed = _cli("compose","archive-apply",target,"--page","tight","--expected-revision",0,
                   "--operations","@"+str(wire(tmp_path,"enlarge",enlarge)))
    assert changed["revision"]==1

    source_digests = {file_sha256(path) for path in sources[1::2]}
    for path in sources[1::2]:
        path.unlink()
    sealed = file_sha256(target)
    ready, out, path = stage("complete-legend", [("Wide",pin("wide")),("Repaired",pin("tight"))])
    assert ready["status"]=="needs_review"
    assert _cli("task","paper","approve",path,"--review-id",ready["review_id"])["status"]=="complete"
    assert file_sha256(target)==sealed
    after = _cli("plot","open",target,"--figure",plot,"--direct")
    assert after["revision_token"]==before["revision_token"]
    assert after["edit_targets"]["guide:legend"]==before["edit_targets"]["guide:legend"]

    artifacts = sorted(out.glob("*.pdf"))
    assert len(artifacts)==2
    raw = []
    for pdf in artifacts:
        with pymupdf.open(pdf) as document:
            page, = document
            assert page.get_drawings()
            spans = [span for block in page.get_text("dict")["blocks"] for line in block.get("lines",[])
                     for span in line["spans"] if re.fullmatch(r"Measured \d{2}", span["text"].strip())]
            assert [s["text"].strip() for s in spans]==labels
            assert all(page.rect.contains(pymupdf.Rect(s["bbox"])) for s in spans)
            assert len({round(s["bbox"][1], 2) for s in spans})==8
        with pdf.with_name(pdf.stem+"_Source Data.csv").open(newline="") as handle:
            observed = list(csv.DictReader(handle))
        assert {row["source_sha256"] for row in observed}==source_digests
        assert all(row["pdf_sha256"]==file_sha256(pdf) for row in observed)
        cols = ("source_sha256","sheet","row_0","column_0","raw_value","raw_unit","plotted_value","plotted_unit")
        raw.append(sorted(tuple(r[col] for col in cols) for r in observed))
    assert len(raw[0])==1200 and raw[0]==raw[1]
