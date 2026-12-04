"""Independent whole-file copying of sealed figures and a current layout."""

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

from PIL import Image
import pytest

from sciplot_core._paths import REPO_ROOT
from sciplot_core.panel_assembly.archive import compose_archive
from sciplot_core.panel_assembly.archive_assets import asset_member_name
from sciplot_core.panel_assembly.document import archive_figure_binding
from sciplot_core.panel_assembly.schema import ARCHIVE_LAYOUT_MEMBER
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_append import project_file_append_xy, project_file_create_xy
from sciplot_core.project_lifecycle.project_file_save_as import save_project_file_as
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure, project_file_read_session
from test_project_file_append import _coordinates, _ordinary_request, _save_axis_revision


def _cli(*args):
    run = subprocess.run([str(REPO_ROOT / "skill/scripts/sciplot"), *map(str, args), "--json"],
                         env={**os.environ, "SCIPLOT_PYTHON": sys.executable}, text=True,
                         capture_output=True, timeout=30, check=False)
    assert run.returncode == 0, run.stdout + run.stderr
    return json.loads(run.stdout)


def _seal_archive(folder: Path, *, count=4):
    archive = folder / "研究项目.sciplot"
    source = folder / "four measurements.csv"
    payloads = []
    figures = []
    for value in range(count):
        payload = f"Temperature,Heat Flow\nC,W/g\nSample Z,Sample Z\n66,-0.023\n61,{value}\n53,-0.016\n".encode()
        payloads.append(payload)
        source.write_bytes(payload)
        request = _ordinary_request(source)
        request["idempotency_key"] = f"figure-{value}"
        if not figures:
            result = project_file_create_xy(archive, request, capabilities=COMPATIBILITY_CAPABILITIES)
        else:
            result = project_file_append_xy(archive, request, expected_generation=figures[-1]["generation"],
                                            capabilities=COMPATIBILITY_CAPABILITIES)
        figures.append(result)
    source.unlink()
    return archive, figures, payloads


def test_whole_file_save_as_copies_all_current_figures_and_sealed_versions(tmp_path):
    folder = tmp_path.resolve()
    original, prior, payloads = _seal_archive(folder)
    _save_axis_revision(original, prior[0]["plot_id"], "Cooling temperature (C)")
    original_bytes = original.read_bytes()
    opened = _cli("plot", "open", original, "--figure", prior[0]["plot_id"], "--scope", "summary", "--direct")
    copied = folder / "independent sample.sciplot"
    result = _cli("project", "save-as-file", original, "--project-id", opened["project_id"],
                  "--expected-generation", opened["generation"], "--out", copied)
    assert result["status"] == "saved" and not result["history_copied"]
    assert result["project_id"] != opened["project_id"] and result["generation"] != opened["generation"]
    assert len(result["figures"]) == 4
    mapping = {figure["original"]["plot_id"]: figure for figure in result["figures"]}
    assert set(mapping) == {figure["plot_id"] for figure in prior}
    edits = {}
    for original_id, report in mapping.items():
        old = report["original"]
        target = report["plot_id"]
        assert target != old["plot_id"] and report["figure_id"] != old["figure_id"]
        assert report["open_arguments"]["target"] == str(copied) and report["open_arguments"]["figure_id"] == target
        with project_file_figure(original, original_id) as (_, original_owner, before):
            with project_file_figure(copied, target) as (_, copied_owner, after):
                assert old["revision"] == before["revision"]
                assert after["revision"] == 0
                assert _coordinates(original_owner, before) == _coordinates(copied_owner, after)
                assert all(before[key] == after[key] for key in ("scientific", "presentation", "scientific_hash", "presentation_hash"))
                assert original_owner.load_head(original_owner.attachment.root)["binding"]["ir_hash"] == (
                    copied_owner.load_head(copied_owner.attachment.root)["binding"]["ir_hash"]
                )
                edits[original_id] = figure_spec(after)["views"][0]["axes"][0]["id"]
        with pytest.raises(EngineError) as absent:
            with project_file_figure(copied, original_id):
                pytest.fail("the original identity still opens in the new project")
        assert absent.value.reason_code == "project_file_figure_not_found"

    with project_file_read_session(original) as source, project_file_read_session(copied) as fork:
        [old_id] = source.store.snapshot()["sources"]
        [new_id] = fork.store.snapshot()["sources"]
        assert old_id != new_id and fork.store.snapshot()["sequence"] == 1
        old_versions, new_versions = source.store.snapshot()["sources"][old_id], fork.store.snapshot()["sources"][new_id]
        assert old_versions.keys() == new_versions.keys()
        assert {fork.store.resolve_source(new_id, version).read_bytes() for version in new_versions} == set(payloads)
        for version, metadata in new_versions.items():
            assert old_id in metadata["aliases"]
            assert all(metadata[key] == old_versions[version][key] for key in ("mode", "locator", "sha256"))

    first_id = prior[0]["plot_id"]
    after_id = mapping[first_id]["plot_id"]
    request = folder / "edit.json"
    request.write_text(json.dumps({"mode": "plan", "plot_id": after_id, "base_revision": 0,
            "idempotency_key": "independent-axis", "property": "axis.label", "target_id": edits[first_id],
            "value": "New temperature label"}), encoding="utf-8")
    planned = _cli("plot", "intent", copied, "--request", request, "--direct")
    assert planned["status"] == "ready" and planned["before"] == "Cooling temperature (C)"
    # Exercise the semantic save owner without running the external renderer.
    _save_axis_revision(copied, after_id, "New temperature label")
    assert original.read_bytes() == original_bytes
    for old_id, report in mapping.items():
        with project_file_figure(copied, report["plot_id"]) as (_, _, figure):
            assert figure["revision"] == int(old_id == first_id)


