"""Relocation-safe typed edits publish through the public transports."""

from contextlib import closing
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

import pytest

from sciplot_core._paths import REPO_ROOT
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.plot_protocol.paths import read_owner
from sciplot_core.project_lifecycle import project_file
from sciplot_core.project_lifecycle.attachment_index import INDEX, Attachment, encode, read_index
from sciplot_core.project_lifecycle.context import transaction_path
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, create_project_file, open_project_file
from sciplot_core.project_store.repository import FileProjectStore


def _write_fixture_resources(store, name, writes):
    snapshot = store.snapshot()
    read_set = {path: snapshot["files"].get(path, {}).get("sha256") for path in writes}
    store.reserve(name, name, expected_generation=snapshot["generation"], read_set=read_set, write_set=sorted(writes))
    store.publish(name, name, writes=writes, result={})


@pytest.mark.comprehensive
def test_relocated_project_file_axis_edit_is_saved_once_through_cli_and_daily_mcp(tmp_path, monkeypatch, isolated_qt_runtime):
    import anyio
    from mcp import Client
    from mcp.client.stdio import stdio_client
    from socket_fixture_helpers import socket_directory
    from test_figure_document import request_for_figure
    from test_mcp_stdio import _parameters

    root = tmp_path.resolve()
    original = root / "original"
    original.mkdir()
    project = original / "project"
    project.mkdir()
    store = FileProjectStore(project)
    store.snapshot(import_legacy=True)
    request = request_for_figure(original)
    raw = (original / "figure.csv").read_bytes()
    with closing(PlotService()) as service:
        saved = service.create(request, project=project)
        assert saved["ready_to_use"], saved
    # Model the Store's immutable initial publication, as retained when importing
    # an attached figure. Its still-valid bytes must survive a newer edit.
    index = read_index(store)
    [entry] = index["attachments"].values()
    attachment = Attachment(store, entry)
    original_cache = (attachment.cache / "state" / "export-cache.json").read_bytes()
    archived = attachment.logical(attachment.root / "archive" / "export-cache.json")
    entry["archived_derivatives"]["export-cache.json"] = archived
    _write_fixture_resources(store, "initial-export-fixture", {INDEX: encode(index), archived: original_cache})
    snapshot = store.snapshot()
    archive = original / "模量数据.sciplot"
    initial = create_project_file(archive, store, expected_generation=snapshot["generation"])
    folder = root / "移入 (测试)"
    folder.mkdir()
    moved = archive.rename(folder / "新料.sciplot")
    shutil.rmtree(original)
    scratch = root / "scratch"
    scratch.mkdir()
    env = {**os.environ, "TMPDIR": str(scratch), "SCIPLOT_PYTHON": sys.executable,
           "MPLCONFIGDIR": str(root / "mpl")}
    intent = {"mode": "apply", "plot_id": saved["plot_id"], "base_revision": 0,
              "idempotency_key": "test-axis", "property": "axis.label",
              "target_id": "axis:xb", "value": "Frequency, Hz"}
    request_json = root / "intent.json"

    def cli(operation, *args, code=0):
        run = subprocess.run(
            [str(REPO_ROOT / "skill/scripts/sciplot"), "plot", operation, *map(str, args), "--direct", "--json"],
            env=env, cwd=root, capture_output=True, text=True, timeout=90, check=False,
        )
        assert run.returncode == code, run.stdout + run.stderr
        assert not list(scratch.iterdir())
        assert str(scratch) not in run.stdout
        return json.loads(run.stdout)

    request_json.write_text(json.dumps({**intent, "mode": "plan"}))
    plan = cli("intent", moved.relative_to(root), "--request", request_json)
    assert not plan["saved"] and plan["project_file"] == str(moved) and plan["status"] == "ready"
    assert plan["before"] == "Frequency (Hz)" and plan["after"] == intent["value"]
    assert file_sha256(moved) == initial.sha256

    bound_intent = plan["apply_request"]
    assert {key: bound_intent[key] for key in intent} == intent
    assert bound_intent["expected_project_id"] == initial.project_id

    with socket_directory(prefix="sp-file-edit-", dir="/tmp") as directory:
        socket = Path(directory) / "engine.sock"
        parameters = _parameters(cli=True, profile="daily")
        parameters.env = {**(parameters.env or {}), **env, "SCIPLOT_ENGINE_SOCKET": str(socket)}

        async def check_mcp():
            async with Client(stdio_client(parameters, errlog=sys.__stderr__), read_timeout_seconds=90) as client:
                wrong_project = await client.call_tool("sciplot_plot_intent", {"plot": str(moved),
                    "request": {**bound_intent, "expected_project_id": "different-project"}})
                assert wrong_project.is_error
                assert wrong_project.structured_content["error"]["code"] == "project_file_identity_conflict"
                assert file_sha256(moved) == initial.sha256

                reply = await client.call_tool("sciplot_plot_intent", {"plot": str(moved), "request": bound_intent})
                assert not reply.is_error, reply.content
                assert str(scratch) not in str(reply.structured_content)
                from sciplot_core.plot_engine.contracts import archive_intent_lookup_request

                lookup = archive_intent_lookup_request(bound_intent)
                confirmed = await client.call_tool("sciplot_plot_resume", {"plot": str(moved), "request": lookup})
                assert not confirmed.is_error, confirmed.content
                assert confirmed.structured_content == {**reply.structured_content, "status": "already_saved"}
                rejected = await client.call_tool("sciplot_plot_resume", {"plot": str(moved),
                    "request": {**lookup, "expected_project_id": "different-project"}})
                assert rejected.is_error and rejected.structured_content["error"]["code"] == "project_file_identity_conflict"
                return reply.structured_content

        try:
            result = anyio.run(check_mcp)
        finally:
            if socket.exists():
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)

    opened = cli("open", moved, "--figure", saved["plot_id"])
    assert result == {"revision_token": opened["revision_token"], "kind": "sciplot_project_file_intent", "version": 1, "status": "saved", "saved": True,
                      "project_file": str(moved), "project_id": initial.project_id, "plot_id": saved["plot_id"],
                      "idempotency_key": "test-axis", "revision": 1, "current_revision": 1,
                      "scientific_hash": saved["scientific_hash"], "presentation_hash": result["presentation_hash"]}
    assert result["presentation_hash"] != saved["presentation_hash"]
    published = file_sha256(moved)
    assert published != initial.sha256

    request_json.write_text(json.dumps(bound_intent))
    assert cli("intent", moved, "--request", request_json) == {**result, "status": "already_saved"}
    request_json.write_text(json.dumps({**intent, "value": "Wrong edit"}))
    assert cli("intent", moved, "--request", request_json, code=1)["reason_code"] == "document_idempotency_conflict"
    request_json.write_text(json.dumps({**intent, "idempotency_key": "new-stale-key"}))
    assert cli("intent", moved, "--request", request_json, code=1)["reason_code"] == "document_revision_conflict"
    assert opened["revision"] == 1 and opened["scientific_hash"] == saved["scientific_hash"]
    assert opened["presentation_hash"] == result["presentation_hash"]

    with open_project_file(moved, workspace_parent=scratch) as session:
        [(source_id, versions)] = session.store.snapshot()["sources"].items()
        [version] = versions
        assert session.store.resolve_source(source_id, version).read_bytes() == raw
    with project_file_figure(moved, saved["plot_id"]) as (_session, owner, document):
        attached = owner.attachment.root
        journal = owner.read(transaction_path(attached, intent["idempotency_key"]))
        assert journal["phase"] == "complete" and journal["document"] == document
        assert journal["export_deferred"] is True and "export" not in journal
        assert journal["review"]["scientific_audit"]["status"] == "passed"
        assert not owner.runtime_path(attached / "export-cache.json").exists()
        assert owner.exists(attached / "export-cache.json")
        assert owner.attachment.store.read_bytes(archived) == original_cache
    assert not original.exists() and not list(scratch.iterdir())
    assert list(folder.iterdir()) == [moved] and file_sha256(moved) == published

    no_op = {**intent, "idempotency_key": "same-title", "base_revision": 1}
    request_json.write_text(json.dumps(no_op))
    unchanged = cli("intent", moved, "--request", request_json)
    assert unchanged["revision"] == 1 and unchanged["presentation_hash"] == result["presentation_hash"]
    published = file_sha256(moved)
    assert cli("intent", moved, "--request", request_json) == {**unchanged, "status": "already_saved"}
    assert file_sha256(moved) == published

    output = root / "current handoff"
    delivery = cli("export", moved, "--output-dir", output, "--plot-id", saved["plot_id"],
                   "--revision", "1", "--tiff")
    assert delivery["revision"] == 1 and delivery["scientific_hash"] == saved["scientific_hash"]
    assert delivery["presentation_hash"] == result["presentation_hash"]
    files = {entry["format"]: Path(entry["path"]) for entry in delivery["exports"]}
    assert set(files) == {"pdf", "tiff_300"} and files["pdf"].read_bytes().startswith(b"%PDF-")
    from PIL import Image

    with Image.open(files["tiff_300"]) as raster:
        assert raster.info["dpi"] == pytest.approx((300, 300), abs=.1)
    assert file_sha256(moved) == published

    for bad_cache in ("current", "archived"):
        unready = root / f"unready-{bad_cache}.sciplot"
        with project_file_figure(moved, saved["plot_id"]) as (session, owner, _document):
            attached = owner.attachment.root
            cache = owner.runtime_path(attached / "export-cache.json")
            assert not cache.exists()
            record = json.loads(original_cache)
            record["export"]["publication_qa"]["status"] = "failed"
            if bad_cache == "current":
                record["export"]["ir_hash"] = owner.load_head(attached)["binding"]["ir_hash"]
                cache.write_bytes(encode(record))
            else:
                _write_fixture_resources(session.store, "failed-archive-fixture", {archived: encode(record)})
            generation = session.store.snapshot()["generation"]
            unready_saved = create_project_file(unready, session.store, expected_generation=generation)
        destination = root / f"no retry {bad_cache}"
        with closing(PlotService()) as service, monkeypatch.context() as fault:
            fault.setattr(service, "_export", lambda *_: pytest.fail("An invalid cache must not rebuild."))
            with pytest.raises(EngineError) as failed:
                service.export(unready, handoff={"output_dir": str(destination), "plot_id": saved["plot_id"],
                                                "revision": 1, "formats": ["pdf"]})
            assert failed.value.reason_code == "figure_handoff_publication_unready"
        assert not destination.exists() and file_sha256(unready) == unready_saved.sha256

    next_intent = {**intent, "base_revision": 1, "idempotency_key": "second-axis", "value": "Frequency / Hz"}
    true_publish = project_file._publish

    def refuse_replace(*args, **kwargs):
        raise OSError("publication stopped before replace")

    def lose_ack(path, stage, candidate, baseline, **kwargs):
        true_publish(path, stage, candidate, baseline, **kwargs)
        raise ProjectFileSaveUnconfirmed(candidate.receipt)

    with closing(PlotService()) as service, monkeypatch.context() as fault:
        fault.setattr(project_file, "_publish", refuse_replace)
        with pytest.raises(EngineError) as refused:
            service.intent(moved, next_intent)
        assert refused.value.reason_code == "project_file_save_failed"
        assert file_sha256(moved) == published and cli("open", moved)["revision"] == 1

        fault.setattr(project_file, "_publish", lose_ack)
        with pytest.raises(EngineError) as unconfirmed:
            service.intent(moved, next_intent)
        assert unconfirmed.value.reason_code == "project_file_save_unconfirmed"
        assert unconfirmed.value.repair["idempotency_key"] == next_intent["idempotency_key"]
        assert unconfirmed.value.repair["revision"] == 2
        observed = file_sha256(moved)
        assert observed != published
        recovered = unconfirmed.value.repair["next_step"]
        assert recovered["action"] == "plot.resume"
        assert recovered["request"]["expected_project_id"] == initial.project_id
        assert recovered["request"]["expected_revision"] == opened["revision_token"]
        request_json.write_text(json.dumps(recovered["request"]))
        receipt = cli("resume", moved, "--request", request_json)
        assert receipt["status"] == "already_saved" and receipt["revision"] == 2
        assert file_sha256(moved) == observed
        request_json.write_text(json.dumps(next_intent))
        retry = cli("intent", moved, "--request", request_json)
        assert retry["status"] == "already_saved" and retry["revision"] == 2
        assert file_sha256(moved) == observed
    assert cli("open", moved)["revision"] == 2
    assert list(folder.iterdir()) == [moved]


