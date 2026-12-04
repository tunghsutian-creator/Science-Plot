"""Independent, editable studies enter an existing offline manuscript in one transaction."""
import csv
import json
import subprocess
from pathlib import Path
from time import monotonic

from PIL import Image
import pymupdf
import pytest

from sciplot_core._paths import REPO_ROOT
from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from test_archive_historical_page_publication import _triplet


def _line_source(path, samples, offset, *, unit="N"):
    count = 31 if samples == 2 else 651
    with path.open("w", newline="") as sink:
        writer = csv.writer(sink)
        writer.writerow(("Time", "Force"))
        writer.writerow(("s", unit))
        writer.writerow(("01", "01"))
        writer.writerows((i / 10, offset + (i % 29)*.025) for i in range(count))
    return path


def _bar_source(path, samples):
    n = 4 if samples == 2 else 260
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Strength observations"
    sheet.append(("Sample", "Condition", "Strength (MPa)", "Internal note"))
    for i in range(samples):
        for j, condition in enumerate(("Dry", "Wet")):
            for k in range(n):
                sheet.append((f"{i+1:02}", condition, None if k == 2 else i+j+k*.5, "OMIT PRIVATE COLUMN"))
    hidden = book.create_sheet("Unselected sheet")
    hidden.append(("OMIT PRIVATE WORKSHEET",42191.75))
    hidden.sheet_state = "hidden"
    book.save(path)
    book.close()
    return n