@pytest.mark.comprehensive
def test_native_saved_edits_can_be_forked_without_copying_exact_review_artifacts(tmp_path):
    from contextlib import closing
    from shutil import copyfile

    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.plot_engine.service import PlotService

    folder = tmp_path.resolve()
    original, prior, _ = _seal_archive(folder)
    plot_id = prior[1]["plot_id"]
    with closing(PlotService()) as service:
        opened = service.open(original, plot_id)
        axis = next(target for target, detail in opened["edit_targets"].items()
                    if detail["label"].startswith("Temperature"))
        edited = service.intent(original, {"mode": "apply", "plot_id": plot_id, "base_revision": 0,
                                "idempotency_key": "review-before-copy", "property": "axis.label",
                                "target_id": axis, "value": "Edited temperature (C)"})
        assert edited["saved"] and edited["revision"] == 1
        with project_file_read_session(original) as session:
            old_members = session.opened_member_hashes()
        [older_native] = [name for name in old_members if name.endswith("/document.vsz")]
        [older_preview] = [name for name in old_members if "/state/transactions/" in name and name.endswith("/preview.png")]
        edited = service.intent(original, {"mode": "apply", "plot_id": plot_id, "base_revision": 1,
                                "idempotency_key": "second-review-before-copy", "property": "axis.label",
                                "target_id": axis, "value": "Latest temperature (C)"})
        assert edited["saved"] and edited["revision"] == 2
        reopened = service.open(original, plot_id)
        expected = {"expected_project_id": reopened["project_id"], "expected_generation": reopened["generation"]}
        old_hash = file_sha256(original)
        with project_file_read_session(original) as session:
            saved_members = session.opened_member_hashes()
            assert saved_members[older_native] == old_members[older_native]
            assert saved_members[older_preview] == old_members[older_preview]

        copied = folder / "independent edited sample.sciplot"
        result = save_project_file_as(original, copied, **expected)
        assert not result["history_copied"] and result["project_id"] != reopened["project_id"]
        assert len(result["figures"]) == len(prior)
        selected, = [entry for entry in result["figures"] if entry["original"]["plot_id"] == plot_id]
        assert selected["original"]["revision"] == 2 and selected["revision"] == 0
        with project_file_figure(original, plot_id) as (_, before_owner, before):
            with project_file_figure(copied, selected["plot_id"]) as (session, after_owner, after):
                assert _coordinates(before_owner, before) == _coordinates(after_owner, after)
                assert before["scientific_hash"] == after["scientific_hash"]
                assert not any("/state/transactions/" in member for member in session.opened_member_hashes())
        assert service.open(copied, selected["plot_id"])["edit_targets"][axis]["label"] == "Latest temperature (C)"
        exported = service.export(copied, handoff={"output_dir": str(folder / "copy-pdf"), "revision": 0,
                                  "plot_id": selected["plot_id"], "formats": ["pdf"]})
        [pdf] = exported["exports"]
        assert pdf["format"] == "pdf" and file_sha256(Path(pdf["path"])) == pdf["sha256"]
        assert file_sha256(original) == old_hash

        for label, name in (("preview", older_preview), ("native", older_native)):
            altered = folder / f"changed {label} evidence.sciplot"
            copyfile(original, altered)
            with project_file_read_session(altered) as session:
                artifact = session.store.root / ".sciplot_store" / name
                assert file_sha256(artifact) == saved_members[name]
                artifact.write_bytes(b"unknown replacement of the recorded artifact")
                session.save(expected_generation=session.opened_generation)
            refused = folder / "must not appear.sciplot"
            with pytest.raises(EngineError) as unhandled:
                save_project_file_as(altered, refused, **expected)
            assert unhandled.value.reason_code == "project_file_save_as_unsupported"
            assert not refused.exists() and file_sha256(original) == old_hash


    _check_fork_after_transform_edit(folder / "changed transform")