@pytest.mark.comprehensive
def test_relocated_semantic_xy_can_save_twice_across_installations(tmp_path):
    import anyio
    from mcp import Client
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _parameters

    original = tmp_path.resolve() / "original analysis"
    original.mkdir()
    source = original / "experiment.csv"
    raw = b"Temperature,Heat Flow\nC,W/g\nSample,Sample\n66,-0.023\n61,0.008\n61,\n53,-0.016\n"
    source.write_bytes(raw)
    reference = original / "reference.csv"
    reference_raw = b"Temperature,Heat Flow\nC,W/g\nReference,Reference\n66,0.026\n60,0.010\n53,-0.013\n"
    reference.write_bytes(reference_raw)
    # Run the producer and first edit from a genuinely distinct, byte-identical
    # source installation. No old paths or user project will exist on the second edit.
    old_install = tmp_path / "prior installation"
    old_source = old_install / "src"
    shutil.copytree(REPO_ROOT / "src/sciplot_core", old_source / "sciplot_core",
                    ignore=shutil.ignore_patterns("__pycache__"))
    # The public startup guard must be owned by the same installation as its package.
    old_wrapper = old_install / "skill/scripts/sciplot"
    old_wrapper.parent.mkdir(parents=True)
    shutil.copy2(REPO_ROOT / "skill/scripts/sciplot", old_wrapper)
    env = {**os.environ, "SCIPLOT_REPO": str(REPO_ROOT), "SCIPLOT_SOURCE_ROOT": str(REPO_ROOT / "src"),
           "SCIPLOT_PYTHON": sys.executable, "MPLCONFIGDIR": str(tmp_path / "mpl")}

    def cli(*args, previous=False, code=0):
        run = subprocess.run(
            [str(old_wrapper if previous else REPO_ROOT / "skill/scripts/sciplot"), *map(str, args), "--json"],
            env={**env, **({"SCIPLOT_REPO": str(old_install), "SCIPLOT_SOURCE_ROOT": str(old_source)}
                          if previous else {})},
            cwd=tmp_path, capture_output=True, text=True, timeout=120, check=False,
        )
        assert run.returncode == code, run.stdout + run.stderr
        return json.loads(run.stdout)

    request = original / "plot.json"
    request.write_text(json.dumps({"version": 1, "action": "create", "sources": [str(source), str(reference)],
                                   "intent": {"x": {"quantity": "temperature"}, "y": {"quantity": "heat_flow"},
                                              "labels": ["Selected", "Reference"]},
                                   "out": str(original / "delivery"), "formats": ["pdf"]}))
    created = cli("task", "start", "--request", request, "--task-dir", original / "task", previous=True)
    assert created["status"] == "complete" and created["scientific_presentation"]["rule_id"] == "ordinary_xy"
    saved = created["result"]
    archive = original / "thermal.sciplot"
    packed = cli("project", "bundle-export", created["project"], "--out", archive, "--single-file", previous=True)
    target = tmp_path / "thermal.sciplot"
    archive.rename(target)
    shutil.rmtree(original)
    request = tmp_path / "edit.json"
    before = saved

    for revision, title in enumerate(("Acquisition temperature (C)", "Cooling temperature (C)"), 1):
        request.write_text(json.dumps({"mode": "apply", "plot_id": saved["plot_id"], "base_revision": revision - 1,
                                       "idempotency_key": f"edit-{revision}", "property": "axis.label",
                                       "target_id": "axis:x", "value": title}))
        applied = cli("plot", "intent", target, "--request", request, "--direct", previous=revision == 1)
        assert applied["status"] == "saved" and applied["revision"] == revision
        assert applied["project_id"] == packed["project_id"] and applied["plot_id"] == saved["plot_id"]
        assert applied["scientific_hash"] == saved["scientific_hash"]
        assert applied["presentation_hash"] != before["presentation_hash"]
        with project_file_figure(target, saved["plot_id"]) as (session, owner, document):
            attached = owner.attachment.root
            previous_head = owner.load_revision(attached, revision - 1)
            assert previous_head["document"]["presentation_hash"] == before["presentation_hash"]
            assert document["revision"] == revision
            pins = owner.read(attached / "revisions" / f"{revision:08d}.json")["binding"]["fingerprint"]["files"]
            assert any(Path(name).is_relative_to(old_source) for name in pins) == (revision == 1)
            assert sorted(session.store.resolve_source(source_id, version).read_bytes()
                          for source_id, versions in session.store.snapshot()["sources"].items()
                          for version in versions) == sorted([raw, reference_raw])
        before = applied
        if revision == 1:
            shutil.rmtree(old_install)
    assert not source.exists() and not old_install.exists()
    current = cli("plot", "open", target, "--direct")
    assert current["revision"] == 2 and current["edit_targets"]["axis:x"]["label"] == title
    assert current["scientific_hash"] == saved["scientific_hash"] and current["plot_id"] == saved["plot_id"]

    targets = {item["label"]: identifier for identifier, item in current["edit_targets"].items()
               if "style.line.color" in item["properties"]}
    assert set(targets) == {"Selected", "Reference"}
    color = "#ab147c"
    intent = {"mode": "apply", "plot_id": current["plot_id"], "base_revision": current["revision"],
              "idempotency_key": "selected-color", "property": "style.line.color",
              "target_id": targets["Selected"], "value": color}
    original_archive = file_sha256(target)
    request.write_text(json.dumps({**intent, "mode": "plan"}))
    plan = cli("plot", "intent", target, "--request", request, "--direct")
    assert plan["status"] == "ready" and not plan["saved"] and file_sha256(target) == original_archive
    assert plan["target"] == {"id": targets["Selected"], "kind": "layer", "label": "Selected"}
    assert plan["before"] != color and plan["after"] == color

    with socket_directory(prefix="sp-file-color-", dir="/tmp") as directory:
        socket = Path(directory) / "engine.sock"
        parameters = _parameters(cli=True, profile="daily")
        parameters.env = {**(parameters.env or {}), **env, "SCIPLOT_ENGINE_SOCKET": str(socket)}

        async def apply_color():
            async with Client(parameters, read_timeout_seconds=90) as client:
                opened = await client.call_tool("sciplot_project_open", {"target": str(target)})
                assert not opened.is_error and opened.structured_content == current
                result = await client.call_tool("sciplot_plot_intent", {"plot": str(target), "request": intent})
                assert not result.is_error, result.content
                return result.structured_content

        try:
            changed = anyio.run(apply_color)
        finally:
            if socket.exists():
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)

    assert changed["status"] == "saved" and changed["revision"] == 3
    assert changed["scientific_hash"] == saved["scientific_hash"]
    assert changed["presentation_hash"] != current["presentation_hash"]
    with project_file_figure(target, current["plot_id"]) as (session, owner, document):
        attached = owner.attachment.root
        old = owner.load_revision(attached, 2)["document"]
        assert old["scientific"] == document["scientific"]
        expected = deepcopy(figure_spec(old))
        line, = [mark for view in expected["views"] for layer in view["layers"]
                 if layer["id"] == targets["Selected"] for mark in layer["marks"] if mark["type"] == "line"]
        assert line["id"] == plan["target_context"]["mark_id"]
        line["style"]["line_color"] = color
        assert figure_spec(document) == expected
        old_audit = owner.read(transaction_path(attached, "edit-2"))["review"]["scientific_audit"]
        new_audit = owner.read(transaction_path(attached, "selected-color"))["review"]["scientific_audit"]
        assert new_audit["status"] == "passed"
        assert {key: new_audit[key] for key in ("datasets", "layers", "scales")} == {
            key: old_audit[key] for key in ("datasets", "layers", "scales")}
        assert sorted(session.store.resolve_source(source_id, version).read_bytes()
                      for source_id, versions in session.store.snapshot()["sources"].items()
                      for version in versions) == sorted([raw, reference_raw])

    published = file_sha256(target)
    assert published != original_archive
    request.write_text(json.dumps(intent))
    assert cli("plot", "intent", target, "--request", request, "--direct") == {**changed, "status": "already_saved"}
    request.write_text(json.dumps({**intent, "idempotency_key": "stale-color", "value": "#112233"}))
    stale = cli("plot", "intent", target, "--request", request, "--direct", code=1)
    assert stale["reason_code"] == "document_revision_conflict"
    assert file_sha256(target) == published

    alias = "Selected (170 °C blend)"
    renamed = {**intent, "base_revision": 3, "idempotency_key": "selected-alias",
               "property": "series.display_label", "value": alias}
    request.write_text(json.dumps({**renamed, "mode": "plan"}))
    plan = cli("plot", "intent", target, "--request", request, "--direct")
    assert plan["status"] == "needs_review" and plan["before"] == "Selected" and plan["after"] == alias
    assert plan["before_preview"]["sha256"] != plan["preview"]["sha256"]
    assert file_sha256(target) == published
    request.write_text(json.dumps(renamed))
    assert cli("plot", "intent", target, "--request", request, "--direct", code=1)["reason_code"] == "plot_intent_plan_required"
    assert file_sha256(target) == published
    request.write_text(json.dumps(plan["apply_request"]))
    renamed_result = cli("plot", "intent", target, "--request", request, "--direct")
    assert renamed_result["status"] == "saved" and renamed_result["revision"] == 4
    assert renamed_result["scientific_hash"] == current["scientific_hash"]
    reopened = cli("plot", "open", target, "--direct")
    assert reopened["edit_targets"][targets["Selected"]]["label"] == alias
    assert reopened["edit_targets"][targets["Reference"]]["label"] == "Reference"
    with project_file_figure(target, current["plot_id"]) as (session, owner, after):
        attached = owner.attachment.root
        before = owner.load_revision(attached, 3)["document"]
        assert before["scientific"] == after["scientific"]
        assert figure_spec(before)["layout"] == figure_spec(after)["layout"]
        prior_review = owner.read(transaction_path(attached, "selected-color"))["review"]
        after_review = owner.read(transaction_path(attached, "selected-alias"))["review"]
        assert after_review["scientific_audit"]["status"] == "passed"
        assert after_review["scientific_audit"]["datasets"] == prior_review["scientific_audit"]["datasets"]
        assert sorted(session.store.resolve_source(source_id, version).read_bytes()
                      for source_id, versions in session.store.snapshot()["sources"].items()
                      for version in versions) == sorted([raw, reference_raw])

    props = ("style.point.marker", "style.point.marker_thin_factor", "style.point.marker_opacity")
    with closing(PlotService()) as service:
        for revision, prop, value in zip((4, 5, 6), props, ("diamond", 3, 0), strict=True):
            current = service.open(target)
            assert set(props) <= set(current["edit_targets"][targets["Selected"]]["properties"])
            style = {**intent, "base_revision": revision, "idempotency_key": f"point-edit-{revision}",
                     "property": prop, "value": value}
            original_archive = file_sha256(target)
            preview = service.intent(target, {**style, "mode": "plan"})
            assert preview["status"] == "ready" and preview["after"] == value
            assert preview["target_context"]["mark_id"] == targets["Selected"] + ":points"
            assert file_sha256(target) == original_archive
            committed = service.intent(target, style)
            assert committed["status"] == "saved" and committed["revision"] == revision + 1
            assert committed["scientific_hash"] == saved["scientific_hash"]

        from sciplot_core.archive_plot_view import archive_plot_view
        from sciplot_core.plot_backends.figure_marks import mark_path
        from sciplot_core.veusz_worker.document_edit import loaded_native_document

        with project_file_figure(target, saved["plot_id"]) as (session, owner, after):
            attached = owner.attachment.root
            before = owner.load_revision(attached, 4)["document"]
            assert before["scientific"] == after["scientific"]
            expected = deepcopy(figure_spec(before))
            selected = targets["Selected"]
            [view] = expected["views"]
            point, = [mark for layer in view["layers"] if layer["id"] == selected
                      for mark in layer["marks"] if mark["type"] == "point"]
            point["style"].update(marker="diamond", marker_thin_factor=3, marker_opacity=0)
            assert figure_spec(after) == expected  # Includes the entire line and the other series.
            prior_audit = owner.read(transaction_path(attached, "selected-alias"))["review"]["scientific_audit"]
            new_audit = owner.read(transaction_path(attached, "point-edit-6"))["review"]["scientific_audit"]
            assert new_audit["status"] == "passed"
            assert {key: new_audit[key] for key in ("datasets", "layers", "scales")} == {
                key: prior_audit[key] for key in ("datasets", "layers", "scales")}

            _, artifact, _ = archive_plot_view(service, session, saved["plot_id"], expected_project_id=packed["project_id"])
            assert artifact is not None
            with loaded_native_document(artifact) as native:
                path = mark_path(view["id"], selected, point["id"])
                assert native.resolveSettingPath(None, path + "/marker").get() == "diamond"
                assert native.resolveSettingPath(None, path + "/thinfactor").get() == 3
                assert native.resolveSettingPath(None, path + "/hide").get() is True
                line, = [mark for layer in view["layers"] if layer["id"] == selected
                         for mark in layer["marks"] if mark["type"] == "line"]
                line_path = mark_path(view["id"], selected, line["id"])
                assert native.resolveSettingPath(None, line_path + "/hide").get() is False


