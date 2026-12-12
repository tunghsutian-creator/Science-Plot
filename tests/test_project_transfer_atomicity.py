"""An editable transfer approves one exact closed stage or saves nothing."""
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from sciplot_core.cli import main
from sciplot_core.panel_assembly.archive_review_storage import review_root
from sciplot_core.project_lifecycle import project_file_transfer as transfer
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from sciplot_core.project_lifecycle.errors import EngineError


@pytest.mark.comprehensive
def test_selected_transfer_disclosure_stale_failure_cancel_and_lost_reply(tmp_path, capsys, monkeypatch):
    def cli(*args):
        code = main([*map(str,args), "--json"])
        console = capsys.readouterr()
        assert code == 0, (args, console.out, console.err)
        return json.loads(console.out)

    def project(folder, points):
        folder.mkdir()
        raw = folder / "original.csv"
        raw.write_text(f"Time,Mass\ns,%\nRun,Run\n1,{points}\n3,{points+3}\n5,{points+8}\n")
        archive = folder / "study.sciplot"
        created = cli("task","create",raw,"--x","time","--y","mass","--project-file",archive,"--task-dir",folder/"task","--full")
        raw.unlink()
        assert created["result"]["plot_id"]
        return archive, created["result"]["project_id"], cli("plot","open",archive,"--figure",created["result"]["plot_id"],
                                                            "--direct")["revision_token"]

    def layout(archive, page):
        return cli("compose","archive-apply",archive,"--page",page,"--operations",json.dumps(
            [{"op":"create_page","name":page,"rows":1,"columns":1,"width_mm":115,"height_mm":70}]))

    def fingerprint(path):
        return sha256(path.read_bytes()).hexdigest(),path.stat().st_ino

    recv, pid, main_plot = project(tmp_path/"receiving",35)
    a, aid, a0 = project(tmp_path/"a",10)
    b, bid, b0 = project(tmp_path/"b",20)
    layout(recv,"unchanged")
    generation = cli("project","catalog",recv)["generation"]
    request = {"version":1,"recipient":str(recv),"expected_project_id":pid,"expected_generation":generation,
        "transfer_key":"independent-origins","include_whole_originals":True,"donors":[
        {"project_file":str(path),"expected_project_id":identity,"items":[
            {"kind":"figure","policy":"current","plot_id":token["plot_id"],"expected_revision":token,"label":label}]}
        for path,identity,token,label in ((a,aid,a0,"Lab_A"),(b,bid,b0,"Lab_B"))]}
    suppressed = deepcopy(request)
    suppressed["include_whole_originals"] = False
    original = {p:fingerprint(p) for p in (recv,a,b)}
    wrong = deepcopy(request)
    wrong["donors"][0]["expected_project_id"] = "a"*32
    with pytest.raises(EngineError,match="selected donor project"):
        transfer.review(wrong,tmp_path/"wrong")
    with pytest.raises(EngineError,match="separate from the donor"):
        transfer.review(request,recv/"subfolder")
    with pytest.raises(EngineError,match="permission to copy whole"):
        transfer.review(suppressed,tmp_path/"suppressed")
    with monkeypatch.context() as hook:
        def native_failure(*args):
            raise EngineError("transfer_native_failure","Synthetic final native preview failure.")
        hook.setattr(transfer,"stage_donor_previews", native_failure)
        with pytest.raises(EngineError,match="Synthetic final"):
            transfer.review(request,tmp_path/"failed")
    assert {p:fingerprint(p) for p in original} == original
    assert not (tmp_path/"failed").exists()
    inactive = tmp_path/"cancel"
    first = transfer.review(request,inactive)
    assert len(first["previews"]) == 2
    assert transfer.cancel(inactive,first["review_id"])["status"] == "cancelled"
    assert {p:fingerprint(p) for p in original} == original

    from sciplot_core import task_paper_archive_evidence
    from sciplot_core.project_lifecycle import project_file_transfer_selection as selection

    donor_opens, emitted = [], []
    open_donor = selection.project_file_read_session
    stage_native = task_paper_archive_evidence.stage_fresh_portfolio

    @contextmanager
    def count_donor(path, *, logical=False):
        donor_opens.append((path, logical))
        with open_donor(path, logical=logical) as session:
            yield session

    def count_outputs(stage, items, out, session, *, stage_figure):
        emitted.extend((session.path, i[2]["kind"]) for i in items)
        return stage_native(stage, items, out, session, stage_figure=stage_figure)

    monkeypatch.setattr(selection,"project_file_read_session",count_donor)
    monkeypatch.setattr(task_paper_archive_evidence,"stage_fresh_portfolio",count_outputs)
    checkpoint = tmp_path/"review"
    ticket = transfer.review(request,checkpoint)
    assert donor_opens==[(a,False),(b,False)] and emitted==[(a,"figure"),(b,"figure")]
    identifier = ticket["review_id"]
    pointer = checkpoint / "transfer.json"
    original_handle = pointer.read_bytes()
    handle = json.loads(original_handle)
    for flag in ("false", 0, None):
        pointer.write_text(json.dumps({**handle, "cancelled": flag}))
        for action in ("transfer-inspect", "transfer-approve", "transfer-cancel"):
            args = [] if action == "transfer-inspect" else ["--review-id", identifier]
            assert main(["project", action, str(checkpoint), *args, "--json"]) == 1
            assert json.loads(capsys.readouterr().out)["reason_code"] == "project_file_transfer_review_changed"
        assert {p: fingerprint(p) for p in original} == original
    pointer.write_bytes(original_handle)
    assert cli("project", "transfer-inspect", checkpoint)["status"] == "needs_review"
    stage = review_root(family=transfer._FAMILY) / identifier
    extra = stage / "unapproved.txt"
    extra.write_text("unapproved")
    with pytest.raises(EngineError,match="inventory changed"):
        transfer.approve(checkpoint,identifier)
    extra.unlink()
    assert {p:fingerprint(p) for p in original} == original
    another = tmp_path/"another-copy.sciplot"
    another.write_bytes(recv.read_bytes())
    with pytest.raises(EngineError,match="Only the reviewed path"):
        transfer.approve(checkpoint,identifier,recipient=another)
    assert sha256(another.read_bytes()).hexdigest()==original[recv][0]
    parked = recv.rename(tmp_path/"untouched-receiver.sciplot")
    recv.write_bytes(parked.read_bytes())
    layout(recv,"competing")
    competing = fingerprint(recv)
    with pytest.raises(EngineError,match="receiving project changed"):
        transfer.approve(checkpoint,identifier)
    assert fingerprint(recv)==competing
    recv.unlink()
    parked.rename(recv)
    assert fingerprint(recv)==original[recv]
    copy = b.rename(b.with_suffix(".offline"))
    with pytest.raises(EngineError,match="not found"):
        transfer.approve(checkpoint,identifier)
    copy.rename(b)
    assert {p:fingerprint(p) for p in original} == original
    # An independent layout addition to a donor does not change its selected pin.
    layout(a,"unrelated")
    later_a = fingerprint(a)
    with monkeypatch.context() as hook:
        def pre_save_failure(*_args, **_kwargs):
            raise OSError("Synthetic failure before recipient rename.")
        hook.setattr(ProjectFileSession,"save",pre_save_failure)
        with pytest.raises(OSError,match="before recipient rename"):
            transfer.approve(checkpoint,identifier)
    assert fingerprint(a)==later_a and fingerprint(b)==original[b] and fingerprint(recv)==original[recv]

    decide = transfer.ProjectCommands.decide
    with monkeypatch.context() as fault:
        def drop_generation(app, command, **options):
            receipt = decide(app, command, **options)
            assert receipt["phase"] == "complete"
            return {k: v for k, v in receipt.items() if k != "generation"}

        fault.setattr(transfer.ProjectCommands, "decide", drop_generation)
        fault.setattr(ProjectFileSession, "save", lambda *a, **kw: pytest.fail("No generation authorized a save"))
        with pytest.raises(EngineError) as unconfirmed:
            transfer.approve(checkpoint, identifier)
        assert unconfirmed.value.reason_code == "project_file_transfer_unconfirmed"
    assert fingerprint(recv) == original[recv] and fingerprint(a) == later_a and fingerprint(b) == original[b]

    from sciplot_core.project_lifecycle import project_file
    mover = project_file._publish
    donor_opens.clear()
    emitted.clear()

    def lost_receipt(path, stage, candidate, baseline, *, before_replace=None):
        mover(path,stage,candidate,baseline,before_replace=before_replace)
        raise project_file.ProjectFileSaveUnconfirmed(candidate.receipt)
    with monkeypatch.context() as hook:
        hook.setattr(project_file,"_publish",lost_receipt)
        with pytest.raises(EngineError,match="Look up this exact"):
            transfer.approve(checkpoint,identifier)
    installed = fingerprint(recv)
    assert donor_opens==[(a,True),(b,True)] and not emitted
    donor_opens.clear()
    assert installed!=original[recv] and fingerprint(a)==later_a and fingerprint(b)==original[b]
    a.rename(a.with_suffix(".offline"))
    b.rename(b.with_suffix(".offline"))
    moved = recv.rename(tmp_path/"moved.sciplot")
    recovered = transfer.approve(checkpoint,identifier,recipient=moved)
    assert recovered["status"] == "complete"
    assert transfer.inspect(checkpoint,recipient=moved)["result"] == recovered["result"]
    for invalid_id in (None, "", identifier.upper()):
        pointer.write_text(json.dumps({**handle, "review_id": invalid_id}))
        assert main(["project", "transfer-inspect", str(checkpoint), "--recipient", str(moved), "--json"]) == 1
        assert json.loads(capsys.readouterr().out)["reason_code"] == "project_file_transfer_review_changed"
    pointer.write_text(json.dumps({**handle, "cancelled": "false"}))
    assert cli("project", "transfer-inspect", checkpoint, "--recipient", moved)["result"] == recovered["result"]
    pointer.write_bytes(original_handle)
    assert fingerprint(moved)==installed and len(recovered["result"]["figures"])==2
    assert not donor_opens and not emitted
    assert cli("plot","open",moved,"--figure",main_plot["plot_id"],"--direct")["revision_token"]==main_plot