def _check_fork_after_transform_edit(folder):
    from contextlib import closing
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.plot_transforms import builtin_executor
    from sciplot_core.project_lifecycle.relocation import export_project_bundle
    from sciplot_core.project_store import FileProjectStore
    from test_figure_document import request_for_figure

    folder.mkdir()
    root = folder / "project"
    root.mkdir()
    store = FileProjectStore(root)
    store.snapshot(import_legacy=True)
    request = request_for_figure(folder)
    binding = request["data_binding"]
    binding["transforms"] = [{"id": "scale", "kind": "scale", "inputs": ["raw:A"], "output": "scaled",
                              "parameters": {"columns": ["column:1"], "factor": 1},
                              "executor": builtin_executor("scale"), "determinism": "deterministic"}]
    for side in ("x", "y"):
        binding["slots"]["modulus"][side]["source_id"] = "scaled"
    for layer in request["template_definition"]["figure_spec"]["views"][0]["layers"]:
        layer["dataset_id"] = "scaled"
    with closing(PlotService()) as service:
        created = service.create(request, project=root)
        plot_id = created["plot_id"]
        revised = service.patch(Path(created["plot"]), {"plot_id": plot_id, "base_revision": 0,
            "intent_class": "scientific", "idempotency_key": "double-selected-column",
            "changes": [{"op": "set", "target": ["transform:scale"], "property": "transform.parameters",
                         "value": {"columns": ["column:1"], "factor": 2}}]})
        assert revised["revision"] == 1 and revised["scientific_hash"] != created["scientific_hash"]
        archive = folder / "saved.sciplot"
        export_project_bundle(root, archive, single_file=True)
        before = archive.read_bytes()
        opened = service.open(archive, plot_id, description={"scope": "summary"})
        out = folder / "revised.sciplot"
        args = {**_save_as_target(archive), "selection": {"revisions": [opened["revision_token"]]}}
        plan = save_project_file_as(archive, out, **args)
        assert not out.exists()
        copied = save_project_file_as(archive, out, approve_plan=plan["plan_id"], **args)
        with project_file_figure(out, copied["figures"][0]["plot_id"]) as (_, owner, doc):
            assert doc["revision"] == 0 and doc["scientific_hash"] == revised["scientific_hash"]
            assert _coordinates(owner, doc)["y"] == [2., 10., 30.]
        whole = folder / "whole.sciplot"
        result = save_project_file_as(archive, whole, **_save_as_target(archive))
        with project_file_figure(whole, result["figures"][0]["plot_id"]) as (_, owner, doc):
            assert doc["scientific_hash"] == revised["scientific_hash"]
            assert _coordinates(owner, doc)["y"] == [2., 10., 30.]
        altered = folder / "changed old preview.sciplot"
        altered.write_bytes(before)
        with project_file_figure(altered, plot_id) as (session, owner, _):
            old_ir = owner.load_revision(owner.attachment.root, 0)["binding"]["ir_hash"]
            member, = [name for name in session.opened_member_hashes() if name.endswith(f"/artifacts/{old_ir}/preview.png")]
            (session.store.root / ".sciplot_store" / member).write_bytes(b"changed preview")
            session.save(expected_generation=session.opened_generation)
        unchanged = altered.read_bytes()
        refused = folder / "refused.sciplot"
        with pytest.raises(EngineError) as rejected:
            save_project_file_as(altered, refused, **_save_as_target(altered))
        assert rejected.value.reason_code == "project_file_save_as_unsupported"
        assert not refused.exists() and altered.read_bytes() == unchanged and archive.read_bytes() == before


def test_save_as_reports_unconfirmed_directory_sync_without_republishing(tmp_path, monkeypatch, capsys):
    from sciplot_core.cli import main
    from sciplot_core.project_lifecycle import project_file

    original, (figure,), _ = _seal_archive(tmp_path.resolve(), count=1)
    original_bytes = original.read_bytes()
    output = original.parent / "delivery"
    output.mkdir()
    target = output / "independent sample.sciplot"
    directory = output.stat()
    fsync = os.fsync
    sync_attempts = []

    def fail_published_directory_sync(fd):
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino) == (directory.st_dev, directory.st_ino):
            sync_attempts.append(target.stat().st_ino)
            raise OSError("directory sync failed after publication")
        return fsync(fd)

    args = ["project", "save-as-file", str(original), "--project-id", figure["project_id"],
            "--expected-generation", figure["generation"], "--out", str(target), "--json"]
    with monkeypatch.context() as local:
        local.setattr(project_file.os, "fsync", fail_published_directory_sync)
        exit_code = main(args)
    report = json.loads(capsys.readouterr().out)
    assert exit_code == 1 and report["reason_code"] == "project_file_save_as_unconfirmed", report
    assert report["repair"] == {"action": "inspect_project_file", "project_file": str(target)}
    assert sync_attempts == [target.stat().st_ino]
    with project_file_read_session(target) as fork:
        assert fork.project_id != figure["project_id"]
    copied = target.read_bytes()
    assert main(args) == 1
    assert json.loads(capsys.readouterr().out)["reason_code"] == "project_file_destination_exists"
    assert target.stat().st_ino == sync_attempts[0] and target.read_bytes() == copied
    assert list(output.iterdir()) == [target] and original.read_bytes() == original_bytes