def transfer_fixture(root, samples, capfd):
    warm_fixture = True
    def cli(*args):
        if warm_fixture:
            status = main([*map(str, args), "--json"])
            data = json.loads(capfd.readouterr().out)
            assert status == 0, json.dumps(data)
            return data
        result = subprocess.run([str(REPO_ROOT/"skill/scripts/sciplot"), *map(str, args), "--json"],
                                capture_output=True, text=True, timeout=240, check=False)
        data = json.loads(result.stdout)
        assert result.returncode == 0, json.dumps(data) + result.stderr
        return data

    def wire(payload):
        path = root/"request.json"
        path.write_text(json.dumps(payload))
        return path

    def plot(archive, pid):
        return cli("plot", "open", archive, "--figure", pid, "--direct")

    def catalog(archive):
        return cli("project", "catalog", archive)

    def compose(archive, name, operations, rev=None):
        previous = ["--expected-revision", rev] if rev is not None else []
        return cli("compose", "archive-apply", archive, "--page", name, *previous,
                   "--operations", json.dumps(operations))

    def panel(pid, identity="exhibit", column=0):
        return {"op":"add_figure","id":identity,"plot_id":pid,"row":0,"column":column}

    def grid(name="Main", width=170):
        return {"op":"create_page","name":name,"rows":1,"columns":2,"width_mm":width,"height_mm":100,
                "column_weights":[1.2,1.]}

    def line(archive, source, task):
        dest = (["--append-to",archive,"--expected-generation",catalog(archive)["generation"]]
                if archive.exists() else ["--project-file",archive])
        request = cli("task","create",source,"--task-dir",task,"--rule","ordinary_xy","--x","time","--y","force",*dest)
        if request["status"] == "needs_input":
            request = cli("task","resume",task,"--response",wire(
                {"expected_question_id":request["question"]["question_id"],"confirm_plan":True}))
        assert request["status"] == "complete", request
        return request["result"]["plot_id"]

    def revise(archive, pid, raw):
        old = plot(archive, pid)
        layer, = (key for key,value in old["edit_targets"].items() if value["kind"]=="layer")
        args = ["plot","replace-series-source",archive,raw,"--plot-id",pid,"--revision",0,
                "--expected-generation",old["generation"],"--x-column",0,"--y-column",1,
                "--layer-id",layer,"--direct"]
        proposal = cli(*args)["apply_request"]
        assert cli(*args,"--apply","--plan-id",proposal["plan_id"],"--source-sha256",proposal["source_sha256"])["revision"] == 1
        return plot(archive,pid)["revision_token"]

    def page(archive, name):
        return cli("compose","archive-inspect",archive,"--page",name)["page_token"]

    def page_export(archive, tok, output):
        snapshot = catalog(archive)
        return cli("compose","archive-export-source-data",archive,"--page",tok["page_id"],
                   "--expected-revision",tok["revision"],"--out",output,"--project-id",snapshot["project_id"],
                   "--expected-generation",snapshot["generation"],"--source-policy","exact_saved_bindings",
                   "--formats","pdf,tiff_300,source_data")

    def figure_export(archive, tok, output):
        return cli("plot","export",archive,"--plot-id",tok["plot_id"],"--revision",tok["revision"],
                   "--project-id",catalog(archive)["project_id"],"--revision-token",wire(tok),
                   "--output-dir",output,"--direct","--tiff","--source-data","--saved-revision")

    receiver, first, second = [root/label for label in ("Manuscript","Laboratory A","Laboratory B")]
    for folder in (receiver,first,second):
        folder.mkdir()
    original_receiver = _line_source(receiver/"original.csv",samples,2)
    original_first = _line_source(first/"original.csv",samples,7)
    original_second = second/"original.xlsx"
    repeats = _bar_source(original_second,samples)
    recv, a, b = (folder/"Study.sciplot" for folder in (receiver,first,second))
    r = line(recv,original_receiver,root/"build-recipient")
    ab = line(a,original_first,root/"build-donor-a")
    # Deliberate exact bytes across independent scientific sources.
    shared = second/"also-original.csv"
    shared.write_bytes(original_receiver.read_bytes())
    shared_id = line(b,shared,root/"build-donor-b-control")
    excluded = _line_source(first/"Do not copy.csv",samples,999.25)
    forbidden = line(a,excluded,root/"build-donor-a-excluded")
    group_bytes = file_sha256(original_second)
    original_workbook = original_second.read_bytes()
    group = cli("task","start","--task-dir",root/"build-donor-b",
                "--request",wire({"version":1,"action":"create","source":str(original_second),"append_to":str(b),
                "expected_generation":catalog(b)["generation"],"missing_values":"exclude","categorical":{
                    "source_sha256":group_bytes,"mode":"mean_sample_sd_n","sample_column":0,"condition_column":1,
                    "value_columns":[{"column_index":2}],"category_order":[f"{i+1:02}" for i in range(samples)],
                    "condition_order":["Dry","Wet"],"table_selection":{"sheet":"Strength observations","header_rows":[0],
                    "data_start_row":1,"data_end_row":1+samples*2*repeats}}}))["result"]["plot_id"]
    correction = _line_source(receiver/"corrected.csv",samples,3)
    r1 = revise(recv,r,correction)
    compose(recv,"main",[grid(),panel(r)])
    compose(recv,"si",[grid("SI"),panel(r,"retained")])
    art = first/"cropped.png"
    image = Image.new("RGB",(30,22),(19,59,73))
    image.paste((211,32,81),(9,5,25,18))
    image.save(art)
    art_sha, excluded_sha = file_sha256(art), file_sha256(excluded)
    compose(a,"main",[grid(),panel(ab),{"op":"add_asset","id":"crop","row":0,"column":1,
        "source":{"kind":"archive_asset_import","binding":{"path":str(art),"expected_sha256":art_sha}}},
        {"op":"set_crop","id":"crop","crop":[.125,.2,.85,.9]}])
    compose(a,"si",[grid("SI"),panel(forbidden)])
    historical_a = page(a,"main")
    old_baseline = page_export(a,historical_a,root/"native-reference-old-a")
    a0 = plot(a,ab)["revision_token"]
    corrected_a = _line_source(first/"Corrected.csv",samples,9)
    a1 = revise(a,ab,corrected_a)
    compose(a,"main",[{"op":"rebind_figure","id":"exhibit","expected_plot_revision":1},
                      {"op":"set_page","width_mm":180,"height_mm":100}],rev=0)
    compose(b,"main",[grid(),panel(group),panel(shared_id,"shared",1)])
    current_b, b0 = page(b,"main"), plot(b,group)["revision_token"]
    receiver_main,receiver_si = page(recv,"main"),page(recv,"si")
    b_baseline = page_export(b,current_b,root/"native-reference-b")
    receiver_baseline = page_export(recv,receiver_main,root/"receiver-control")
    figure_export(a,a1,root/"native-reference-new-a")
    rid,aid,bid = (catalog(archive)["project_id"] for archive in (recv,a,b))
    request = {"version":1,"recipient":str(recv),"expected_project_id":rid,
        "expected_generation":catalog(recv)["generation"],"transfer_key":"merge-independent-study-exhibits",
        "include_whole_originals":True,"donors":[{"project_file":str(a),"expected_project_id":aid,"items":[
            {"kind":"page","policy":"exact","expected_page":historical_a,"destination_page_id":"main-a",
             "destination_name":"Lab A original"},
            {"kind":"figure","policy":"current","plot_id":ab,"expected_revision":a1,"label":"Lab_A_corrected"}]},
        {"project_file":str(b),"expected_project_id":bid,"items":[
            {"kind":"page","policy":"current","expected_page":current_b,"destination_page_id":"main-b",
             "destination_name":"Lab B current"}]}]}
    sa, sb, receiver_correction_sha = file_sha256(original_first), file_sha256(original_second),file_sha256(correction)
    for original in (original_receiver,original_first,original_second,shared,excluded,correction,art,corrected_a):
        original.unlink()
    warm_fixture = False
    return locals()


