"""An exact cohort consumes only its previously reviewed native member previews."""
from contextlib import redirect_stdout
from copy import deepcopy
import csv
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import time

import pytest

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.native_process import PersistentWorker
from sciplot_core.panel_assembly.archive_review_storage import review_root
from sciplot_core.project_commands import ProjectCommands
from sciplot_core.project_lifecycle.context import digest, transaction_path
from sciplot_core.project_lifecycle.contracts import RevisionToken
from sciplot_core.project_lifecycle.project_file import ProjectFileSession
from sciplot_core.project_lifecycle.project_file_style_recipe import capture_style_recipe
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.project_lifecycle.style_cohort_contract import approval_digest


def make_custody_cohort(root, count, points):
    """One genuine offline corpus construction shared by the two-scale cold benchmark."""
    archive = root / "Fresh.sciplot"
    originals, saved = [], []

    def call(*args):
        out = StringIO()
        with redirect_stdout(out):
            status = main([*map(str, args), "--json"])
        payload = json.loads(out.getvalue())
        assert status == 0, payload
        return payload

    for i in range(count + 2):
        source = root / f"raw-{i}.csv"
        originals.append(source)
        with source.open("w", encoding="utf-8", newline="") as f:
            table = csv.writer(f)
            table.writerows((["Time", "Force", "Time", "Force"], ["s", "N", "s", "N"], ["E0", "E0", "E2", "E2"]))
            for j in range(points):
                table.writerow((j / 10, "" if j == points // 3 else 1 + i / 10 + j / (2 * points),
                                j / 10, 2 + i / 10 + j / points))
        dest = (["--append-to", archive, "--expected-generation", saved[-1]["generation"]] if saved
                else ["--project-file", archive])
        saved.append(call("task", "create", source, "--rule", "ordinary_xy", "--x", "time", "--y", "force",
                          "--task-dir", root / f"intake-{i}", *dest)["result"])
    for source in originals:
        source.unlink()
    donor = call("plot", "open", archive, "--figure", saved[0]["plot_id"], "--direct")
    layers = [key for key, value in donor["edit_targets"].items() if value["kind"] == "layer"]
    request = {"mode": "plan", "plot_id": donor["plot_id"], "base_revision": 0, "idempotency_key": "donor styles",
               "edits": [{"target_id": target, "property": "style.line.color", "value": color}
                         for target, color in zip(layers, ("#328616", "#861632"), strict=True)]}
    wire = root / "donor.json"
    wire.write_text(json.dumps(request))
    approved = call("plot", "intent", archive, "--request", wire, "--direct")["apply_request"]
    wire.write_text(json.dumps(approved))
    donor = call("plot", "intent", archive, "--request", wire, "--direct")
    archive = archive.rename(root / "Offline style cohort.sciplot")
    catalogue = call("project", "catalog", archive)
    recipe = capture_style_recipe(archive, expected_project_id=catalogue["project_id"],
                                 expected_revision=RevisionToken.from_payload(donor["revision_token"]))
    proposal = {"mode": "plan", "expected_project_id": catalogue["project_id"],
                "expected_generation": catalogue["generation"], "idempotency_key": "exact cohort review",
                "donor_revision": donor["revision_token"], "recipe_sha256": recipe["fingerprint"],
                "targets": [{"revision_token": result["revision_token"], "unmatched": "reject"} for result in saved[1:-1]]}
    return archive, proposal, donor["revision_token"], saved[-1]["revision_token"]


