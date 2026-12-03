"""Two experimental checkpoints and real saved layout turnover in one archive."""
import json

import pytest
from PIL import Image
from openpyxl import load_workbook

from sciplot_core.foundation.file_hashing import file_sha256
from test_archive_historical_page_publication import _triplet
from test_experiment_checkpoint_paper import checkpoint_request, make_checkpoint_paper


def prepare_portfolio_study(root, samples, capsys, *, exhibit_baselines=False):
    prepared = make_checkpoint_paper(root, samples, capsys)
    archive, ids, cli, wire, _, fix, retest, fresh, new_frequency, *_ = prepared
    request = checkpoint_request(prepared)
    pid = request["expected_project_id"]

    def compose(name, revision, operations):
        return cli("compose","archive-apply",archive,"--page",name,"--expected-revision",revision,
                   "--operations",json.dumps(operations))

    def advance(request):
        def submit(payload):
            return cli("plot","replace-series-source",archive,"--request",wire(payload),"--direct")
        before = file_sha256(archive)
        reviewed = submit(request)
        assert file_sha256(archive) == before
        return submit(reviewed["apply_request"])

    def capture_page(name, stem):
        info = cli("compose","archive-inspect",archive,"--page",name)
        dest = root/stem
        receipt = cli("compose","archive-export-source-data",archive,"--page",name,"--expected-revision",info["revision"],
                      "--out",dest,"--project-id",pid,"--formats","pdf,tiff_300,source_data")
        return {"layout":info,"files":receipt,"observed":_triplet(receipt)}

    a = advance(request)
    assert len(a["modified"]) == 6 and len(a["created"]) == 2
    img = root/"clipped-art.png"
    image = Image.new("RGB",(48,36),(13,112,160))
    image.paste((225,42,63),(12,8,39,26))
    image.save(img)
    art_sha = file_sha256(img)
    a_main = compose("main",0,[
        *[{"op":"rebind_figure","id":key,"expected_plot_revision":1} for key in ("RunsB","Repeat","Retest","DMA")],
        {"op":"add_asset","id":"cropped-art","row":1,"column":1,
         "source":{"kind":"archive_asset_import","binding":{"path":str(img),"expected_sha256":art_sha}}},
        {"op":"set_crop","id":"cropped-art","crop":[.25,.125,.875,.75]}])
    a_si = compose("si",0,[{"op":"rebind_figure","id":key,"expected_plot_revision":1} for key in ("RunsC","IR")])
    assert a_main["revision"] == a_si["revision"] == 1
    old_main = capture_page("main","actual-prior-main")
    old_si = capture_page("si","actual-prior-si")
    control = capture_page("control","unselected-control")
    old_exhibit = cli("plot","open",archive,"--figure",ids["RunsB"],"--direct")["revision_token"]
    a_version = cli("project","catalog",archive)["generation"]
    def capture_exhibit(token, name):
        return cli("task","paper","start","--request",wire({
            "version":1,"title":name,"project_file":str(archive),"expected_project_id":pid,
            "out":str(root/name),"items":[{"plot_id":token["plot_id"],"expected_revision":token,
            "label":"RunsB","formats":["pdf","tiff_300","source_data"]}]}),
            "--paper-dir",root/(name+"-state"))

    old_exhibit_files = capture_exhibit(old_exhibit,"actual-prior-figure") if exhibit_baselines else None

    second_book = root/"second-corrected.xlsx"
    updated = load_workbook(fix)
    updated["Runs"]["B3"] = 34
    updated["Runs"]["C3"] = 47
    updated.save(second_book)
    updated.close()
    second_retest = root/"strength-second-retake.csv"
    second_retest.write_text("Sample,Strength (MPa)\n01,109\n1,20\n01,115\n1,\n1,24\n", encoding="utf-8")
    source_catalog = cli("project","sources",archive)
    own, = [entry for entry in source_catalog["sources"] if entry["sha256"]==file_sha256(fix)]
    b = advance({**request,"expected_generation":source_catalog["generation"],"idempotency_key":"Second checkpoint",
        "operations":[{"kind":"workbook_correction","shared_source":{k:own[k] for k in ("source_id","sha256")},
                       "source":str(second_book)},
                      {"kind":"scoped_retest","plot_id":ids["Retest"],"base_revision":1,
                       "replace_samples":["01"],"source":str(second_retest)}]})
    advanced = {item["plot_id"] for item in b["modified"]}
    assert {ids[key] for key in ("RunsB","RunsC","Retest")} <= advanced
    changed = {item["plot_id"]:item["revision"] for item in b["modified"]}
    assert compose("main",1,[
        {"op":"remove_panel","id":"cropped-art"},
        {"op":"set_page","width_mm":260,"height_mm":170},
        {"op":"add_figure","id":"new-strength","plot_id":a["created"][0]["plot_id"],"row":1,"column":1},
        *[{"op":"rebind_figure","id":key,"expected_plot_revision":changed[ids[key]]}
          for key in ("RunsB","Repeat","Retest","DMA") if ids[key] in changed]])["revision"] == 2
    assert compose("si",1,[
        {"op":"set_page","width_mm":241,"height_mm":175},
        {"op":"add_figure","id":"new-frequency","plot_id":a["created"][1]["plot_id"],"row":1,"column":2},
        *[{"op":"rebind_figure","id":key,"expected_plot_revision":changed[ids[key]]}
          for key in ("RunsC","IR") if ids[key] in changed]])["revision"] == 2
    newer_main = capture_page("main","actual-current-main")
    newer_si = capture_page("si","actual-current-si")
    new_exhibit = cli("plot","open",archive,"--figure",ids["RunsB"],"--direct")["revision_token"]
    new_exhibit_files = capture_exhibit(new_exhibit,"actual-current-figure") if exhibit_baselines else None
    assert old_exhibit["plot_id"] == new_exhibit["plot_id"] and old_exhibit != new_exhibit
    assert old_main["observed"][1][0] != newer_main["observed"][1][0]
    assert old_main["observed"][1][3] and not newer_main["observed"][1][3]
    assert art_sha in json.dumps(old_main["observed"][0]) and art_sha not in json.dumps(newer_main["observed"][0])
    for branch in (fix,retest,fresh,new_frequency,img,second_book,second_retest):
        branch.unlink()
    archive = archive.rename(root/"submission-study-offline.sciplot")
    return {"archive":archive,"cli":cli,"wire":wire,"pid":pid,"submission_generation":a_version,
            "prior_main":old_main,"prior_si":old_si,"new_main":newer_main,"new_si":newer_si,"control":control,
            "prior_exhibit":old_exhibit,"new_exhibit":new_exhibit,"old_art_sha256":art_sha,
            "old_exhibit_files":old_exhibit_files,"new_exhibit_files":new_exhibit_files}