def test_public_resume_confirms_a_moved_archive_key_without_edit_or_export(tmp_path, monkeypatch):
    from sciplot_core.plot_protocol.client import call
    from sciplot_core.plot_protocol.rpc import RemoteError
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.project_file_append import project_file_create_xy
    from test_project_file_append import _ordinary_request, _save_axis_revision

    original = tmp_path.resolve() / "original work"
    original.mkdir()
    source = original / "sample.csv"
    source.write_text("Temperature,Heat Flow\nC,W/g\nSample,Sample\n66,-0.023\n61,0.008\n53,-0.016\n")
    publication = original / "sample.sciplot"
    project_file_create_xy(publication, _ordinary_request(source), capabilities=COMPATIBILITY_CAPABILITIES)
    def operation(name, **params):
        return call(name, params, direct=True)

    opened = operation("project.open", target=str(publication))
    target, axis = next(iter(opened["edit_targets"].items()))
    lookup = {"plot_id": opened["plot_id"], "base_revision": opened["revision"], "idempotency_key": "saved-unchanged-axis"}
    request = {**lookup, "mode": "apply", "target_id": target, "property": "axis.label", "value": axis["label"]}
    # The prepared edit needs the checked generation for publication, not a
    # full read of every physical projection after the edit has already run.
    from sciplot_core.project_lifecycle import project_file_intent as file_intent
    observe_head = file_intent.observe_plot_head
    with monkeypatch.context() as hook:
        def observe_without_late_projection(*args, **kwargs):
            result = observe_head(*args, **kwargs)
            hook.setattr(FileProjectStore, "snapshot", lambda *_a, **_k:
                         pytest.fail("Archive publication must not take a full post-edit snapshot."))
            return result

        hook.setattr(file_intent, "observe_plot_head", observe_without_late_projection)
        assert operation("plot.intent", plot=str(publication), request=request)["status"] == "saved"
    _save_axis_revision(publication, opened["plot_id"], "Revised temperature axis (C)")
    moved = publication.rename(tmp_path / "moved.sciplot")
    shutil.rmtree(original)
    before = file_sha256(moved)

    assert operation("plot.describe", plot=str(moved)) == operation("project.open", target=str(moved))
    confirmed = operation("plot.resume", plot=str(moved), request=lookup)
    assert confirmed["status"] == "already_saved"
    assert confirmed["project_file"] == str(moved) and confirmed["project_id"] == opened["project_id"]
    assert confirmed["plot_id"] == opened["plot_id"] and confirmed["revision"] == opened["revision"]
    assert confirmed["current_revision"] == opened["revision"] + 1
    lookup_file = tmp_path / "lookup.json"
    lookup_file.write_text(json.dumps(lookup))
    cli = subprocess.run(
        [str(REPO_ROOT / "skill/scripts/sciplot"), "plot", "resume", moved.name,
         "--request", lookup_file.name, "--direct", "--json"], cwd=tmp_path,
        env={**os.environ, "SCIPLOT_PYTHON": sys.executable}, capture_output=True, text=True, timeout=30, check=False,
    )
    assert cli.returncode == 0, cli.stdout + cli.stderr
    assert json.loads(cli.stdout) == confirmed

    current = operation("project.open", target=str(moved))
    absent = {**lookup, "idempotency_key": "not-saved", "expected_project_id": opened["project_id"]}
    for base, token, action in (
        (opened["revision"], opened["revision_token"], "inspect_project_file"),
        (current["revision"], {**current["revision_token"], "presentation_hash": "0" * 64}, "inspect_project_file"),
        (current["revision"], None, "inspect_project_file"),
        (current["revision"], current["revision_token"], "retry_same_request"),
    ):
        request = {**absent, "base_revision": base}
        if token is not None:
            request["expected_revision"] = token
        with pytest.raises(RemoteError) as missing:
            operation("plot.resume", plot=str(moved), request=request)
        assert missing.value.reason_code == "project_file_intent_unconfirmed"
        assert missing.value.repair["action"] == action
        assert missing.value.repair["automatic_retry"] is False
        assert missing.value.repair["current_revision"] == current["revision"]
        assert file_sha256(moved) == before
    assert operation("plot.resume", plot=str(moved), request={
        **lookup, "expected_project_id": opened["project_id"], "expected_revision": opened["revision_token"],
    }) == confirmed

    for changed, reason in (
        ({"idempotency_key": "unknown"}, "project_file_intent_unconfirmed"),
        ({"base_revision": 45}, "document_revision_conflict"),
        ({"plot_id": "foreign"}, "project_file_figure_not_found"),
    ):
        with pytest.raises(RemoteError) as rejected:
            operation("plot.resume", plot=str(moved), request={**lookup, **changed})
        assert rejected.value.reason_code == reason
    with pytest.raises(RemoteError) as rejected:
        operation("plot.rollback", plot=str(moved),
                  request={"base_revision": 0, "target_revision": 0, "idempotency_key": "no-rollback"})
    assert rejected.value.reason_code == "project_file_operation_unsupported"
    alias = tmp_path / "alias.sciplot"
    alias.symlink_to(moved)
    with pytest.raises(RemoteError) as rejected:
        operation("plot.resume", plot=str(alias), request=lookup)
    assert rejected.value.reason_code == "project_file_invalid"
    assert file_sha256(moved) == before and not original.exists()