@pytest.mark.comprehensive
@pytest.mark.parametrize("count,points", [(2, 31), (8, 601)])
def test_cohort_reuses_selected_inspected_review_and_one_archive_save(tmp_path, capfd, monkeypatch, count, points):
    from sciplot_core.panel_assembly import archive_review_storage
    from sciplot_core.project_lifecycle.application import ProjectApplication
    from sciplot_core.project_store.io import owned_io
    from sciplot_core.project_store.runtime import selected_project_store
    from sciplot_core.project_lifecycle import project_file_style_cohort as cohort

    cache = tmp_path / "review cache"
    monkeypatch.setattr(archive_review_storage, "user_cache_path", lambda _family: cache)
    archive, request, donor, sibling = make_custody_cohort(tmp_path, count, points)
    fence = file_sha256(archive), archive.stat().st_ino
    events = []
    real = PersistentWorker.run

    def observe(worker, command, **kwargs):
        store = selected_project_store()
        if store is not None and (io := owned_io(store.root)) is not None:
            assert io._checked_window is None, "A checked Store read must end before the independent worker."
        events.append((command[3], Path(command[4]).name))
        return real(worker, command, **kwargs)

    monkeypatch.setattr(PersistentWorker, "run", observe)

    def run(payload, *, target=archive, code=0):
        wire = tmp_path / "request.json"
        wire.write_text(json.dumps(payload))
        outcome = main(["project", "style-cohort", str(target), "--request", str(wire), "--json"])
        reply = json.loads(capfd.readouterr().out)
        assert outcome == code, reply
        return reply

    def rev(seed):
        outcome = main(["plot", "open", str(archive), "--figure", seed["plot_id"], "--direct", "--json"])
        assert outcome == 0
        return json.loads(capfd.readouterr().out)["revision_token"]

    proposal = run(request)
    approval = proposal["apply_request"]
    stage = review_root(family="figure-reviews") / approval["review_id"]
    assert proposal["status"] == "needs_review" and len(approval["review"]) == count
    assert (file_sha256(archive), archive.stat().st_ino) == fence and "base64" not in json.dumps(proposal)
    assert [event for event, _ in events] == ["compile-plot-ir"] * (2 * count)
    assert [stem for _, stem in events] == [f"plot-ir-{pin[side]['ir_hash']}.json"
                                          for pin in approval["review"] for side in ("before", "after")]
    assert {path.name for path in stage.iterdir()} == {"review.json", *(f"member-{i}" for i in range(count))}
    assert all({path.name for path in (stage / f"member-{index}").iterdir()} == {
        "before.png", "preview.png", "document.vsz", f"plot-ir-{pin['after']['ir_hash']}.json"}
        for index, pin in enumerate(approval["review"]))
    plot = approval["review"][-1]["plot_id"]
    view = {"mode": "preview", "approval": approval, "plot_id": plot}
    events.clear()
    selected = run(view)
    assert selected["status"] == "review" and not events
    assert selected["before_preview"]["sha256"] == approval["review"][-1]["before"]["png_sha256"]
    assert selected["preview"]["sha256"] == approval["review"][-1]["after"]["png_sha256"]
    assert (file_sha256(archive), archive.stat().st_ino) == fence

    work, custody = [], []
    original_work, original_custody = cohort._work, cohort.hold_native_review

    def observe_work(*args, **kwargs):
        work.append(1)
        return original_work(*args, **kwargs)

    def observe_custody(review_id, **kwargs):
        custody.append(review_id)
        return original_custody(review_id, **kwargs)

    monkeypatch.setattr(cohort, "_work", observe_work)
    monkeypatch.setattr(cohort, "hold_native_review", observe_custody)

    if count == 2:
        clone = tmp_path / "Same bytes, not original path.sciplot"
        shutil.copyfile(archive, clone)
        assert run(view, target=clone, code=1)["reason_code"] == "project_file_style_cohort_approval_changed"
        reordered = deepcopy(approval)
        for key in ("targets", "review"):
            reordered[key].reverse()
        reordered["plan_id"] = approval_digest(reordered)
        assert run(reordered, code=1)["reason_code"] == "project_file_style_cohort_approval_changed"
        legacy = {key: value for key, value in approval.items() if key != "review_id"}
        legacy["plan_id"] = approval_digest(legacy)
        assert run(legacy, code=1)["reason_code"] == "project_file_style_cohort_review_unavailable"
        assert run({"mode": "lookup", "approval": legacy})["status"] == "not_saved"
        corrupt = stage / "member-0" / "before.png"
        bytes_before = corrupt.read_bytes()
        corrupt.write_bytes(bytes_before + b" forgery")
        assert run(approval, code=1)["reason_code"] == "project_file_style_cohort_review_unavailable"
        corrupt.unlink()
        assert run(approval, code=1)["repair"]["action"] == "review_again"
        corrupt.write_bytes(bytes_before)
        viewed = stage / f"member-{count - 1}" / "before.png"
        bytes_before = viewed.read_bytes()
        viewed.write_bytes(bytes_before + b" forgery")
        assert run(view, code=1)["reason_code"] == "project_file_style_cohort_review_unavailable"
        viewed.write_bytes(bytes_before)
        assert not events and (file_sha256(archive), archive.stat().st_ino) == fence
    binary = stage / f"member-{count - 1}" / "document.vsz"
    original = binary.read_bytes()
    binary.write_bytes(original + b"\n# different approved native")
    assert run(approval, code=1)["reason_code"] == "project_file_style_cohort_review_unavailable"
    binary.write_bytes(original)
    assert not work and not events
    assert (file_sha256(archive), archive.stat().st_ino) == fence

    expiry = time.time() - 13 * 3600
    os.utime(stage, (expiry, expiry))
    assert run(view, code=1)["reason_code"] == "project_file_style_cohort_review_unavailable"
    assert run(approval, code=1)["reason_code"] == "project_file_style_cohort_review_unavailable"
    os.utime(stage, None)
    assert not work and not events

    missing = stage.with_name("temporarily absent")
    stage.rename(missing)
    assert run(approval, code=1)["repair"]["action"] == "review_again"
    missing.rename(stage)
    sticky = dict(approval, expected_generation="f" * len(approval["expected_generation"]))
    sticky["plan_id"] = approval_digest(sticky)
    assert run(sticky, code=1)["reason_code"] == "project_file_generation_conflict"
    assert not work and not events
    assert (file_sha256(archive), archive.stat().st_ino) == fence
    custody.clear()

    outer, inner, typed_patches = [], [], []
    save = ProjectFileSession.save
    publish = ProjectCommands.publish_prepared
    apply_intent = ProjectApplication._apply_intent

    def measured_intent(service, root, request, **options):
        admitted = options["prepared"].to_payload()
        assert admitted["idempotency_key"] == request["idempotency_key"]
        assert admitted["base_revision"] == request["base_revision"]
        assert admitted["plot_id"] == request["plot_id"] and admitted["intent_class"] == "presentation"
        assert all(item["property"] == "style" for item in admitted["changes"])
        assert [item["value"]["line_color"] for item in admitted["changes"]] == [item["value"] for item in request["edits"]]
        typed_patches.append(request["plot_id"])
        return apply_intent(service, root, request, **options)

    def measured_save(session, **kwargs):
        outer.append(kwargs["expected_generation"])
        return save(session, **kwargs)

    def measured_publish(owner, command, mutation):
        if "style_cohort_request" in command.to_payload()["request"]:
            inner.append(command)
        return publish(owner, command, mutation)

    with monkeypatch.context() as checks:
        checks.setattr(ProjectFileSession, "save", measured_save)
        checks.setattr(ProjectCommands, "publish_prepared", measured_publish)
        checks.setattr(ProjectApplication, "_apply_intent", measured_intent)
        receipt = run(approval)
    assert receipt["status"] == "saved" and not stage.exists() and len(outer) == len(inner) == 1
    assert typed_patches == [pin["plot_id"] for pin in approval["review"]]
    assert custody == [approval["review_id"]] and work == [1]
    assert [event for event, _ in events] == ["inspect-plot-ir"] * count
    assert [stamp for _, stamp in events] == [f"plot-ir-{pin['after']['ir_hash']}.json" for pin in approval["review"]]
    assert all(row["new_revision"] == rev(row["old_revision"])
               and row["new_revision"]["scientific_hash"] == row["old_revision"]["scientific_hash"]
               and row["new_revision"]["revision"] == row["old_revision"]["revision"] + 1 for row in receipt["targets"])
    assert rev(sibling) == sibling and rev(donor) == donor
    after = file_sha256(archive), archive.stat().st_ino
    key = "project-file-style-cohort:" + digest(approval["idempotency_key"])
    for pin in approval["review"]:
        with project_file_figure(archive, pin["plot_id"], logical=True) as (_, owner, _document):
            root = owner.attachment.root
            journal = owner.read(transaction_path(root, "style-cohort:" + digest([key, pin["plot_id"]])))
            assets = journal["comparison_selection"]["assets"]
            assert set(assets) == {"files", "preview", "scientific_audit"}
            assert assets["preview"] == {"sha256": pin["after"]["png_sha256"]}
            assert str(cache) not in json.dumps(journal)
    assert run({"mode": "lookup", "approval": approval})["status"] == run(approval)["status"] == "already_saved"
    assert (file_sha256(archive), archive.stat().st_ino) == after