def test_selected_page_save_as_checks_late_source_race_no_clobber_and_unconfirmed_receipt(tmp_path, monkeypatch, capsys):
    from contextlib import contextmanager
    from sciplot_core.cli import main
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.project_lifecycle import project_file

    original, (figure,), _ = _seal_archive(tmp_path.resolve(), count=1)
    saved_page = compose({"action": "archive-apply", "project_file": str(original), "page_id": "si",
                          "expected_revision": None, "operations": [
        {"op": "create_page", "name": "Supporting Information", "rows": 1, "columns": 1,
         "width_mm": 120, "height_mm": 75},
        {"op": "add_figure", "id": "curve", "plot_id": figure["plot_id"], "row": 0, "column": 0}]})
    selection = original.with_name("Selected page.json")
    selection.write_text(json.dumps({"page": {"page_id": "si", "expected_revision": saved_page["revision"]}}))
    output = original.parent / "deliveries"
    output.mkdir()

    def approved_args(target):
        pins = _save_as_target(original)
        args = ["project", "save-as-file", str(original), "--project-id", pins["expected_project_id"],
                "--expected-generation", pins["expected_generation"], "--out", str(target), "--selection", str(selection), "--json"]
        assert main(args) == 0
        plan = json.loads(capsys.readouterr().out)
        assert plan["status"] == "needs_approval" and not target.exists()
        return [*args, "--approve-plan", plan["plan_id"]]

    def reject(args, reason):
        assert main(args) == 1
        reply = json.loads(capsys.readouterr().out)
        assert reply["reason_code"] == reason, reply
        return reply

    original_bytes = original.read_bytes()
    real_candidate = project_file._candidate

    @contextmanager
    def late_candidate(*args, **kwargs):
        with real_candidate(*args, **kwargs) as (stage, candidate):
            if args[1] == stale:
                replacement = original.with_name("Atomic replacement.sciplot")
                replacement.write_bytes(original_bytes)
                replacement.replace(original)
            else:
                assert args[1] == occupied
                occupied.write_bytes(b"An output that arrived during serialization")
            yield stage, candidate

    stale, occupied = (output / f"{name}.sciplot" for name in ("stale", "occupied"))
    arguments = approved_args(stale)
    before = original.stat().st_ino
    with monkeypatch.context() as fault:
        fault.setattr(project_file, "_candidate", late_candidate)
        reject(arguments, "project_file_save_as_stale")
    assert original.stat().st_ino != before and original.read_bytes() == original_bytes
    assert not stale.exists() and not list(output.iterdir())

    arguments = approved_args(occupied)
    fence = original.stat().st_ino, original.read_bytes()
    with monkeypatch.context() as fault:
        fault.setattr(project_file, "_candidate", late_candidate)
        reject(arguments, "project_file_destination_exists")
    assert list(output.iterdir()) == [occupied] and occupied.read_bytes() == b"An output that arrived during serialization"
    assert (original.stat().st_ino, original.read_bytes()) == fence

    acknowledged = output / "saved but response lost.sciplot"
    arguments = approved_args(acknowledged)
    real_fsync, directory = os.fsync, output.stat()
    installed = []

    def lose_saved_ack(fd):
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino) == (directory.st_dev, directory.st_ino):
            installed.append(acknowledged.stat().st_ino)
            raise OSError("lost acknowledgement after installing selected page")
        return real_fsync(fd)

    with monkeypatch.context() as fault:
        fault.setattr(project_file.os, "fsync", lose_saved_ack)
        reply = reject(arguments, "project_file_save_as_unconfirmed")
    assert reply["repair"] == {"action": "inspect_project_file", "project_file": str(acknowledged)}
    assert installed == [acknowledged.stat().st_ino]
    copied = acknowledged.read_bytes()
    checked = compose({"action": "archive-inspect", "project_file": str(acknowledged), "page_id": "si"})
    assert checked["name"] == saved_page["name"] and checked["source_validation"] == "current"
    assert checked["revision"] == 0 and checked["layout"] == saved_page["layout"]
    reject(arguments, "project_file_destination_exists")
    assert installed == [acknowledged.stat().st_ino] and acknowledged.read_bytes() == copied
    assert (original.stat().st_ino, original.read_bytes()) == fence
    assert set(output.iterdir()) == {occupied, acknowledged}


def test_save_as_rejects_stale_occupied_and_opaque_archive(tmp_path):
    folder = tmp_path.resolve()
    archive, prior, _ = _seal_archive(folder)
    expected = {"expected_project_id": prior[-1]["project_id"], "expected_generation": prior[-1]["generation"]}
    before = archive.read_bytes()
    destination = folder / "copy.sciplot"
    with pytest.raises(EngineError) as stale:
        save_project_file_as(archive, destination, **{**expected, "expected_generation": prior[0]["generation"]})
    assert stale.value.reason_code == "project_file_save_as_stale" and not destination.exists()
    os.link(archive, destination)
    with pytest.raises(EngineError) as occupied:
        save_project_file_as(archive, destination, **expected)
    assert occupied.value.reason_code == "project_file_destination_exists"
    assert destination.read_bytes() == before
    destination.unlink()

    # Portable Store members outside the logical generation are also accounted for.
    with project_file_read_session(archive) as session:
        hidden = session.store.root / ".sciplot_store" / "native_work" / "retained.vsz"
        hidden.parent.mkdir()
        hidden.write_bytes(b"separately retained native run output")
        session.save(expected_generation=session.opened_generation)
    with pytest.raises(EngineError) as unhandled:
        save_project_file_as(archive, destination, **expected)
    assert unhandled.value.reason_code == "project_file_save_as_unsupported" and not destination.exists()
    archive.write_bytes(before)

    # A registered other project resource cannot be rebound to the copy.
    with project_file_read_session(archive) as session:
        name = "unhandled.pdf"
        scope = dict(expected_generation=session.opened_generation, read_set={name: None}, write_set=[name])
        session.store.reserve("opaque-fixture", "opaque-fixture", **scope)
        session.store.publish("opaque-fixture", "opaque-fixture", writes={name: b"%PDF-fixture"}, result={})
        opaque = session.save(expected_generation=session.store.snapshot()["generation"])
    source_bytes = archive.read_bytes()
    with pytest.raises(EngineError) as unsupported:
        save_project_file_as(archive, destination, **{**expected, "expected_generation": opaque.generation})
    assert unsupported.value.reason_code == "project_file_save_as_unsupported"
    assert not destination.exists() and archive.read_bytes() == source_bytes


