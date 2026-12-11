"""Previously issued exact scientific choices survive directory moves before review."""

from copy import deepcopy
from csv import DictReader
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from PIL import Image
import pymupdf
import pytest

from test_reviewed_paper_intake_native import _cli, intake_request, measured_fixture, staged_review, wire


FORMATS = ["pdf", "tiff_300", "source_data"]
_LAYOUT_METRICS = ("page_cell_mm", "page_content_mm", "page_label_mm")


def _archive_hash(path):
    return sha256(path.read_bytes()).hexdigest(), path.stat().st_ino


def build_cases(root, scale):
    data = measured_fixture(root, scale)
    target = root / "Exact paper.sciplot"
    intake = root / "Native intake"
    review, *_ = staged_review(data, intake_request(data, target), intake)
    receipt = _cli("task", "group", "resume", intake, "--review",
                   wire(root, "intake-approve", {"review_id": review["review_id"], "action": "approve"}))["result"]
    for src in data["originals"]:
        src.unlink()

    def page(page_id):
        return _cli("compose", "archive-inspect", target, "--page", page_id)
    def item(pin, label, panel_id=None):
        return {"kind":"page" if panel_id is None else "panel", "policy":"current",
                "label":label, "expected_page":pin, "formats":FORMATS,
                **({"panel_id":panel_id} if panel_id is not None else {})}
    def draft(title, items):
        return {"mode":"review", "version":1, "title":title, "project_file":str(target),
                "expected_project_id":receipt["project_id"], "out":str(root/title), "items":items}
    def issue(alias, request):
        checkpoint = root/(alias+" approval record")
        stage = _cli("task", "paper", "start", "--request", wire(root, alias, request),
                     "--paper-dir", checkpoint)
        accepted = _cli("task", "paper", "approve", checkpoint, "--review-id", stage["review_id"])
        assert accepted["status"] == "complete"
        original_dir = Path(accepted["result"]["path"])
        physical = root/(alias+" moved issue")/"Filed delivery"
        physical.parent.mkdir()
        original_dir.rename(physical)
        return {"paper_dir":str(checkpoint), "review_id":stage["review_id"], "delivery_dir":str(physical)}, accepted["result"]["items"]

    main, si = page("main"), page("si")
    panel_id = next(p["id"] for p in si["panels"] if "strength" in p["id"])
    measure0 = item(si["page_token"], "Same_result", panel_id)
    main0 = item(main["page_token"], "Cover")
    ref_a, prior_a = issue("one", draft("First physical issue", [
        measure0, main0, item(main["page_token"], "Unselected_previous_certificate", main["panels"][0]["id"])]))
    # This change creates a genuinely different physical binding for same page, panel and
    # label. All originals are already unavailable.
    _cli("compose", "archive-apply", target, "--page", "si", "--expected-revision", si["revision"],
         "--operations", json.dumps([{"op":"set_page", "width_mm":265, "height_mm":si["layout"]["height_mm"]}]))
    si_current = page("si")
    measure1 = item(si_current["page_token"], "Same_result", panel_id)
    ref_b, prior_b = issue("two", draft("Second physical issue", [measure1, item(si_current["page_token"], "Same_layout")]))
    origins = {"one":ref_a, "two":ref_b}
    lots = {"one":prior_a, "two":prior_b}
    if scale == 8:
        ref_c, prior_c = issue("three", draft("Third independent issue", [
            item(si_current["page_token"], "Same_result", si_current["panels"][-1]["id"])]))
        origins["three"], lots["three"] = ref_c, prior_c

    def reuse(source, alias, *, label, policy="current"):
        return {**source, "label":label, "policy":policy,
                "reuse_from":{"issue_id":alias, "page_id":source["expected_page"]["page_id"],
                              "prior_label":source["label"],
                              **({"panel_id":source["panel_id"]} if "panel_id" in source else {})}}
    items = [
        reuse(measure0, "one", label="Old_occurrence", policy="exact"),
        reuse(measure1, "two", label="Current_occurrence"),
        reuse(main0 | {"expected_page":page("main")["page_token"]}, "one", label="Carry_whole_Main"),
        item(page("main")["page_token"], "Fresh_current_Main", main["panels"][1]["id"]),
        reuse(item(si_current["page_token"], "Same_layout"), "two", label="Carry_whole_SI")]
    if scale == 8:
        items.append(reuse(item(si_current["page_token"], "Same_result", si_current["panels"][-1]["id"]),
                           "three", label="Independent_scalar_occurrence"))
    request = {**draft("Reviewed mixed successor", items), "reuse_issues":origins}
    for old in lots.values():
        assert not any(Path(file["path"]).exists() for it in old for file in it["exports"])
    dropped = Path(ref_a["delivery_dir"])/prior_a[-1]["exports"][0]["relative_path"]
    dropped.unlink()
    assert not dropped.exists()
    expected = {it["label"]:next(p for p in lots[it["reuse_from"]["issue_id"]]
                                if p["label"]==it["reuse_from"]["prior_label"])
                for it in items if "reuse_from" in it}
    return data, target, request, expected, lots