def test_archive_plan_rejects_a_diverged_copy_but_not_a_sibling_edit(tmp_path):
    from sciplot_core.plot_protocol.client import call
    from sciplot_core.plot_protocol.rpc import RemoteError
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.project_file_append import project_file_create_xy
    from test_project_file_append import _ordinary_request, _save_axis_revision

    source, second = tmp_path / "sample.csv", tmp_path / "sibling.csv"
    source.write_text("Temperature,Heat Flow\nC,W/g\nSample,Sample\n66,-0.023\n61,0.008\n53,-0.016\n")
    second.write_text("Temperature,Heat Flow\nC,W/g\nSecond,Second\n66,-0.91\n61,0.94\n53,-0.96\n")
    a, b = tmp_path / "A.sciplot", tmp_path / "B.sciplot"
    project_file_create_xy(a, _ordinary_request(source), capabilities=COMPATIBILITY_CAPABILITIES)

    def operation(name, **params):
        return call(name, params, direct=True)

    opened = operation("project.open", target=str(a))
    plot_id = opened["plot_id"]
    sibling = operation("project.file-append", target=str(a), request=_ordinary_request(second),
                        expected_generation=opened["generation"])["plot_id"]
    shutil.copyfile(a, b)
    _save_axis_revision(a, plot_id, "Machine A (C)")
    _save_axis_revision(b, plot_id, "Machine B (C)")
    summaries = [operation("project.open", target=str(path), figure_id=plot_id) for path in (a, b)]
    one, two = summaries
    assert one["plot_id"] == two["plot_id"] and one["revision"] == two["revision"] == 1
    assert one["scientific_hash"] == two["scientific_hash"]
    assert one["presentation_hash"] != two["presentation_hash"]
    fields = {"plot_id": plot_id, "base_revision": one["revision"], "idempotency_key": "approved-edit"}
    planned = {**fields, "mode": "plan", "target_id": "axis:x",
               "property": "axis.label", "value": "Approved (C)"}
    plan = operation("plot.intent", plot=str(a), request=planned)
    assert plan["before"] == "Machine A (C)" and plan["apply_request"]["expected_revision"] == one["revision_token"]

    active = tmp_path / "Active.sciplot"
    shutil.copyfile(b, active)
    fork_bytes = active.read_bytes()
    with pytest.raises(RemoteError) as conflict:
        operation("plot.intent", plot=str(active), request=plan["apply_request"])
    assert conflict.value.reason_code == "document_revision_conflict"
    out = tmp_path / "refused-export"
    with pytest.raises(RemoteError) as export_conflict:
        operation("plot.export", plot=str(active), handoff={"plot_id": plot_id, "revision": one["revision"],
            "expected_revision": one["revision_token"], "output_dir": str(out), "formats": ["pdf"]})
    assert export_conflict.value.reason_code == "figure_handoff_revision_conflict"
    assert active.read_bytes() == fork_bytes and not out.exists()

    # Existing direct clients can still apply by number. That exact business
    # request on B must not be mistaken for the planned and approved edit on A.
    old_request = {**planned, "mode": "apply"}
    assert operation("plot.intent", plot=str(active), request=old_request)["status"] == "saved"
    other_result = active.read_bytes()
    with pytest.raises(RemoteError) as saved_elsewhere:
        operation("plot.intent", plot=str(active), request=plan["apply_request"])
    assert saved_elsewhere.value.reason_code == "document_revision_conflict"
    from sciplot_core.plot_protocol.socket_client import _recovery

    recovery = _recovery({"id": "lost-reply", "method": "plot.intent",
        "params": {"plot": str(active), "request": plan["apply_request"]}}, request_sent=True)
    assert recovery["next_step"]["action"] == "plot.resume"
    lookup = recovery["next_step"]["request"]
    assert lookup["expected_project_id"] == one["project_id"]
    with pytest.raises(RemoteError) as wrong_receipt:
        operation("plot.resume", plot=str(active), request=lookup)
    assert wrong_receipt.value.reason_code == "document_revision_conflict"
    assert active.read_bytes() == other_result

    _save_axis_revision(a, sibling, "Changed sibling axis (C)")
    before = operation("project.open", target=str(a), figure_id=plot_id)
    assert before["generation"] != one["generation"] and before["revision_token"] == one["revision_token"]
    sibling_before = operation("project.open", target=str(a), figure_id=sibling)
    saved = operation("plot.intent", plot=str(a), request=plan["apply_request"])
    assert saved["status"] == "saved" and saved["revision"] == 2
    published = a.read_bytes()
    assert operation("plot.intent", plot=str(a), request=plan["apply_request"]) == {**saved, "status": "already_saved"}
    assert operation("plot.resume", plot=str(a), request=lookup) == {**saved, "status": "already_saved"}
    assert a.read_bytes() == published
    assert operation("project.open", target=str(a), figure_id=sibling)["revision_token"] == sibling_before["revision_token"]