def _save_layout(archive, first_id, second_id, *, expected_revision=None):
    panels = []
    for plot_id, placement in (
        (first_id, {"id": "top", "row": 0, "column": 0, "column_span": 2, "label": "G′"}),
        (second_id, {"id": "bottom", "row": 1, "column": 1}),
    ):
        with project_file_figure(archive, plot_id) as (session, _, document):
            panels.append({**placement, "source": {"kind": "archive_figure",
                           "binding": archive_figure_binding(session.project_id, document)}})
    return compose_archive({"action": "archive-save", "project_file": str(archive), "grid": {
        "rows": 2, "columns": 2, "width_mm": 192, "height_mm": 180, "gap_x_mm": 3, "gap_y_mm": 7,
    }, "panels": panels, "expected_revision": expected_revision})


def _inspect_layout(archive):
    return compose_archive({"action": "archive-inspect", "project_file": str(archive)})


def _save_as_target(archive):
    with project_file_read_session(archive) as session:
        return {"expected_project_id": session.project_id, "expected_generation": session.opened_generation}


def test_save_as_rebinds_current_layout_in_the_independent_baseline(tmp_path):
    original, figures, _ = _seal_archive(tmp_path.resolve(), count=2)
    first_id, second_id = (figure["plot_id"] for figure in figures[:2])
    _save_layout(original, first_id, second_id)
    _save_axis_revision(original, first_id, "Cooling temperature (C)")
    original_layout = _save_layout(original, first_id, second_id, expected_revision=0)
    assert original_layout["revision"] == 1
    original_bytes = original.read_bytes()
    # A delivered old PDF is independent of both the source and the copy.
    old_pdf = original.with_suffix(".pdf")
    old_pdf.write_bytes(b"%PDF-fixture-for-untouched-output")

    copied = original.with_name("independent layout.sciplot")
    result = save_project_file_as(original, copied, **_save_as_target(original))
    assert original.read_bytes() == original_bytes
    mapping = {item["original"]["plot_id"]: item["plot_id"] for item in result["figures"]}
    assert len(mapping) == len(figures) and not (mapping.keys() & set(mapping.values()))
    clone_layout = _inspect_layout(copied)
    assert clone_layout["source_validation"] == "current" and clone_layout["revision"] == 0
    assert clone_layout["project_id"] == result["project_id"] != original_layout["project_id"]
    for key in ("layout", "resolved_layout"):
        assert clone_layout[key] == original_layout[key]
    for old, new in zip(original_layout["panels"], clone_layout["panels"], strict=True):
        assert {k: v for k, v in new.items() if k != "source"} == {k: v for k, v in old.items() if k != "source"}
        original_binding = old["source"]["binding"]
        assert new["source"]["binding"] == {**original_binding, "project_id": result["project_id"],
                                            "plot_id": mapping[original_binding["plot_id"]], "revision": 0}
    with project_file_read_session(copied) as session:
        assert session.store.snapshot()["sequence"] == 1

    _save_axis_revision(copied, mapping[first_id], "Independent temperature (C)")
    assert _inspect_layout(copied)["source_validation"] == "stale"
    assert _inspect_layout(original)["source_validation"] == "current"
    assert original.read_bytes() == original_bytes
    assert old_pdf.read_bytes() == b"%PDF-fixture-for-untouched-output"


def test_save_as_rejects_stale_and_malformed_layout_without_a_destination(tmp_path):
    original, figures, _ = _seal_archive(tmp_path.resolve(), count=2)
    first_id, second_id = (figure["plot_id"] for figure in figures[:2])
    _save_layout(original, first_id, second_id)
    _save_axis_revision(original, first_id, "Edited after layout")
    destination = original.with_name("must not appear.sciplot")
    before = original.read_bytes()
    with pytest.raises(EngineError, match="explicitly rebind") as stale:
        save_project_file_as(original, destination, **_save_as_target(original))
    assert stale.value.reason_code == "project_file_save_as_unsupported"
    assert not destination.exists() and original.read_bytes() == before

    with project_file_read_session(original) as session:
        files = session.store.snapshot()["files"]
        name = ARCHIVE_LAYOUT_MEMBER
        scope = dict(expected_generation=session.opened_generation,
                     read_set={name: files[name]["sha256"]}, write_set=[name])
        session.store.reserve("malformed-layout", "malformed-layout", **scope)
        session.store.publish("malformed-layout", "malformed-layout", writes={name: b"{}"}, result={})
        session.save(expected_generation=session.store.snapshot()["generation"])
    before = original.read_bytes()
    with pytest.raises(EngineError, match="layout is not valid") as invalid:
        save_project_file_as(original, destination, **_save_as_target(original))
    assert invalid.value.reason_code == "project_file_save_as_unsupported"
    assert not destination.exists() and original.read_bytes() == before