@pytest.mark.comprehensive
@pytest.mark.parametrize("scale", [2,8])
def test_two_or_three_moved_issues_make_one_reviewed_native_successor(scale,tmp_path,monkeypatch,capsys):
    from sciplot_core.cli import main
    from sciplot_core import task_paper_archive_evidence

    build_start = monotonic()
    data, archive, request, expected, lots = build_cases(tmp_path,scale)
    estimate = monotonic()-build_start
    out = Path(request["out"])
    checkpoint = tmp_path/"Successor approval record"
    before = _archive_hash(archive)
    picked = []
    fresh = task_paper_archive_evidence.stage_fresh_portfolio
    def observe_fresh(stage, selected, dest, session, **kwargs):
        picked.extend(row[2]["label"] for row in selected)
        return fresh(stage, selected, dest, session, **kwargs)
    monkeypatch.setattr(task_paper_archive_evidence, "stage_fresh_portfolio", observe_fresh)

    original_roots = {alias:Path(v["delivery_dir"]) for alias,v in request["reuse_issues"].items()}
    def inventories():
        return {alias:{p.name:_archive_hash(p) for p in folder.iterdir()}
                for alias,folder in original_roots.items()}

    def start(req, code=0):
        path=wire(tmp_path,"successor-request",req)
        assert main(["task","paper","start","--paper-dir",str(checkpoint),"--request",str(path),"--json"])==code
        return json.loads(capsys.readouterr().out)

    # Same human label does not allow a current item to borrow the old other lot.
    changed=deepcopy(request)
    changed["items"][1]["reuse_from"]["issue_id"]="one"
    assert start(changed,1)["reason_code"]=="paper_prior_issue_page_mismatch"
    stale=deepcopy(request)
    stale["items"][0]["policy"]="current"
    assert start(stale,1)["reason_code"] in {"assembly_revision_conflict","paper_selection_changed"}
    # Wrong folder with same basename has different physical witness.
    bad=deepcopy(request)
    wrong=tmp_path/"Wrong root"/"Filed delivery"
    wrong.mkdir(parents=True)
    bad["reuse_issues"]["one"]["delivery_dir"]=str(wrong)
    assert start(bad,1)["reason_code"]=="paper_prior_issue_artifacts"
    # Changing a selected file, unlike the unrelated missing file, must block at
    # old custody; copy or basename cannot substitute another exact artifact.
    original=original_roots["two"]/lots["two"][0]["exports"][0]["relative_path"]
    design=original.read_bytes()
    original.write_bytes(design+b"not the issued bytes")
    assert start(request,1)["reason_code"]=="paper_prior_issue_artifacts"
    original.write_bytes(design)
    assert not picked and not out.exists() and not checkpoint.exists()
    snapshot=inventories()
    start_time=monotonic()
    review=start(request)
    review_seconds=monotonic()-start_time
    assert review["status"]=="needs_review" and not out.exists()
    assert picked==["Fresh_current_Main"]
    assert inventories()==snapshot and _archive_hash(archive)==before

    # App may close and old providers may move again before approval.
    hidden={alias:folder.rename(folder.parent/"Unavailable after review") for alias,folder in original_roots.items()}
    archive=archive.rename(tmp_path/"New archive location.sciplot")
    first=_cli("task","paper","approve",checkpoint,"--review-id",review["review_id"],"--project-file",archive)
    second=_cli("task","paper","approve",checkpoint,"--review-id",review["review_id"],"--project-file",archive)
    assert first["status"]=="complete" and second["result"]==first["result"]
    assert _archive_hash(archive)==before
    assert {a:{p.name:_archive_hash(p) for p in f.iterdir()} for a,f in hidden.items()} == snapshot
    resolved={it["label"]:it for it in first["result"]["items"]}
    assert len(resolved)==(5 if scale==2 else 6) and len(list(out.iterdir()))==3*len(resolved)
    for label, prior in expected.items():
        item=resolved[label]
        ref=item["artifact_origin"]
        assert ref["prior_label"]==prior["label"] and ref["review_id"]==request["reuse_issues"][ref["issue_id"]]["review_id"]
        assert set(p["format"] for p in item["exports"])==set(FORMATS)
        for actual in item["exports"]:
            old=next(f for f in prior["exports"] if f["format"]==actual["format"])
            previously=hidden[ref["issue_id"]]/old["relative_path"]
            final=Path(actual["path"])
            assert final.read_bytes()==previously.read_bytes()
            assert final.stat().st_nlink==1 and final.stat().st_ino!=previously.stat().st_ino
            assert _archive_hash(final)[0]==actual["sha256"]==old["sha256"]
        if "panel_occurrence" in item:
            for metric in _LAYOUT_METRICS:
                assert item["panel_occurrence"][metric]==prior["panel_occurrence"][metric]

    old, current = (resolved[it] for it in ("Old_occurrence","Current_occurrence"))
    assert old["artifact_origin"]["prior_label"]==current["artifact_origin"]["prior_label"]
    assert old["panel_id"]==current["panel_id"] and old["expected_page"]["revision"]<current["expected_page"]["revision"]
    assert old["panel_occurrence"]["page_content_mm"][2]!=current["panel_occurrence"]["page_content_mm"][2]
    def export(item,fmt):
        return next(Path(f["path"]) for f in item["exports"] if f["format"]==fmt)
    for placed in (old,current):
        with pymupdf.open(export(placed,"pdf")) as pdf:
            assert len(pdf)==1 and pdf[0].get_text().strip()
        with Image.open(export(placed,"tiff_300")) as img:
            assert img.info["dpi"]==pytest.approx((300,300))
        with export(placed,"source_data").open() as file:
            rows=list(DictReader(file))
        assert len(rows)==placed["data_rows"] and {r["panel_id"] for r in rows}=={placed["panel_id"]}
        assert {r["pdf_sha256"] for r in rows}=={placed["pdf_sha256"]}
        assert rows and any(r["row_0"] for r in rows if "row_0" in r)
    print("Prior acquisition/issue preparation:", estimate, "one adopted review:", review_seconds, "scale:", data["samples"])