@pytest.mark.comprehensive
def test_standalone_intent_compiles_once_and_returns_actionable_failures(tmp_path, monkeypatch):
    from sciplot_core.plot_engine import typed_intent
    from sciplot_core.plot_engine.managed_backend import ManagedBackend
    from sciplot_core.plot_protocol.client import call
    from sciplot_core.plot_protocol.rpc import RemoteError
    from sciplot_core.project_lifecycle import project_file_intent as file_intent
    from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
    from sciplot_core.project_lifecycle.project_file_append import project_file_create_xy
    from test_project_file_append import _ordinary_request

    source = tmp_path / "sample.csv"
    source.write_text("Temperature,Heat Flow\nC,W/g\nSample,Sample\n66,-0.023\n61,0.008\n53,-0.016\n")
    archive = tmp_path / "sample.sciplot"
    project_file_create_xy(archive, _ordinary_request(source), capabilities=COMPATIBILITY_CAPABILITIES)
    opened = call("project.open", {"target": str(archive)}, direct=True)
    intent = {"mode": "plan", "plot_id": opened["plot_id"], "base_revision": opened["revision"],
              "idempotency_key": "single-compile", "property": "axis.label",
              "target_id": "axis:x", "value": "New temperature caption (C)"}
    compiled = []
    compile_intent = typed_intent.compile_intent

    def count(document, request):
        compiled.append(request["mode"])
        return compile_intent(document, request)

    monkeypatch.setattr(typed_intent, "compile_intent", count)
    monkeypatch.setattr(file_intent, "compile_intent", count)

    def edit(request):
        return call("plot.intent", {"plot": str(archive), "request": request}, direct=True)

    initial = archive.read_bytes()
    plan = edit(intent)
    assert compiled == ["plan"] and archive.read_bytes() == initial

    saved = edit(plan["apply_request"])
    assert compiled == ["plan", "apply"] and saved["status"] == "saved"
    assert saved["revision"] == opened["revision"] + 1
    assert saved["scientific_hash"] == opened["scientific_hash"]
    published = archive.read_bytes()
    assert edit(plan["apply_request"]) == {**saved, "status": "already_saved"}
    assert compiled == ["plan", "apply"] and archive.read_bytes() == published

    followup = {**intent, "mode": "apply", "base_revision": saved["revision"], "idempotency_key": "not-published",
                "value": "Another temperature caption (C)"}
    with pytest.raises(RemoteError) as conflict:
        edit({**followup, "base_revision": opened["revision"]})
    assert conflict.value.reason_code == "document_revision_conflict"
    assert conflict.value.repair["current_revision"] == saved["revision"]

    with pytest.raises(RemoteError) as invalid:
        edit({**followup, "target_id": "axis:absent"})
    assert invalid.value.reason_code == "plot_intent_unknown_target"
    assert invalid.value.repair["action"] == "choose_target"
    assert "axis:x" in {target["id"] for target in invalid.value.repair["candidates"]}

    for exception, native_error, next_action in (
        (EngineError("document_scientific_audit_failed", "Preview audit did not pass."),
         "document_scientific_audit_failed", "inspect_project_file"),
        (subprocess.TimeoutExpired(["private renderer"], 1), "backend_failure", "retry_same_request"),
    ):
        def fail_preview(*_args, failure=exception, **_kwargs):
            raise failure

        monkeypatch.setattr(ManagedBackend, "preview", fail_preview)
        with pytest.raises(RemoteError) as failed:
            edit(followup)
        assert failed.value.reason_code == "project_file_edit_not_saved"
        assert failed.value.repair == {"action": next_action, "native_error": native_error, "stage": "preview",
                                       "project_file": str(archive), "project_id": saved["project_id"],
                                       "plot_id": saved["plot_id"], "idempotency_key": "not-published"}
        assert archive.read_bytes() == published