def _save_mixed_layout(original, figures):
    asset = original.with_name("synthetic panel.png")
    Image.new("RGB", (32, 24), (42, 99, 160)).save(asset)
    payload = asset.read_bytes()
    project_id = figures[0]["project_id"]
    with project_file_figure(original, figures[0]["plot_id"]) as (_, _, figure):
        native = {"kind": "archive_figure", "binding": archive_figure_binding(project_id, figure)}
    imported = {"kind": "archive_asset_import", "binding": {
        "path": str(asset), "expected_sha256": sha256(payload).hexdigest(),
    }}
    report = compose_archive({"action": "archive-save", "project_file": str(original), "grid": {
        "rows": 1, "columns": 3, "width_mm": 192, "height_mm": 60,
    }, "panels": [{"id": name, "row": 0, "column": column, "source": source}
                  for column, (name, source) in enumerate((("native", native), ("image", imported), ("repeat", imported)))],
                              "expected_revision": None})
    asset.unlink()
    return report, payload


def test_save_as_copies_one_sealed_asset_for_multiple_mixed_panels(tmp_path):
    original, figures, _ = _seal_archive(tmp_path.resolve(), count=1)
    original_layout, payload = _save_mixed_layout(original, figures)
    from sciplot_core.panel_assembly.service import compose

    def page(project, action, **options):
        return compose({"action": action, "project_file": str(project), "page_id": "si", **options})

    named = page(original, "archive-apply", expected_revision=None, operations=[
        {"op": "create_page", "name": "Supporting Information", "rows": 1, "columns": 2,
         "width_mm": 120, "height_mm": 70},
        {"op": "add_figure", "id": "native", "plot_id": figures[0]["plot_id"], "row": 0, "column": 0},
        {"op": "add_asset", "id": "image", "source": original_layout["panels"][1]["source"], "row": 0, "column": 1},
    ])
    before = original.read_bytes()
    copied = original.with_name("mixed copy.sciplot")
    target = _save_as_target(original)
    result = _cli("project", "save-as-file", original, "--project-id", target["expected_project_id"],
                  "--expected-generation", target["expected_generation"], "--out", copied)
    assert result["project_id"] != figures[0]["project_id"] and not result["history_copied"]
    clone_layout = _inspect_layout(copied)
    copied_page = page(copied, "archive-inspect")
    assert copied_page["layout"] == named["layout"] and copied_page["name"] == named["name"]
    assert copied_page["source_validation"] == "current" and copied_page["revision"] == 0
    assert copied_page["panels"][0]["source"] == clone_layout["panels"][0]["source"]
    assert copied_page["panels"][1] == named["panels"][1]
    assert clone_layout["source_validation"] == "current" and clone_layout["revision"] == 0
    assert clone_layout["panels"][0]["source"]["binding"]["plot_id"] == result["figures"][0]["plot_id"]
    assert clone_layout["panels"][1:] == original_layout["panels"][1:]
    name = asset_member_name(sha256(payload).hexdigest())
    with project_file_read_session(copied) as session:
        assert [key for key in session.store.snapshot()["files"] if key.startswith(".sciplot_assembly/assets/")] == [name]
        assert session.store.read_bytes(name, generation=session.opened_generation) == payload
        assert session.store.snapshot()["sequence"] == 1

    # Committed staging views from the first copy don't block another independent copy.
    another = original.with_name("second mixed copy.sciplot")
    save_project_file_as(copied, another, **_save_as_target(copied))
    assert _inspect_layout(another)["panels"][1:] == clone_layout["panels"][1:]
    assert page(another, "archive-inspect")["source_validation"] == "current"
    assert original.read_bytes() == before


@pytest.mark.parametrize("invalid", ["missing", "changed", "unreferenced"])
def test_save_as_refuses_invalid_asset_inventory(tmp_path, invalid):
    original, figures, _ = _seal_archive(tmp_path.resolve(), count=1)
    _, payload = _save_mixed_layout(original, figures)
    name = asset_member_name(sha256(payload).hexdigest())
    with project_file_read_session(original) as session:
        known = session.store.snapshot()["files"]
        data = b"unbound bytes"
        if invalid == "unreferenced":
            name = asset_member_name(sha256(data).hexdigest())
        scope = dict(expected_generation=session.opened_generation,
                     read_set={name: known.get(name, {}).get("sha256")}, write_set=[name])
        session.store.reserve("asset-fixture", "asset-fixture", **scope)
        session.store.publish("asset-fixture", "asset-fixture", writes={name: None if invalid == "missing" else data}, result={})
        session.save(expected_generation=session.store.snapshot()["generation"])

    before = original.read_bytes()
    refused = original.with_name("must not appear.sciplot")
    with pytest.raises(EngineError) as rejected:
        save_project_file_as(original, refused, **_save_as_target(original))
    assert rejected.value.reason_code == "project_file_save_as_unsupported"
    assert not refused.exists() and original.read_bytes() == before


