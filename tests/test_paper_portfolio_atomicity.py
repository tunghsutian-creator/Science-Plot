"""Do not adopt anything except the exact measured and historical paper review."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from PIL import Image
import pytest

from sciplot_core.cli import main
from sciplot_core.task_contract import TaskControlError
from sciplot_core import task_paper_archive as paper
from sciplot_core.delivery import native_snapshot


def tiny_paper(tmp_path, capsys):
    archive = tmp_path / "study.sciplot"
    raw = tmp_path / "origin.csv"
    raw.write_text("Time,Mass\ns,%\nRun,Run\n1,35\n3,38\n5,40\n")

    def invoke(*args, code=0):
        actual = main([*map(str, args), "--json"])
        output = capsys.readouterr()
        assert actual == code, (args, output.out, output.err)
        return json.loads(output.out)

    created = invoke("task","create",raw,"--x","time","--y","mass","--project-file",archive,"--task-dir",tmp_path/"task","--full")
    plot, pid = (created["result"][key] for key in ("plot_id", "project_id"))

    def layout(page_id, operations, rev=None):
        return invoke("compose","archive-apply",archive,"--page",page_id,"--operations",json.dumps(operations),
                      *(("--expected-revision",rev) if rev is not None else ()))

    def opened():
        return invoke("plot","open",archive,"--figure",plot,"--direct")["revision_token"]

    def edit(token, value):
        path = tmp_path / "edit.json"
        path.write_text(json.dumps({"mode":"apply","plot_id":plot,"base_revision":token["revision"],
            "expected_project_id":pid,"expected_revision":token,"idempotency_key":value,"property":"axis.label",
            "target_id":"axis:x","value":value}))
        return invoke("plot","intent",archive,"--request",path,"--direct")["revision_token"]

    old_figure = opened()
    original_sha = sha256(raw.read_bytes()).hexdigest()
    artwork = tmp_path / "art.png"
    Image.new("RGB", (24, 24), (31, 125, 220)).save(artwork)
    art_sha = sha256(artwork.read_bytes()).hexdigest()
    layout("main", [{"op":"create_page","name":"Main","rows":1,"columns":2,"width_mm":130,"height_mm":80},
                    {"op":"add_figure","id":"plot","plot_id":plot,"row":0,"column":0},
                    {"op":"add_asset","id":"old-art","row":0,"column":1,
                     "source":{"kind":"archive_asset_import","binding":{"path":str(artwork),"expected_sha256":art_sha}}},
                    {"op":"set_crop","id":"old-art","crop":[.25,.25,.75,.75]}])
    old_page = invoke("compose","archive-inspect",archive,"--page","main")["page_token"]
    new_figure = edit(old_figure, "Revised time (s)")
    layout("main",[{"op":"set_page","width_mm":145,"height_mm":90}, {"op":"remove_panel","id":"old-art"},
                   {"op":"rebind_figure","id":"plot","expected_plot_revision":1}],0)
    new_page = invoke("compose","archive-inspect",archive,"--page","main")["page_token"]
    raw.unlink()
    artwork.unlink()
    return archive, pid, old_page, new_page, old_figure, new_figure, invoke, layout, edit, (art_sha, original_sha)


@pytest.mark.comprehensive
def test_stale_sealed_artifacts_cancel_and_lost_adoption(tmp_path, capsys, monkeypatch):
    archive, pid, old_page, new_page, old_form, new_form, invoke, layout, edit, raw_hashes = tiny_paper(tmp_path, capsys)
    formats = ["pdf","tiff_300","source_data"]
    target = tmp_path / "Submission"
    checkpoint = tmp_path / "paper"
    request = {"version":1,"mode":"review","project_file":str(archive),"expected_project_id":pid,
               "title":"Response to reviewers","out":str(target),"items":[
               {"kind":"page","policy":"current","label":"current_Main","expected_page":new_page,"formats":formats},
               {"kind":"page","policy":"exact","label":"previous_Main","expected_page":old_page,"formats":formats},
               {"kind":"figure","policy":"exact","label":"previous_exhibit","plot_id":old_form["plot_id"],
                "expected_revision":old_form,"formats":formats},
               {"kind":"figure","policy":"current","label":"current_exhibit","plot_id":new_form["plot_id"],
                "expected_revision":new_form,"formats":formats}]}

    def start(wire, where=checkpoint, code=0):
        path = tmp_path / "request.json"
        path.write_text(json.dumps(wire))
        return invoke("task","paper","start","--request",path,"--paper-dir",where,code=code)

    def approve(token, where=checkpoint, code=0, moved=None):
        return invoke("task","paper","approve",where,"--review-id",token,
                      *(("--project-file",moved) if moved else ()),code=code)

    original = archive.read_bytes()
    for field, value in (("member_sha256","1"*64), ("generation","not-a-retained-generation")):
        forged = deepcopy(request)
        forged["items"][1]["expected_page"][field] = value
        assert start(forged,code=1)["reason_code"] == "assembly_revision_conflict"
        assert not target.exists() and not checkpoint.exists() and archive.read_bytes() == original

    forged = deepcopy(request)
    forged["items"][2]["expected_revision"]["scientific_hash"] = "2"*64
    assert start(forged,code=1)["reason_code"] == "project_file_revision_conflict"
    assert not target.exists() and archive.read_bytes() == original

    for i, physical_sha in enumerate(raw_hashes):
        broken = tmp_path / f"corrupt-retained-{i}.sciplot"
        changed_members = 0
        with ZipFile(archive) as source, ZipFile(broken, "w") as target_file:
            for member in source.infolist():
                content = source.read(member)
                if sha256(content).hexdigest() == physical_sha:
                    content = bytes([content[0] ^ 1]) + content[1:]
                    changed_members += 1
                target_file.writestr(member, content)
        assert changed_members
        corrupted = {**request, "project_file": str(broken)}
        assert start(corrupted,code=1)["reason_code"] in {
            "project_file_invalid", "assembly_archive_asset_unavailable", "assembly_archive_saved_source_unavailable",
            "figure_handoff_historical_ir_unavailable", "paper_export_failed",
        }
        assert not target.exists() and archive.read_bytes() == original

    native = paper._stage_figure
    observed = []

    def last_fails(service, selection, item, *args, **kwargs):
        observed.append(item["label"])
        if item["label"] == "current_exhibit":
            raise TaskControlError("paper_native_late_test_failure", "Injected failure on the final selected figure.")
        return native(service, selection, item, *args, **kwargs)

    with monkeypatch.context() as hook:
        hook.setattr(paper,"_stage_figure",last_fails)
        assert start(request,code=1)["reason_code"] == "paper_native_late_test_failure"
    assert observed == ["previous_exhibit","current_exhibit"]
    assert not target.exists() and archive.read_bytes() == original

    reviewed = start(request)
    identifier = reviewed["review_id"]
    assert reviewed["status"] == "needs_review" and len(reviewed["items"]) == 4
    proof = Path(reviewed["items"][-1]["exports"][0]["path"])
    exact = proof.read_bytes()
    proof.write_bytes(exact+b"tampered")
    assert approve(identifier,code=1)["reason_code"] == "paper_review_changed"
    assert not target.exists() and archive.read_bytes() == original
    proof.write_bytes(exact)

    publish = native_snapshot.publish_snapshot

    def publish_with_unreviewed_file(candidate, *args, **kwargs):
        # Change the stage after the caller's initial inspection, before the
        # shared snapshot helper captures the files eligible for installation.
        extra = candidate / "unreviewed.txt"
        extra.write_text("Not part of the approved paper.")
        try:
            return publish(candidate, *args, **kwargs)
        finally:
            if extra.is_file():
                extra.unlink()

    with monkeypatch.context() as hook:
        hook.setattr(native_snapshot, "publish_snapshot", publish_with_unreviewed_file)
        assert approve(identifier,code=1)["reason_code"] == "paper_review_changed"
    assert not target.exists() and archive.read_bytes() == original

    target.mkdir()
    (target/"keep").write_text("Unrelated owner")
    assert approve(identifier,code=1)["reason_code"] == "paper_output_exists"
    assert {p.name for p in target.iterdir()} == {"keep"} and archive.read_bytes() == original
    (target/"keep").unlink()
    target.rmdir()

    layout("main",[{"op":"set_page","width_mm":128,"height_mm":90}],1)
    disputed = archive.read_bytes()
    assert approve(identifier,code=1)["reason_code"] == "paper_selection_changed"
    assert archive.read_bytes() == disputed and not target.exists()
    archive.write_bytes(original)  # Only the isolated synthetic fixture, not a public recovery mechanism.
    layout("unselected",[{"op":"create_page","name":"Unrelated retained page","rows":1,"columns":1,
                         "width_mm":83,"height_mm":70}])
    unchanged_selection = archive.read_bytes()
    mover = native_snapshot.install.install_new_delivery

    def disk_failure(*_args):
        raise OSError("Synthetic error before native rename.")

    with monkeypatch.context() as hook:
        hook.setattr(native_snapshot.install,"install_new_delivery",disk_failure)
        assert approve(identifier,code=1)["reason_code"] == "paper_install_failed"
    assert archive.read_bytes() == unchanged_selection and not target.exists()

    def lost_reply(*args):
        mover(*args)
        raise OSError("Synthetic loss of acknowledgment after native rename.")

    with monkeypatch.context() as hook:
        hook.setattr(native_snapshot.install,"install_new_delivery",lost_reply)
        assert approve(identifier,code=1)["reason_code"] == "paper_delivery_unconfirmed"
    assert archive.read_bytes() == unchanged_selection and len(list(target.iterdir())) == 12
    copy = {p.name:p.read_bytes() for p in target.iterdir()}
    edit(new_form,"Third study time (s)")
    later_bytes = archive.read_bytes()
    moved = archive.rename(tmp_path / "relocated.sciplot")
    lookup = subprocess.run([sys.executable,"-m","sciplot_core.cli","task","paper","inspect",str(checkpoint),"--json"],
                            capture_output=True,text=True,check=True,timeout=120)
    recovered = json.loads(lookup.stdout)
    assert recovered["status"] == "complete" and recovered["delivery_recovered"]
    assert not recovered["source_versions_current"] and recovered["review_id"] == identifier
    assert approve(identifier,moved=moved)["status"] == "complete" and moved.read_bytes() == later_bytes
    assert {p.name:p.read_bytes() for p in target.iterdir()} == copy
    changed = target / next(iter(copy))
    changed.write_bytes(b"not the approved artifact")
    assert invoke("task","paper","inspect",checkpoint,code=1)["status"] == "blocked"

    cancel_dir = tmp_path / "historical-paper"
    old_request = {**request,"project_file":str(moved),"out":str(tmp_path/"not-delivered"),
                   "items":[request["items"][1],request["items"][2]]}
    old_review = start(old_request,cancel_dir)
    assert old_review["status"] == "needs_review"
    cancel = invoke("task","paper","cancel",cancel_dir,"--review-id",old_review["review_id"])
    assert cancel["status"] == "cancelled" and not Path(old_request["out"]).exists()
    assert moved.read_bytes() == later_bytes