def test_archive_open_reports_missing_invalid_and_denied_as_distinct_actions(tmp_path, monkeypatch):
    from sciplot_core.plot_protocol.client import call
    from sciplot_core.plot_protocol.rpc import RemoteError
    from sciplot_core.project_lifecycle import project_file_catalog

    target = tmp_path / "sample.sciplot"
    params = {"target": str(target)}
    with pytest.raises(RemoteError) as missing:
        call("project.open", params, direct=True)
    assert missing.value.reason_code == "path_not_found" and missing.value.repair["project_file"] == str(target)
    target.write_text("not a project archive")
    with pytest.raises(RemoteError) as invalid:
        call("project.open", params, direct=True)
    assert invalid.value.reason_code == "project_file_invalid"

    def blocked(_path):
        raise PermissionError("/private/project temporary path")

    monkeypatch.setattr(project_file_catalog, "open_project_file_observation", blocked)
    with pytest.raises(RemoteError) as denied:
        call("project.open", params, direct=True)
    assert denied.value.reason_code == "project_file_access_denied"
    assert denied.value.repair == {"action": "check_project_file_access", "project_file": str(target)}
    assert "/private/project temporary path" not in str(denied.value)


@pytest.mark.comprehensive
def test_archive_presentation_batch_from_raw_source_commits_once_and_exports_exact_revision(tmp_path):
    from base64 import b64decode
    from hashlib import sha256

    import pymupdf

    from sciplot_core.archive_plot_view import archive_plot_view
    from sciplot_core.plot_backends.figure_marks import mark_path
    from sciplot_core.plot_engine.contracts import archive_intent_lookup_request
    from sciplot_core.veusz_worker.document_edit import loaded_native_document
    from test_project_file_append import _coordinates

    source = tmp_path / "original.csv"
    raw = b"Temperature,Heat Flow\nC,W/g\nSample,Sample\n66,-0.023\n61,0.008\n61,\n53,-0.016\n"
    source.write_bytes(raw)
    archive = tmp_path / "study.sciplot"

    def cli(*args, code=0):
        run = subprocess.run([str(REPO_ROOT / "skill/scripts/sciplot"), *map(str, args), "--json"],
                             capture_output=True, text=True, cwd=tmp_path, timeout=90, check=False)
        assert run.returncode == code, run.stdout + run.stderr
        return json.loads(run.stdout)

    task_dir = tmp_path / "authoring"
    created = cli("task", "create", source, "--x", "temperature", "--y", "heat_flow",
                  "--project-file", archive, "--task-dir", task_dir)
    assert created["status"] == "complete", created
    before = cli("plot", "open", archive, "--direct")
    original = archive.read_bytes()
    source.unlink()
    [layer] = [key for key, item in before["edit_targets"].items() if "style.line.color" in item["properties"]]
    width_color = [{"target_id": layer, "property": "style.line.color", "value": "#ab147c"},
                   {"target_id": layer, "property": "style.line.width_pt", "value": 2.1}]
    fields = {"mode": "plan", "plot_id": before["plot_id"], "base_revision": before["revision"],
              "idempotency_key": "one-presentation-transaction"}
    request = {**fields, "edits": [
        *width_color,
        {"target_id": "axis:x", "property": "axis.label", "value": "Acquisition temperature (C)"},
        {"target_id": layer, "property": "series.display_label", "value": "Run 1"},
        {"target_id": layer, "property": "style.point.marker", "value": "diamond"},
        {"target_id": layer, "property": "style.point.marker_thin_factor", "value": 3},
    ]}
    request_file = tmp_path / "request.json"

    def edit(payload, code=0):
        request_file.write_text(json.dumps(payload))
        return cli("plot", "intent", archive, "--request", request_file, "--direct", code=code)

    assert edit({**request, "mode": "apply"}, 1)["reason_code"] == "plot_intent_plan_required"
    plan = edit(request)
    assert plan["status"] == "needs_review" and not plan["saved"] and archive.read_bytes() == original
    assert plan["apply_request"]["expected_revision"] == before["revision_token"]
    assert plan["apply_request"]["expected_generation"] == before["generation"]
    assert plan["apply_request"]["review"] == plan["review"] and plan["review"]["review_id"]
    for preview in (plan["before_preview"], plan["preview"]):
        image = b64decode(preview["base64"], validate=True)
        assert preview["mime_type"] == "image/png" and image.startswith(b"\x89PNG\r\n\x1a\n")
        assert sha256(image).hexdigest() == preview["sha256"]
    assert plan["before_preview"]["sha256"] != plan["preview"]["sha256"]
    assert [(item["property"], item["after"]) for item in plan["edits"]] == [(item["property"], item["value"]) for item in request["edits"]]
    assert len(plan["patch_request"]["changes"]) == 4
    assert edit({**request, "edits": [*request["edits"], {
        "target_id": "axis:absent", "property": "axis.label", "value": "invalid"}]}, 1)["reason_code"] == "plot_intent_unknown_target"
    assert edit({**plan["apply_request"], "edits": list(reversed(request["edits"]))}, 1)["reason_code"] == "plot_intent_plan_changed"
    conflicting_plan = edit({**request, "edits": list(reversed(request["edits"]))})
    assert archive.read_bytes() == original

    applied = edit(plan["apply_request"])
    assert applied["revision"] == before["revision"] + 1
    assert applied["scientific_hash"] == before["scientific_hash"]
    published = archive.read_bytes()
    lookup = archive_intent_lookup_request(plan["apply_request"])
    assert edit(plan["apply_request"]) == {**applied, "status": "already_saved"}
    request_file.write_text(json.dumps(lookup))
    assert cli("plot", "resume", archive, "--request", request_file, "--direct") == {**applied, "status": "already_saved"}
    assert edit(conflicting_plan["apply_request"], 1)["reason_code"] == "document_idempotency_conflict"
    assert archive.read_bytes() == published
    after = cli("plot", "open", archive, "--direct")
    assert after["revision_token"] == applied["revision_token"]
    assert after["edit_targets"][layer]["label"] == "Run 1"

    with closing(PlotService()) as service, project_file_figure(archive, after["plot_id"]) as (session, owner, document):
        root = owner.attachment.root
        assert owner.load_revision(root, before["revision"])["document"]["scientific"] == document["scientific"]
        assert _coordinates(owner, document) == {"x": [66., 61., 61., 53.], "y": [-.023, .008, None, -.016]}
        stored_raw = [session.store.resolve_source(identity, version).read_bytes()
                      for identity, versions in session.store.snapshot()["sources"].items() for version in versions]
        assert stored_raw == [raw]
        journal = owner.read(transaction_path(root, request["idempotency_key"]))
        assert journal["export_deferred"] and journal["review"]["scientific_audit"]["status"] == "passed"
        [view] = figure_spec(document)["views"]
        [trace] = view["layers"]
        line = next(mark for mark in trace["marks"] if mark["type"] == "line")
        point = next(mark for mark in trace["marks"] if mark["type"] == "point")
        assert {key: line["style"][key] for key in ("line_color", "line_width_pt")} == {
            "line_color": "#ab147c", "line_width_pt": 2.1}
        _, artifact, _ = archive_plot_view(service, session, after["plot_id"], expected_project_id=after["project_id"])
        assert artifact is not None
        with loaded_native_document(artifact) as native:
            stroke = mark_path(view["id"], layer, line["id"])
            assert native.resolveSettingPath(None, stroke + "/PlotLine/color").get() == "#ab147c"
            assert native.resolveSettingPath(None, stroke + "/PlotLine/width").get() == "2.1pt"
            path = mark_path(view["id"], layer, point["id"])
            assert native.resolveSettingPath(None, path + "/marker").get() == "diamond"
            assert native.resolveSettingPath(None, path + "/thinfactor").get() == 3

    out = tmp_path / "pdf"
    token = tmp_path / "revision.json"
    token.write_text(json.dumps(applied["revision_token"]))
    cli("plot", "export", archive, "--plot-id", after["plot_id"], "--revision", after["revision"],
        "--revision-token", token, "--output-dir", out, "--direct")
    [pdf] = list(out.iterdir())
    assert pdf.suffix == ".pdf"
    with pymupdf.open(pdf) as delivery:
        [page] = list(delivery)
        assert "Acquisition temperature" in page.get_text() and "Run 1" in page.get_text()
        color = [part / 255 for part in (0xAB, 0x14, 0x7C)]
        assert any(drawing.get("fill") == pytest.approx(color) or drawing.get("color") == pytest.approx(color)
                   for drawing in page.get_drawings())
        assert not page.get_images()
    assert archive.read_bytes() == published

    from sciplot_core.project_lifecycle.project_file_save_as import save_project_file_as

    fork = tmp_path / "copied.sciplot"
    forked = save_project_file_as(archive, fork, expected_project_id=after["project_id"],
                                  expected_generation=after["generation"])
    assert forked["project_id"] != after["project_id"] and forked["figures"][0]["revision"] == 0
    assert forked["figures"][0]["original"]["revision"] == applied["revision"]
    with project_file_figure(fork, forked["figures"][0]["plot_id"]) as (_, owner, copied):
        assert _coordinates(owner, copied) == {"x": [66., 61., 61., 53.], "y": [-.023, .008, None, -.016]}
        assert figure_spec(copied)["views"][0]["layers"][0]["legend"]["label"] == "Run 1"
    assert archive.read_bytes() == published