@pytest.mark.comprehensive
def test_save_as_after_committed_series_preserves_both_sealed_sources(tmp_path):
    from contextlib import closing
    from shutil import copyfile

    from sciplot_core.plot_engine.content_store import resolve_document_content
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.plot_protocol.rpc import invoke
    from sciplot_core.project_lifecycle.context import repository_scope
    from test_project_file_add_series import _request, _source

    folder = tmp_path.resolve()
    original, figures, [original_source] = _seal_archive(folder, count=1)
    plot_id = figures[0]["plot_id"]
    incoming = _source(folder)
    incoming_bytes = incoming.read_bytes()
    with closing(PlotService()) as service:
        opened = service.open(original, plot_id)
        args = {"target": str(original), "request": _request(opened, incoming, sheet="Measured")}
        planned = invoke(service, "project.file-add-series", args)
        result = invoke(service, "project.file-add-series", {**args, "request": planned["apply_request"]})
        assert result["saved"] and result["revision"] == 1
    incoming.unlink()
    original_bytes = original.read_bytes()
    copied = folder / "both curves.sciplot"
    committed_hash = result["scientific_hash"]
    expected = {"expected_project_id": result["project_id"], "expected_generation": result["generation"]}
    result = _cli("project", "save-as-file", original, "--project-id", expected["expected_project_id"],
                  "--expected-generation", expected["expected_generation"], "--out", copied)
    [figure] = result["figures"]
    assert figure["plot_id"] != plot_id and figure["revision"] == 0
    reopened = _cli("plot", "open", copied, "--figure", figure["plot_id"], "--scope", "summary", "--direct")
    assert reopened["project_id"] == result["project_id"] != opened["project_id"]
    assert reopened["scientific_hash"] == committed_hash != opened["scientific_hash"]
    with project_file_figure(copied, figure["plot_id"]) as (session, owner, document):
        with repository_scope(owner), owner.query_scope(owner.attachment.root):
            content = resolve_document_content(owner.attachment.root, document)
        layers = figure_spec(content)["views"][0]["layers"]
        datasets = content["scientific"]["provenance"]["datasets"]
        assert [{axis: datasets[layer["dataset_id"]]["columns"][layer["mappings"][axis]]["values"]
                 for axis in ("x", "y")} for layer in layers] == [
            {"x": [66., 61., 53.], "y": [-.023, 0., -.016]},
            {"x": [50., 51., 53., 56.], "y": [-.9, .2, None, .4]},
        ]
        snapshot = session.store.snapshot()
        assert {session.store.resolve_source(identity, version).read_bytes()
                for identity, versions in snapshot["sources"].items() for version in versions} == {
            original_source, incoming_bytes,
        }

    altered = folder / "altered before evidence.sciplot"
    copyfile(original, altered)
    with project_file_read_session(altered) as session:
        [name] = [name for name in session.opened_member_hashes() if name.endswith("/before.png")]
        (session.store.root / ".sciplot_store" / name).write_bytes(b"not the transaction's recorded before image")
        session.save(expected_generation=session.opened_generation)
    refused = folder / "must not appear.sciplot"
    altered_bytes = altered.read_bytes()
    with pytest.raises(EngineError) as unbound:
        save_project_file_as(altered, refused, **expected)
    assert unbound.value.reason_code == "project_file_save_as_unsupported" and not refused.exists()
    assert original.read_bytes() == original_bytes and altered.read_bytes() == altered_bytes