@pytest.mark.comprehensive
def test_two_real_checkpoints_record_prior_and_current_submission(tmp_path, capsys):
    prepare_portfolio_study(tmp_path,2,capsys)


def portfolio_request(study, output):
    """Five distinct native views, including two revisions of one exhibit."""
    formats = ["pdf", "tiff_300", "source_data"]
    layouts = (("new_main","Main_revised","current"),("new_si","SI_revised","current"),
               ("prior_main","Main_submitted","exact"))
    items = [{"kind":"page","policy":policy,"label":label,
              "expected_page":study[key]["layout"]["page_token"],"formats":formats}
             for key,label,policy in layouts]
    items += [{"kind":"figure","policy":policy,"label":label,"plot_id":study[key]["plot_id"],
               "expected_revision":study[key],"formats":formats}
              for key,label,policy in (("prior_exhibit","Exhibit_submitted","exact"),
                                       ("new_exhibit","Exhibit_revised","current"))]
    return {"version":1,"mode":"review","title":"One reply to reviewers",
            "project_file":str(study["archive"]),"expected_project_id":study["pid"],"out":str(output),"items":items}


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples",[2,8])
def test_review_once_publish_retained_and_current_layouts(tmp_path, samples, capsys, monkeypatch):
    from time import monotonic
    from sciplot_core import task_paper_archive
    from sciplot_core.project_lifecycle.project_file import ProjectFileSession

    study = prepare_portfolio_study(tmp_path,samples,capsys,exhibit_baselines=True)
    archive, cli, wire = (study[key] for key in ("archive","cli","wire"))
    state = tmp_path/"paper-state"
    output = tmp_path/"Final response"
    request = portfolio_request(study,output)
    before = file_sha256(archive)
    renders, saves = [], []
    native_page, native_figure = task_paper_archive.prepare_saved_page, task_paper_archive._stage_figure
    archive_save = ProjectFileSession.save

    def page(*args, **kwargs):
        renders.append("page")
        return native_page(*args, **kwargs)

    def figure(*args, **kwargs):
        renders.append("figure")
        return native_figure(*args, **kwargs)

    def save(session, **kwargs):
        saves.append(session.path)
        return archive_save(session, **kwargs)

    monkeypatch.setattr(task_paper_archive, "prepare_saved_page", page)
    monkeypatch.setattr(task_paper_archive, "_stage_figure", figure)
    monkeypatch.setattr(ProjectFileSession, "save", save)
    started = monotonic()
    reviewed = cli("task","paper","start","--request",wire(request),"--paper-dir",state)
    review_s = monotonic()-started
    assert reviewed["status"] == "needs_review" and len(reviewed["items"]) == 5
    assert not output.exists() and file_sha256(archive) == before
    assert renders == ["page","page","page","figure","figure"] and not saves
    started = monotonic()
    approved = cli("task","paper","approve",state,"--review-id",reviewed["review_id"])
    approval_s = monotonic()-started
    assert file_sha256(archive) == before and output.is_dir(), approved
    files = [p for p in output.rglob("*") if p.is_file()]
    assert len(files) == 15
    assert sum(p.suffix == ".pdf" for p in files) == 5
    expected = {
        "Main_revised": study["new_main"]["files"],
        "SI_revised": study["new_si"]["files"],
        "Main_submitted": study["prior_main"]["files"],
    }
    def norm(value):
        return "".join(c for c in value.lower() if c.isalnum())
    for label, base in expected.items():
        refs = [p for p in files if norm(label) in norm(str(p.relative_to(output)))]
        assert len(refs) == 3
        by_type = {p.suffix:p for p in refs}
        result = {**base,"pdf":by_type[".pdf"],"source_data":by_type[".csv"],"tiff":by_type[".tiff"],
                  "pdf_sha256":file_sha256(by_type[".pdf"]),
                  "tiff_source_pdf_sha256":file_sha256(by_type[".pdf"]),
                  "source_data_sha256":file_sha256(by_type[".csv"])}
        rows, draw = _triplet(result)
        baseline_rows, baseline_draw = _triplet(base)
        def normalize(rows):
            return [{k:v for k,v in row.items() if k!="pdf_sha256"} for row in rows]
        assert draw == baseline_draw and normalize(rows) == normalize(baseline_rows)
        with Image.open(by_type[".tiff"]) as actual, Image.open(base["tiff"]) as original:
            assert actual.tobytes() == original.tobytes()
    import csv
    import pymupdf

    def pdf_scene(path):
        with pymupdf.open(path) as document:
            page, = document
            return page.rect, page.get_drawings(), page.get_text()

    def source_rows(path):
        with path.open(newline="", encoding="utf-8") as stream:
            return [{k:v for k,v in row.items() if k!="pdf_sha256"} for row in csv.DictReader(stream)]

    for label, previous in (("Exhibit_submitted","actual-prior-figure"),
                            ("Exhibit_revised","actual-current-figure")):
        refs = [p for p in files if norm(label) in norm(str(p.relative_to(output)))]
        assert len(refs) == 3
        for artifact in refs:
            baseline, = (tmp_path/previous).glob("*"+artifact.suffix)
            if artifact.suffix == ".csv":
                assert source_rows(artifact) == source_rows(baseline)
            elif artifact.suffix == ".pdf":
                assert pdf_scene(artifact) == pdf_scene(baseline)
            else:
                with Image.open(artifact) as actual, Image.open(baseline) as original:
                    assert actual.info["dpi"] == original.info["dpi"] == (300.,300.)
                    assert (actual.size, actual.tobytes()) == (original.size, original.tobytes())
    digest = {p.relative_to(output):file_sha256(p) for p in files}
    archive = archive.rename(tmp_path/"relocated-after-publication.sciplot")
    started = monotonic()
    replay = cli("task","paper","approve",state,"--review-id",reviewed["review_id"],
                 "--project-file",archive)
    lookup_s = monotonic()-started
    assert replay["review_id"] == reviewed["review_id"] and digest == {
        p.relative_to(output):file_sha256(p) for p in output.rglob("*") if p.is_file()}
    assert file_sha256(archive) == before and not saves
    assert renders == ["page","page","page","figure","figure"]
    with capsys.disabled():
        print(f"R04 cohort {samples}: native review {review_s:.3f}s, adoption {approval_s:.3f}s, lookup {lookup_s:.3f}s")