@pytest.mark.comprehensive
@pytest.mark.parametrize("samples",[2,8])
def test_native_transfer_continues_and_delivers_offline_portfolio(tmp_path,capfd,samples):
    f = transfer_fixture(tmp_path,samples,capfd)
    cli,wire,recv = (f[key] for key in ("cli","wire","recv"))
    a,b,request = (f[key] for key in ("a","b","request"))
    review_dir = tmp_path/"Transfer review"
    original_files = {x:(file_sha256(x),x.stat().st_ino) for x in (recv,a,b)}
    started = monotonic()
    ticket = cli("project","transfer-review",review_dir,"--request",wire(request))
    review_s = monotonic()-started
    assert ticket["status"] == "needs_review" and ticket["review_id"]
    assert {x:(file_sha256(x),x.stat().st_ino) for x in (recv,a,b)} == original_files
    assert f["art_sha"] in json.dumps(ticket) and f["excluded_sha"] not in json.dumps(ticket)
    started = monotonic()
    approval = cli("project","transfer-approve",review_dir,"--review-id",ticket["review_id"])
    approval_s = monotonic()-started
    assert {x:(file_sha256(x),x.stat().st_ino) for x in (a,b)} == {x:original_files[x] for x in (a,b)}
    assert (file_sha256(recv),recv.stat().st_ino) != original_files[recv]
    result = approval["result"]
    local = {json.dumps(i["origin_revision"],sort_keys=True):i["revision_token"] for i in result["figures"]}
    transferred = {i["page_token"]["page_id"]:i["page_token"] for i in result["pages"]}
    assert set(transferred) == {"main-a","main-b"}
    old,current,group = [local[json.dumps(f[key],sort_keys=True)] for key in ("a0","a1","b0")]
    assert all(i["revision"]==0 for i in (old,current,group))
    assert len({old["plot_id"],current["plot_id"],group["plot_id"],f["r"]})==4
    a.rename(a.with_suffix(".offline"))
    b.rename(b.with_suffix(".offline"))
    recv = recv.rename(tmp_path/"Offline recipient only.sciplot")
    replay = cli("project","transfer-inspect",review_dir,"--recipient",recv)
    assert replay["result"] == result and Path(replay["recipient"]) == recv
    for name in ("main","si"):
        actual = f["page"](recv,name)
        assert actual == {**f["receiver_"+name],"generation":actual["generation"]}
    assert f["plot"](recv,f["r"])["revision_token"] == f["r1"]
    from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
    source, = [item for item in result["originals"] if item["sha256"] == f["sb"]]
    assert source["donor_project_id"] == f["bid"]
    with project_file_read_session(recv) as offline:
        assert offline.store.resolve_source(source["receiver_source_id"],f["sb"]).read_bytes() == f["original_workbook"]
    for page_id,name in (("main-a","old_baseline"),("main-b","b_baseline")):
        baseline = f[name]
        offline = f["page_export"](recv,transferred[page_id],tmp_path/page_id)
        expected_rows, expected_scene = _triplet(baseline)
        actual_rows, actual_scene = _triplet(offline)
        independent = ("pdf_sha256","plot_id","plot_revision","page_id","page_revision","figure_plot_id","figure_revision",
                       "panel_revision","source_path","source_id","project_id","scientific_hash")
        assert expected_scene == actual_scene
        assert [{k:v for k,v in i.items() if k not in independent} for i in actual_rows] == [
                {k:v for k,v in i.items() if k not in independent} for i in expected_rows]
        assert not any("OMIT PRIVATE" in str(row) or f["excluded_sha"] in str(row) for row in actual_rows)
        if page_id == "main-b":
            replicates = [row for row in actual_rows if row["record"] in {"replicate","excluded"}]
            assert len(replicates) == samples*2*f["repeats"]
            assert {row["sheet"] for row in replicates} == {"Strength observations"}
            assert {row["source_sha256"] for row in replicates}=={f["sb"]}
            assert {int(row["row_0"]) for row in replicates}==set(range(1,1+samples*2*f["repeats"]))
            assert all(row["column_0"] == "2" for row in replicates)
            assert all(row["raw_unit"] == "MPa" for row in replicates if row["record"] == "replicate")
            assert sum(row["record"] == "excluded" and not row["raw_value"] for row in replicates) == samples*2

    # The same selected inherited figure also round-trips as a standalone
    # historical exhibit, while retaining its local revision identity.
    old_delivery = tmp_path/"transferred r0"
    f["figure_export"](recv,current,old_delivery)
    reference = tmp_path/"native-reference-new-a"
    for ext in (".pdf",".tiff",".csv"):
        before, = reference.glob("*"+ext)
        after, = old_delivery.glob("*"+ext)
        if ext == ".pdf":
            with pymupdf.open(before) as x, pymupdf.open(after) as y:
                assert (x[0].rect,x[0].get_drawings(),x[0].get_text()) == (y[0].rect,y[0].get_drawings(),y[0].get_text())
        elif ext == ".tiff":
            with Image.open(before) as x, Image.open(after) as y:
                assert x.info["dpi"] == y.info["dpi"] == (300.,300.)
                assert (x.size,x.tobytes()) == (y.size,y.tobytes())
        else:
            def physical_rows(path):
                excluded = {"project_id","plot_id","plot_revision","pdf_sha256","scientific_hash"}
                with path.open(newline="",encoding="utf-8") as stream:
                    return [{k:v for k,v in row.items() if k not in excluded} for row in csv.DictReader(stream)]
            assert physical_rows(before) == physical_rows(after)
    started = monotonic()
    edit = {"mode":"plan","plot_id":current["plot_id"],"base_revision":0,"expected_project_id":f["rid"],
            "expected_revision":current,"idempotency_key":"Continue transferred experiment only",
            "property":"axis.label","target_id":"axis:x","value":"Follow-up elapsed time (s)"}
    change = cli("plot","intent",recv,"--request",wire(edit),"--direct")
    newer = cli("plot","intent",recv,"--request",wire(change["apply_request"]),"--direct")["revision_token"]
    edit_s = monotonic()-started
    assert newer["revision"] == 1 and newer["scientific_hash"] == current["scientific_hash"]
    assert cli("project","transfer-inspect",review_dir,"--recipient",recv)["result"] == result
    formats = ["pdf","tiff_300","source_data"]
    items = [{"kind":"page","policy":"exact","label":name,"expected_page":token,"formats":formats}
        for name,token in (("Donor_A_page",transferred["main-a"]),("Donor_B_page",transferred["main-b"]),
                           ("Receiver_main",f["receiver_main"]))]
    items += [{"kind":"figure","policy":policy,"label":name,"plot_id":token["plot_id"],"expected_revision":token,
               "formats":formats} for name,token,policy in (
        ("Donor_A_original_correction",current,"exact"),("Donor_A_offline_followup",newer,"current"))]
    release_dir,state = tmp_path/"Release",tmp_path/"Release review"
    release = {"version":1,"mode":"review","title":"Independent labs integrated","project_file":str(recv),
               "expected_project_id":f["rid"],"out":str(release_dir),"items":items}
    release_fence = file_sha256(recv),recv.stat().st_ino
    started = monotonic()
    reviewed = cli("task","paper","start","--request",wire(release),"--paper-dir",state)
    cli("task","paper","approve",state,"--review-id",reviewed["review_id"])
    release_s = monotonic()-started
    assert (file_sha256(recv),recv.stat().st_ino)==release_fence
    files = list(release_dir.rglob("*"))
    assert len([i for i in files if i.is_file()])==15
    assert not any(f["excluded_sha"] in path.read_text() or "OMIT PRIVATE" in path.read_text()
                   for path in release_dir.rglob("*.csv"))
    for label, independent_page in (("donor_a_page",f["old_baseline"]),("donor_b_page",f["b_baseline"]),
                                    ("receiver_main",f["receiver_baseline"])):
        published, = (p for p in release_dir.rglob("*.tiff") if label in p.name.lower())
        with Image.open(published) as actual, Image.open(independent_page["tiff"]) as before:
            assert actual.info["dpi"] == before.info["dpi"] == (300.,300.)
            assert (actual.size,actual.tobytes()) == (before.size,before.tobytes())
    followup, = [p for p in release_dir.rglob("*.pdf") if "offline_followup" in p.name.lower()]
    with pymupdf.open(followup) as doc:
        assert "Follow-up elapsed time (s)" in doc[0].get_text()
    with capfd.disabled():
        print(f"R05 cohort {samples}: review {review_s:.3f}s, approval {approval_s:.3f}s, offline edit {edit_s:.3f}s, 15-artifact delivery {release_s:.3f}s")