@pytest.mark.comprehensive
def test_page_fork_captures_distinct_sealed_revisions_and_reuses_exact_duplicate(tmp_path, monkeypatch):
    from collections import Counter
    from contextlib import closing
    from sciplot_core.panel_assembly.archive import read_selected_page
    from sciplot_core.panel_assembly.service import compose
    from sciplot_core.plot_engine.service import PlotService
    from sciplot_core.project_lifecycle.project_file_fork_members import (
        _copy_sources, capture_page_fork_members, prepare_forked_member,
    )
    from sciplot_core.project_store.repository import FileProjectStore
    from test_archive_saved_page_selection import _page, _read

    folder = tmp_path.resolve()
    raw = folder / "Runs.csv"
    before_bytes = b"Temperature,Heat Flow\nC,W/g\nE1,E1\n0,.31\n5,.5\n5,\n10,.15\n"
    after_bytes = before_bytes.replace(b".31", b".76")
    raw.write_bytes(before_bytes)
    source = folder / "Figure project.sciplot"
    created = project_file_create_xy(source, _ordinary_request(raw), capabilities=COMPATIBILITY_CAPABILITIES)
    plot_id = created["plot_id"]
    _page([plot_id, plot_id], "article", source)
    corrected = folder / "Corrected Runs.csv"
    corrected.write_bytes(after_bytes)
    with closing(PlotService()) as service:
        opened = service.open(source, plot_id)
        layer, = [key for key, target in opened["edit_targets"].items() if target["kind"] == "layer"]
    request = folder / "replace.json"
    request.write_text(json.dumps({"mode": "plan", "plot_id": plot_id, "base_revision": 0,
        "expected_generation": opened["generation"], "source": str(corrected), "x_column": 0, "y_column": 1,
        "replace_layer": layer}))
    planned = _cli("plot", "replace-series-source", source, "--request", request, "--direct")
    request.write_text(json.dumps(planned["apply_request"]))
    applied = _cli("plot", "replace-series-source", source, "--request", request, "--direct")
    assert applied["revision"] == 1
    third_bytes = before_bytes.replace(b".31", b".93")
    raw.write_bytes(third_bytes)
    other = _ordinary_request(raw)
    other["idempotency_key"] = "separate-run-same-locator"
    added = project_file_append_xy(source, other, expected_generation=applied["generation"],
                                   capabilities=COMPATIBILITY_CAPABILITIES)
    other_plot = added["plot_id"]
    saved = compose({"action": "archive-apply", "project_file": str(source), "page_id": "article",
        "expected_revision": 0, "operations": [{"op": "set_grid", "rows": 1, "columns": 4},
            {"op": "add_figure", "id": "current", "plot_id": plot_id, "row": 0, "column": 2},
            {"op": "add_figure", "id": "other", "plot_id": other_plot, "row": 0, "column": 3}]})
    moved = source.rename(folder / "Moved original.sciplot")
    raw.unlink()
    corrected.unlink()
    before = moved.read_bytes(), moved.stat().st_ino
    scope = _read(moved, saved, _save_as_target(moved)["expected_generation"], source_policy="exact_saved_bindings")
    versions = {sha256(data).hexdigest(): data for data in (before_bytes, after_bytes, third_bytes)}
    with read_selected_page(scope) as (session, page), session.store._validation_window():
        with monkeypatch.context() as local:
            def no_source_view(*args, **kwargs):
                pytest.fail("Selecting or copying an original should not project or read a physical source view.")

            local.setattr(FileProjectStore, "resolve_source", no_source_view)
            captures = capture_page_fork_members(session, page)
            assert page.selected["curve:0"] is page.selected["curve:1"]
            assert [(item.revision.plot_id, item.revision.revision) for _, item in captures] == [(plot_id, 0), (plot_id, 1), (other_plot, 0)]
            snapshot = session.store.observe_members(projection=False).selected
            selected = {}
            for _, item in captures:
                bound, = item.document["scientific"]["data_sources"]
                alias, version = bound["source_id"], bound["sha256"]
                assert bound["path"] in {str(raw), str(corrected)} and version in versions
                identity, = [i for i, variants in snapshot["sources"].items() if (entry := variants.get(version))
                              and (alias == i or alias in entry.get("aliases", ()))]
                selected[identity, version] = {alias}
            assert Counter(identity for identity, _ in selected).most_common(1)[0][1] == 2
            originals, aliases = _copy_sources(session, snapshot, "synthetic destination", selected=selected)
            assert len(originals) == len(aliases) == 3
            assert {item.version: item.data for item in originals} == versions
        # A retained exact-looking witness cannot borrow the newer generation
        # when its original generation is not reachable.
        historical = page.selected["curve:0"]
        envelope = {**historical.envelope, "binding": {**historical.envelope["binding"],
                    "_semantic_project_generation": "0" * 32}}
        invalid = page._replace(selected={**page.selected, "curve:0": historical._replace(envelope=envelope)})
        with pytest.raises(EngineError) as rejected:
            capture_page_fork_members(session, invalid)
        assert rejected.value.reason_code == "project_file_save_as_unsupported"
        assert "exact sealed original version" in str(rejected.value)

    # Actual same retained-IR preparation under the existing new Store owner.
    destination = folder / "new project"
    destination.mkdir()
    store = FileProjectStore(destination)
    fresh = store.snapshot(import_legacy=True)
    new_ids = set()
    for _, captured in captures:
        declaration, = captured.document["scientific"]["data_sources"]
        source_version = next(item for item in originals if item.version == declaration["sha256"])
        attachment, document, writes = prepare_forked_member(store, fresh, f"variant:{captured.revision.plot_id}:{captured.revision.revision}",
            captured, (source_version,), capabilities=COMPATIBILITY_CAPABILITIES)
        assert document["plot_id"] == attachment.entry["plot_id"] != plot_id
        assert document["revision"] == 0 and any(name.endswith("/head.json") for name in writes)
        assert document["scientific"] == captured.document["scientific"]
        assert document["presentation"] == captured.document["presentation"]
        new_ids.add(document["plot_id"])
    assert len(new_ids) == 3 and len({item.ir_hash for _, item in captures}) == 3
    assert (moved.read_bytes(), moved.stat().st_ino) == before