@pytest.mark.comprehensive
def test_reviewed_edit_reuses_lowering_but_reopens_native_and_refuses_tampered_ir(tmp_path, monkeypatch):
    from sciplot_core.plot_engine import managed_backend
    from sciplot_core.project_lifecycle.context import write
    from test_task_ordinary_categorical_native import _cli

    source = tmp_path / "Measured original.csv"
    source.write_text("Time,Force\ns,N\nObserved,Observed\n0,1\n1,2\n2,1\n3,0\n")
    archive = tmp_path / "Reviewed edit.sciplot"
    _cli("task", "create", source, "--x", "time", "--y", "force",
         "--project-file", archive, "--task-dir", tmp_path / "Authoring")
    source.unlink()
    unchanged = (file_sha256(archive), archive.stat().st_ino)

    with closing(PlotService()) as service:
        current = service.open(archive)
        layer, = [key for key, target in current["edit_targets"].items()
                  if "series.display_label" in target["properties"]]
        pending = service.intent(archive, {"mode": "plan", "plot_id": current["plot_id"],
            "base_revision": current["revision"], "expected_project_id": current["project_id"],
            "expected_revision": current["revision_token"], "idempotency_key": "reviewed-edit-proof",
            "property": "series.display_label", "target_id": layer, "value": "Reviewed measured series"})
        assert pending["status"] == "needs_review" and pending["before_preview"]["sha256"] != pending["preview"]["sha256"]
        assert (file_sha256(archive), archive.stat().st_ino) == unchanged
        from sciplot_core.plot_engine.contracts import archive_intent_lookup_request

        lookup = archive_intent_lookup_request(pending["apply_request"])
        generation = lookup["expected_generation"]
        assert generation == current["generation"]
        for expected, action in ((generation, "retry_same_request"), ("0" * 32, "inspect_project_file")):
            with pytest.raises(EngineError) as missing:
                service.resume(archive, {**lookup, "expected_generation": expected})
            assert missing.value.reason_code == "project_file_intent_unconfirmed"
            assert missing.value.repair["action"] == action
            assert missing.value.repair["expected_generation"] == expected
            assert missing.value.repair["current_generation"] == generation
            assert (file_sha256(archive), archive.stat().st_ino) == unchanged

        preview = managed_backend.ManagedBackend.preview_comparison

        def corrupt_ir(self, binding, document, output, selected):
            review = preview(self, binding, document, output, selected)
            write(Path(review["_managed_binding"]["ir_path"]), {"corrupt": "not the reviewed PlotIR"})
            return review

        with monkeypatch.context() as damaged:
            damaged.setattr(managed_backend.ManagedBackend, "preview_comparison", corrupt_ir)
            with pytest.raises(EngineError) as failure:
                service.intent(archive, pending["apply_request"])
            assert failure.value.reason_code == "project_file_native_review_changed"
            assert (file_sha256(archive), archive.stat().st_ino) == unchanged

        from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
        opened = []
        inspect_ir = ManagedVeuszCompiler.inspect_ir
        apply = managed_backend.ManagedBackend.apply

        def audited(self, ir, native, *args, **kwargs):
            proof = inspect_ir(self, ir, native, *args, **kwargs)
            opened.append((ir["ir_hash"], proof["scientific_audit"]["status"]))
            return proof

        def apply_without_lowering(self, binding, review):
            with monkeypatch.context() as guarded:
                def repeated(*_args, **_kwargs):
                    pytest.fail("The already adopted exact reviewed PlotIR was lowered again.")

                guarded.setattr(managed_backend, "resolved_ir", repeated)
                return apply(self, binding, review)

        monkeypatch.setattr(ManagedVeuszCompiler, "inspect_ir", audited)
        monkeypatch.setattr(managed_backend.ManagedBackend, "apply", apply_without_lowering)
        saved = service.intent(archive, pending["apply_request"])
        assert service.open(archive)["generation"] != generation
        assert service.resume(archive, lookup) == {**saved, "status": "already_saved"}

    assert saved["status"] == "saved" and saved["revision"] == current["revision"] + 1
    assert saved["scientific_hash"] == current["scientific_hash"]
    assert opened == [(pending["review"]["ir_hash"], "passed")]
