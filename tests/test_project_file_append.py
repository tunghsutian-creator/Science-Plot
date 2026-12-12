"""Explicit ordinary XY append keeps existing archive members and history."""

from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from mcp import Client

from sciplot_core.plot_document import seal_document
from sciplot_core.plot_engine.content_store import resolve_document_content
from sciplot_core.plot_engine.current_unit_admission import prepare_current_update
from sciplot_core.plot_engine.service import PlotService
from sciplot_core.plot_engine.typed_intent import compile_intent
from sciplot_core.plot_ir.figure_document import figure_spec
from sciplot_core.project_lifecycle import managed_creation, project_file
from sciplot_core.project_lifecycle.attachment_index import INDEX, read_index
from sciplot_core.project_lifecycle.capabilities import COMPATIBILITY_CAPABILITIES
from sciplot_core.project_lifecycle.context import repository_scope
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.project_file_summary import project_file_figure
from sciplot_core.project_store.errors import ProjectStoreError
from sciplot_core.project_store.repository import FileProjectStore
from sciplot_core.task_semantic_contract import validate_intent
from sciplot_core.task_semantic_creation import build_managed_request, prepare_plan


def _ordinary_request(source):
    intent = validate_intent({"x": {"quantity": "temperature"}, "y": {"quantity": "heat_flow"}})
    plan = prepare_plan([source], intent)
    assert plan["decisions"] == []
    return build_managed_request({"request": {"intent": intent}, "semantic_plan": plan,
                                  "semantic_choices": {}, "task_dir": str(source.with_suffix("")), "intent_revision": 1})


def _coordinates(owner, document):
    with repository_scope(owner), owner.query_scope(owner.attachment.root):
        expanded = resolve_document_content(owner.attachment.root, document)
    layer = figure_spec(expanded)["views"][0]["layers"][0]
    columns = expanded["scientific"]["provenance"]["datasets"][layer["dataset_id"]]["columns"]
    return {role: columns[layer["mappings"][role]]["values"] for role in ("x", "y")}


def _save_axis_revision(archive, plot_id, label):
    with project_file_figure(archive, plot_id) as (session, owner, before):
        root = owner.attachment.root
        axis = figure_spec(before)["views"][0]["axes"][0]["id"]
        patch, _ = compile_intent(before, {"mode": "apply", "plot_id": plot_id, "base_revision": before["revision"],
            "idempotency_key": "fixture-axis-revision", "property": "axis.label", "target_id": axis, "value": label})
        with repository_scope(owner, capabilities=COMPATIBILITY_CAPABILITIES), owner.lease(root), owner.storage_batch(root):
            document, diff, _, _ = prepare_current_update(root, before, patch)
            assert diff
            document = seal_document({**document, "revision": before["revision"] + 1})
            _, prepared = managed_creation.bind_managed_member(root, document, owner.attachment.cache / "output", already_resolved=True)
            owner.commit(root, document, prepared.binding, "fixture-axis-revision")
        session.save(expected_generation=session.store.snapshot()["generation"])


@pytest.fixture
def ordinary_archive(tmp_path, monkeypatch):
    folder = tmp_path.resolve()
    source = folder / "original.csv"
    source.write_text("Temperature,Heat Flow\nC,W/g\nSample Z,Sample Z\n66,-0.023\n61,0.008\n61,\n53,-0.016\n")
    incoming = folder / "incoming.csv"
    incoming.write_text("Temperature,Heat Flow\nC,W/g\nSample N,Sample N\n40,0.4\n46,-0.1\n55,0.2\n")
    request = _ordinary_request(incoming)
    root = folder / "working project"
    root.mkdir()
    store = FileProjectStore(root)
    store.snapshot(import_legacy=True)
    archive = folder / "研究项目.sciplot"

    # Create through the regular application route. The fixture only needs
    # semantic publication, so native dispatch can stay outside this test.
    with monkeypatch.context() as setup:
        setup.setattr(managed_creation, "export_head", lambda root, head, _backend: {**head["document"], "plot": str(root)})
        with closing(PlotService()) as service:
            first = service.create(_ordinary_request(source), project=root)
    snapshot = store.snapshot()
    project_file.create_project_file(archive, store, expected_generation=snapshot["generation"])
    _save_axis_revision(archive, first["plot_id"], "Cooling temperature (C)")
    source.unlink()
    return archive, first["plot_id"], incoming, request


def test_append_keeps_original_points_and_history_and_reopens_each_exact_plot(ordinary_archive, monkeypatch):
    archive, first_id, incoming, request = ordinary_archive
    with project_file_figure(archive, first_id) as (session, owner, current):
        before = session.store.snapshot()
        prior_revision = owner.load_revision(owner.attachment.root, 0)["document"]
        original_points = {"x": [66., 61., 61., 53.], "y": [-.023, .008, None, -.016]}
        assert _coordinates(owner, current) == original_points
    monkeypatch.setattr(managed_creation, "export_head", lambda *_args: pytest.fail("append rendered a native derivative"))
    before_bytes = archive.read_bytes()
    with closing(PlotService()) as service:
        result = service.append_project_file_xy(archive, request, expected_generation=before["generation"])
        assert result["status"] == "saved" and result["revision"] == 0
        assert result["generation"] != before["generation"] and result["project_id"] == before["project_id"]
        assert result["plot_id"] != first_id and result["scientific_hash"] != current["scientific_hash"]
        assert archive.read_bytes() != before_bytes
        with pytest.raises(EngineError) as ambiguous:
            service.open(archive)
        assert ambiguous.value.reason_code == "project_file_figure_ambiguous"
        choices = {choice["plot_id"]: choice["label"] for choice in ambiguous.value.repair["figures"]}
        assert set(choices) == {first_id, result["plot_id"]}
        assert "Cooling temperature (C)" in choices[first_id] and "Sample Z" in choices[first_id]
        assert "Sample N" in choices[result["plot_id"]]
        assert all(plot.removeprefix("plot:")[:8] not in label for plot, label in choices.items())
        arguments = result["next_step"]["arguments"]
        opened = service.open(**{**arguments, "target": Path(arguments["target"])})
        assert all(opened[key] == result[key] for key in ("plot_id", "revision", "scientific_hash", "presentation_hash", "revision_token"))
        assert service.open(archive, first_id)["scientific_hash"] == current["scientific_hash"]

        incoming_bytes = incoming.read_bytes()
        incoming.unlink()
        appended_bytes = archive.read_bytes()
        replay = service.append_project_file_xy(archive, request, expected_generation=before["generation"])
        assert replay == {**result, "status": "already_saved"}
        assert archive.read_bytes() == appended_bytes
        changed = deepcopy(request)
        changed["data_binding"]["provenance"]["note"] = "different request, same key"
        with pytest.raises(EngineError) as conflict:
            service.append_project_file_xy(archive, changed, expected_generation=result["generation"])
        assert conflict.value.reason_code == "document_idempotency_conflict"
        assert archive.read_bytes() == appended_bytes

    with project_file_figure(archive, first_id) as (session, owner, still_current):
        after = session.store.snapshot()
        assert read_index(session.store, after)["attachments"][owner.attachment.entry["id"]] == owner.attachment.entry
        assert after["sequence"] == before["sequence"] + 1
        assert all(after["files"][name] == entry for name, entry in before["files"].items() if name != INDEX)
        assert still_current == current and _coordinates(owner, still_current) == original_points
        assert owner.load_revision(owner.attachment.root, 0)["document"] == prior_revision
        assert session.store.observe_members((), generation=before["generation"], projection=False).selected["generation"] == before["generation"]
    with project_file_figure(archive, result["plot_id"]) as (session, owner, document):
        assert _coordinates(owner, document) == {"x": [40., 46., 55.], "y": [.4, -.1, .2]}
        [(source_id, version)] = [(source_id, version) for source_id, versions in session.store.snapshot()["sources"].items()
                                  for version, entry in versions.items() if entry["locator"] == str(incoming)]
        assert session.store.resolve_source(source_id, version).read_bytes() == incoming_bytes

    # A second plot with the same visible axes and sample gets a stable ID tag,
    # but the label, unlike open_arguments, never becomes a selection key.
    duplicate = incoming.with_name("same sample different run.csv")
    duplicate.write_bytes(incoming_bytes.replace(b"40,0.4", b"40,0.3"))
    with closing(PlotService()) as service:
        repeated = service.append_project_file_xy(archive, _ordinary_request(duplicate),
                                                   expected_generation=result["generation"])
        duplicate.unlink()
        before_choice = archive.read_bytes()
        with pytest.raises(EngineError) as relisted:
            service.open(archive)
        listed = {item["plot_id"]: item for item in relisted.value.repair["figures"]}
        assert listed[first_id]["label"] == choices[first_id]
        for plot_id in (result["plot_id"], repeated["plot_id"]):
            choice = listed[plot_id]
            assert choice["label"] == choices[result["plot_id"]] + " · " + plot_id.removeprefix("plot:")[:8]
            arguments = choice["open_arguments"]
            assert service.open(**{**arguments, "target": Path(arguments["target"])})["plot_id"] == plot_id
        with pytest.raises(EngineError) as label_only:
            service.open(archive, choices[result["plot_id"]])
        assert label_only.value.reason_code == "project_file_figure_not_found"
        assert archive.read_bytes() == before_choice


def test_task_create_saves_first_figure_directly_from_selected_workbook_sheet(tmp_path, monkeypatch, capsys):
    from openpyxl import Workbook
    from sciplot_core.cli import main

    source = tmp_path / "two sheets.xlsx"
    book = Workbook()
    first = book.active
    first.title = "A"
    chosen = book.create_sheet("B")
    for sheet in (first, chosen):
        for row in [("Temperature", "Heat Flow"), ("C", "W/g"), ("Sample", "Sample")]:
            sheet.append(row)
    for sheet, rows in [(first, [(20, 0.3), (22, 0.5), (25, 0.4)]),
                        (chosen, [(66, -0.023), (61, 0.008), (61, None), (53, -0.016)])]:
        for row in rows:
            sheet.append(row)
    book.save(source)
    state = tmp_path / "private state"
    monkeypatch.setattr("platformdirs.user_state_path", lambda _: state)
    monkeypatch.setattr(managed_creation, "export_head", lambda *_args: pytest.fail("save rendered a native derivative"))
    destination = tmp_path / "New plot.sciplot"
    args = ["task", "create", str(source), "--x", "temperature", "--y", "heat_flow",
            "--source-block", "source:0/table:1/block:0", "--project-file", str(destination), "--json"]
    assert main(args) == 0
    outcome = json.loads(capsys.readouterr().out)
    assert outcome["status"] == "complete", outcome
    result = outcome["result"]
    assert result["project_file"] == str(destination) and result["revision"] == 0
    assert set(tmp_path.iterdir()) == {source, destination, state}
    assert "exports" not in result

    saved = destination.read_bytes()
    assert main([*args, "--label", "Distinct operation"]) == 1
    refused = json.loads(capsys.readouterr().out)
    assert refused["reason_code"] == "project_file_destination_exists"
    assert destination.read_bytes() == saved

    source.unlink()
    assert main(args) == 0
    replay = json.loads(capsys.readouterr().out)
    assert replay["result"] == result and saved == destination.read_bytes()

    moved = destination.rename(tmp_path / "Moved plot.sciplot")
    with project_file_figure(moved, result["plot_id"]) as (session, owner, document):
        assert session.project_id == result["project_id"]
        assert session.opened_generation == result["generation"]
        assert _coordinates(owner, document) == {"x": [66., 61., 61., 53.], "y": [-.023, .008, None, -.016]}


def test_save_request_reports_both_ambiguous_coordinates_before_one_choice(tmp_path, monkeypatch, capsys):
    from sciplot_core.cli import main

    source = tmp_path / "ambiguous.csv"
    raw = b"Wavelength (nm),Wavelength (nm),Absorbance (a.u.),Absorbance (a.u.)\n400,401,1,2\n450,451,3,4\n500,501,2,5\n"
    source.write_bytes(raw)
    target = tmp_path / "first.sciplot"
    task = tmp_path / "task"
    monkeypatch.setattr(managed_creation, "export_head", lambda *_: pytest.fail("save must not export"))

    args = ["task", "create", str(source), "--x", "wavelength", "--y", "absorbance",
            "--project-file", str(target), "--task-dir", str(task), "--json"]
    assert main(args) == 1
    draft = json.loads(capsys.readouterr().out)
    assert not target.exists() and draft["blocker"]["reason_code"] == "semantic_coordinate_mapping_required"
    issues = {row["path"]: row["source_blocks"][0]["columns"] for row in draft["blocker"]["issues"]}
    assert set(issues) == {"/intent/x", "/intent/y"}
    assert [[item["column_id"] for item in issues[role]] for role in ("/intent/x", "/intent/y")] == [
        ["column:0", "column:1"], ["column:2", "column:3"]]

    revision = draft["next_step"]["draft_revision_template"]
    revision["revise_intent"]["x"]["column_id"] = "column:1"
    revision["revise_intent"]["y"]["column_id"] = "column:3"
    response = tmp_path / "response.json"
    response.write_text(json.dumps(revision))
    assert main(["task", "resume", str(task), "--response", str(response), "--json"]) == 0
    saved = json.loads(capsys.readouterr().out)
    assert saved["status"] == "complete" and saved["result"]["revision"] == 0
    assert source.read_bytes() == raw
    with project_file_figure(target, saved["result"]["plot_id"]) as (_, owner, document):
        assert _coordinates(owner, document) == {"x": [401., 451., 501.], "y": [2., 4., 5.]}


def test_ordinary_csv_missing_coordinates_keep_literal_sample_and_original_rows(tmp_path, monkeypatch, capsys):
    from sciplot_core.cli import main

    source = tmp_path / "measurements.csv"
    original = b"\nTemperature,Heat Flow\nC,W/g\nNA,NA\n3,0\n1,NaN\n2,1.2345678901234567\n1,NA\n7,-0.015\n"
    source.write_bytes(original)
    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")
    archive = tmp_path / "plot.sciplot"
    args = ["task", "create", str(source), "--x", "temperature", "--y", "heat_flow",
            "--project-file", str(archive), "--json"]
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)["result"]
    moved = archive.rename(tmp_path / "moved.sciplot")
    source.unlink()
    with project_file_figure(moved, result["plot_id"]) as (session, owner, document):
        layer_id, = document["scientific"]["mappings"]
        assert _coordinates(owner, document) == {
            "x": [3., 1., 2., 1., 7.],
            "y": [0., None, float.fromhex("0x1.3c0ca428c59fbp+0"), None, -.015],
        }
        assert [mapping["sample"] for mapping in document["scientific"]["mappings"].values()] == ["NA"]
        with repository_scope(owner), owner.query_scope(owner.attachment.root):
            expanded = resolve_document_content(owner.attachment.root, document)
        observed, = expanded["scientific"]["provenance"]["datasets"]["source:0"]["provenance"]["sources"]
        assert observed["rows"] == [4, 5, 6, 7, 8]
        assert observed["column_indices"] == {"column:0": 0, "column:1": 1}
        [(source_id, version)] = [(source_id, version) for source_id, versions in session.store.snapshot()["sources"].items()
                                  for version, entry in versions.items() if entry["locator"] == str(source)]
        assert session.store.resolve_source(source_id, version).read_bytes() == original

    trace_args = ["plot", "open", str(moved), "--figure", result["plot_id"], "--scope", "curve_trace",
                  "--target-id", layer_id, "--direct", "--json"]
    before_trace = moved.read_bytes()
    assert main(trace_args) == 0
    trace = json.loads(capsys.readouterr().out)
    assert (trace["sample"], trace["point_count"], trace["revision"]) == ("NA", 5, result["revision"])
    assert trace["coordinates"]["y"]["original"]["file_name"] == "measurements.csv"
    assert trace["coordinates"]["y"]["original"]["column_index"] == 1
    assert trace["first"]["original"]["y"] == {"row_index": 4, "value": 0.0}
    assert trace["last"]["original"]["y"] == {"row_index": 8, "value": -.015}
    assert "points" not in trace and str(tmp_path) not in str(trace)

    assert main([*trace_args, "--point-start", "1", "--point-end", "3"]) == 0
    sliced = json.loads(capsys.readouterr().out)
    assert [point["point_index"] for point in sliced["points"]] == [1, 2]
    assert sliced["points"][0]["original"]["y"] == {"row_index": 5, "value": None}
    assert sliced["points"][1]["mapped"]["y"] == float.fromhex("0x1.3c0ca428c59fbp+0")
    assert main([*trace_args, "--point-start", "0", "--point-end", "6"]) == 1
    capsys.readouterr()
    assert main([*trace_args, "--point-start", "0", "--point-end", "101"]) == 1
    capsys.readouterr()
    assert main([*trace_args, "--point-start", "0"]) == 1
    capsys.readouterr()
    assert moved.read_bytes() == before_trace

    source.write_bytes(original.replace(b"1,NaN", b"1,Inf"))
    refused_archive = tmp_path / "nonfinite.sciplot"
    assert main([*args[:-2], str(refused_archive), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["blocker"]["reason_code"] == "managed_source_nonfinite"
    assert not refused_archive.exists()


def test_ordinary_delimited_coordinates_resolve_only_valid_separator_evidence(tmp_path, monkeypatch, capsys):
    from sciplot_core.cli import main

    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")

    def create(name, original):
        source = tmp_path / name
        source.write_text(original)
        archive = source.with_suffix(".sciplot")
        status = main(["task", "create", str(source), "--x", "temperature", "--y", "heat_flow",
                       "--project-file", str(archive), "--json"])
        return status, archive, json.loads(capsys.readouterr().out)

    success = {
        "decimal.tsv": ("Temperature (C)\tHeat Flow (W/g)\n1,5\t1,5\n3\t1.234,5\n2\t2,1250\n",
                        {"x": [1.5, 3., 2.], "y": [1.5, 1234.5, 2.125]}),
        "group.csv": ('Temperature (C),Heat Flow (W/g)\n1.5,"1,234.5"\n3,0\n2,2.125\n',
                      {"x": [1.5, 3., 2.], "y": [1234.5, 0., 2.125]}),
    }
    for name, (original, expected) in success.items():
        status, archive, result = create(name, original)
        assert status == 0, result
        with project_file_figure(archive, result["result"]["plot_id"]) as (_, owner, document):
            assert _coordinates(owner, document) == expected
            assert document["scientific"]["data_sources"][0]["table_selection"]["data_start_row"] == 1

    for problem, observations, expected in [
        ("ambiguous", ["1,234", "2,345"], "ambiguous"),
        ("malformed", ["1,2,34.5", "2.456"], "malformed"),
        ("mixed", ["1,5", "2.456"], "mix point-decimal and comma-decimal"),
    ]:
        status, archive, result = create(
            problem + ".tsv", f"Temperature (C)\tHeat Flow (W/g)\n3\t0\n1\t{observations[0]}\n2\t{observations[1]}\n")
        assert status == 1 and not archive.exists()
        assert result["blocker"]["reason_code"] == "managed_source_numeric_separator"
        assert expected in result["blocker"]["message"]


def test_task_create_appends_from_original_without_a_request_file(ordinary_archive, tmp_path, monkeypatch, capsys):
    from sciplot_core.cli import main

    archive, first_id, incoming, _ = ordinary_archive
    state_root = tmp_path / "application state"
    monkeypatch.setattr("platformdirs.user_state_path", lambda _: state_root)
    monkeypatch.setattr(managed_creation, "export_head", lambda *_args: pytest.fail("append rendered a native derivative"))
    with project_file_figure(archive, first_id) as (session, owner, before):
        generation = session.opened_generation
        original = _coordinates(owner, before)
    args = ["task", "create", str(incoming), "--x", "temperature", "--y", "heat_flow",
            "--append-to", str(archive), "--expected-generation", generation, "--json"]
    before_files = set(tmp_path.iterdir())
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "complete" and result["result"]["status"] == "saved"
    assert "edit_targets" not in result["result"]
    new_id = result["result"]["plot_id"]
    assert result["next_step"]["arguments"]["figure_id"] == new_id != first_id
    assert set(tmp_path.iterdir()) == before_files | {state_root}
    assert "evidence" not in result["source_plan"]

    saved = archive.read_bytes()
    assert main([*args, "--label", "Distinct operation"]) == 1
    stale = json.loads(capsys.readouterr().out)
    assert stale["blocker"]["reason_code"] == "project_file_generation_conflict"
    assert archive.read_bytes() == saved

    incoming.unlink()
    assert main(args) == 0
    replay = json.loads(capsys.readouterr().out)
    assert replay["task_dir"] == result["task_dir"] and replay["result"] == result["result"]
    assert archive.read_bytes() == saved
    with project_file_figure(archive, first_id) as (_, owner, current):
        assert current == before and _coordinates(owner, current) == original
    with project_file_figure(archive, new_id) as (_, owner, current):
        assert _coordinates(owner, current) == {"x": [40., 46., 55.], "y": [.4, -.1, .2]}


def test_append_rejects_stale_generation_source_failure_and_old_format(ordinary_archive, tmp_path):
    archive, first_id, incoming, request = ordinary_archive
    original = archive.read_bytes()
    with project_file.open_project_file(archive) as session:
        generation = session.store.snapshot()["generation"]
    with closing(PlotService()) as service:
        with pytest.raises(EngineError) as stale:
            service.append_project_file_xy(archive, request, expected_generation="obsolete")
        assert stale.value.reason_code == "project_file_generation_conflict"
        assert archive.read_bytes() == original

        old = tmp_path / "old.sciplot"
        with ZipFile(archive) as current, ZipFile(old, "w") as legacy:
            for name in current.namelist():
                payload = current.read(name)
                if name == "bundle.json":
                    payload = json.dumps({**json.loads(payload), "version": 0}).encode()
                legacy.writestr(name, payload)
        old_bytes = old.read_bytes()
        with pytest.raises(ProjectStoreError, match="bundle manifest"):
            service.append_project_file_xy(old, request, expected_generation=generation)
        assert old.read_bytes() == old_bytes

        incoming.write_bytes(incoming.read_bytes() + b"60,0.6\n")
        with pytest.raises(EngineError) as changed:
            service.append_project_file_xy(archive, request, expected_generation=generation)
        assert changed.value.reason_code == "semantic_attachment_source_unavailable"
        assert archive.read_bytes() == original
        assert service.open(archive)["plot_id"] == first_id


def test_append_does_not_overwrite_an_archive_saved_after_it_opened(ordinary_archive, monkeypatch):
    archive, first_id, _incoming, request = ordinary_archive
    with project_file.open_project_file(archive) as session:
        generation = session.store.snapshot()["generation"]
    publish = project_file.ProjectFileSession.save
    latest = None

    def save_after_competing_edit(session, *, expected_generation):
        nonlocal latest
        with monkeypatch.context() as writer:
            writer.setattr(project_file.ProjectFileSession, "save", publish)
            _save_axis_revision(archive, first_id, "Another temperature label (C)")
        latest = archive.read_bytes()
        return publish(session, expected_generation=expected_generation)

    monkeypatch.setattr(project_file.ProjectFileSession, "save", save_after_competing_edit)
    with closing(PlotService()) as service:
        with pytest.raises(EngineError) as conflict:
            service.append_project_file_xy(archive, request, expected_generation=generation)
        assert conflict.value.reason_code == "project_file_save_conflict"
        assert archive.read_bytes() == latest
        current = service.open(archive)
        assert current["plot_id"] == first_id and current["revision"] == 2


@pytest.mark.comprehensive
@pytest.mark.parametrize("writer", ["cli", "daily"])
def test_public_append_uses_observed_generation_and_opens_new_plot(ordinary_archive, writer):
    import os
    import signal
    import subprocess
    import sys

    import anyio
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _call, _parameters

    from sciplot_core._paths import REPO_ROOT
    from sciplot_core.plot_protocol.paths import read_owner

    archive, first_id, incoming, request = ordinary_archive
    request_file = archive.parent / "append.json"

    with socket_directory(prefix="sp-append-", dir="/tmp") as directory:
        socket = Path(directory) / "engine.sock"
        env = {**os.environ, "SCIPLOT_PYTHON": sys.executable, "SCIPLOT_ENGINE_SOCKET": str(socket)}

        def cli(*arguments, fails=False):
            run = subprocess.run([str(REPO_ROOT / "skill/scripts/sciplot"), "plot", *map(str, arguments), "--json"],
                                 env=env, cwd=archive.parent, capture_output=True, text=True, timeout=60, check=False)
            assert run.returncode == int(fails), run.stdout + run.stderr
            return json.loads(run.stdout)

        def cli_append(payload, generation, *, fails=False):
            request_file.write_text(json.dumps(payload), encoding="utf-8")
            return cli("append", archive.name, "--request", request_file, "--expected-generation", generation, fails=fails)

        parameters = _parameters(cli=True, profile="daily")
        parameters.env = {**(parameters.env or {}), **env}

        async def scenario():
            async with Client(parameters, read_timeout_seconds=60) as client:
                original = cli("open", archive.name, "--scope", "summary")
                target = {"target": str(archive), "description": {"scope": "summary"}}
                assert original == await _call(client, "sciplot_project_open", target)
                generation = original["generation"]
                call = {"target": str(archive), "expected_generation": generation, "request": request}
                unchanged = archive.read_bytes()
                unresolved = {"idempotency_key": "unresolved", "source": str(incoming)}
                if writer == "cli":
                    rejected = cli_append(unresolved, generation, fails=True)
                    assert rejected["reason_code"] == "project_file_append_unsupported"
                else:
                    rejected = await client.call_tool("sciplot_project_file_append", {**call, "request": unresolved})
                    assert rejected.is_error and rejected.structured_content["error"]["code"] == "project_file_append_unsupported"
                assert archive.read_bytes() == unchanged

                saved = (cli_append(request, generation) if writer == "cli"
                         else await _call(client, "sciplot_project_file_append", call))
                assert saved["status"] == "saved" and saved["generation"] != generation
                assert saved["plot_id"] != first_id and saved["project_id"] == original["project_id"]
                assert saved["next_step"]["action"] == "project.open"
                new_figure = await _call(client, "sciplot_project_open", saved["next_step"]["arguments"])
                assert all(new_figure[key] == saved[key] for key in ("plot_id", "revision", "scientific_hash", "generation"))
                assert cli("open", archive.name, "--figure", saved["plot_id"]) == new_figure
                assert cli("open", archive.name, "--figure", first_id) == {**original, "generation": saved["generation"]}
                selection = await client.call_tool("sciplot_project_open", target)
                assert selection.is_error and selection.structured_content["repair"]["generation"] == saved["generation"]

                published = archive.read_bytes()
                stale = cli_append({**request, "idempotency_key": "new-stale-key"}, generation, fails=True)
                assert stale["reason_code"] == "project_file_generation_conflict"
                incoming.unlink()
                replay = (await _call(client, "sciplot_project_file_append", call) if writer == "cli"
                          else cli_append(request, generation))
                assert replay == {**saved, "status": "already_saved"}
                assert archive.read_bytes() == published

        try:
            anyio.run(scenario)
        finally:
            if socket.exists():
                os.kill(read_owner(socket)["pid"], signal.SIGTERM)


@pytest.mark.comprehensive
def test_saved_same_archive_assembly_exports_exact_native_figures(ordinary_archive, capsys, monkeypatch):
    from importlib import import_module

    import anyio

    from sciplot_core.cli import main
    from sciplot_core.mcp_server.server import Adapter
    from sciplot_core.panel_assembly.schema import ARCHIVE_FIGURE_FIELDS, ARCHIVE_LAYOUT_MEMBER

    archive, first_id, incoming, request = ordinary_archive
    with closing(PlotService()) as service:
        first = service.open(archive, first_id)
        second = service.append_project_file_xy(archive, request, expected_generation=first["generation"])
    incoming.unlink()
    panels = []
    for column, plot in enumerate((first, second)):
        panels.append({"id": f"panel:{column}", "row": 0, "column": column, "source":
            {"kind": "archive_figure", "binding": {key: plot[key] for key in ARCHIVE_FIGURE_FIELDS}}})

    with project_file.open_project_file(archive) as session:
        original_members = session.store.observe_members(projection=False).selected["files"]
    original = archive.read_bytes()
    spec = {"grid": {"rows": 1, "columns": 2, "width_mm": 202, "height_mm": 100}, "panels": panels}
    argv = ["compose", "archive-save", str(archive), "--spec", json.dumps(spec), "--json"]
    output = archive.with_name("paper figures.pdf")

    def cli(*argv):
        code = main(list(argv))
        captured = capsys.readouterr()
        return code, json.loads(captured.out)

    code, planned = cli(*argv, "--plan")
    assert code == 0 and planned["status"] == "planned" and planned["revision"] == 0
    assert archive.read_bytes() == original and not output.exists()
    code, saved = cli(*argv)
    assert code == 0 and saved["status"] == "saved" and saved["revision"] == 0
    saved_bytes = archive.read_bytes()
    assert saved_bytes != original
    with project_file.open_project_file(archive) as session:
        current_members = session.store.observe_members(projection=False).selected["files"]
        assert all(current_members[name] == entry for name, entry in original_members.items())
        expected_page = {"project_id": session.project_id, "generation": session.opened_generation,
                         "page_id": "default", "revision": 0, "member_sha256": current_members[ARCHIVE_LAYOUT_MEMBER]["sha256"]}

    # A path change must not invalidate plot sources belonging to this one file.
    moved = archive.rename(archive.with_name("Renamed.sciplot"))

    async def reopened():
        result = await Adapter().call("sciplot_compose", {"request":
            {"action": "archive-inspect", "project_file": str(moved)}})
        assert not result.is_error and result.structured_content["source_validation"] == "current"
        return result.structured_content

    restored = anyio.run(reopened)
    assert restored["panels"] == saved["panels"] and restored["revision"] == 0
    assert moved.read_bytes() == saved_bytes
    assert restored["page_token"] == expected_page
    assert restored["generation"] == expected_page["generation"]
    assert "sciplot-open-" not in json.dumps(restored)
    assert "sha256" not in json.dumps({key: value for key, value in restored.items() if key != "page_token"})
    pdf_argv = ["compose", "archive-export-pdf", str(moved), "--expected-revision", "0", "--out"]
    from sciplot_core import native_process

    commands = []

    class ObservedWorker(native_process.PersistentWorker):
        def run(self, command, **kwargs):
            commands.append(command[3])
            return super().run(command, **kwargs)

        def close(self):
            assert native_process.active_worker() is None
            super().close()
            closed_starts.append(self.starts)

    closed_starts = []
    monkeypatch.setattr(native_process, "PersistentWorker", ObservedWorker)
    code, receipt = cli(*pdf_argv, str(output), "--json")
    assert code == 0 and receipt["revision"] == 0
    assert closed_starts == [1]
    assert commands == ["render-panel-pdf", "render-panel-pdf"]
    assert [item["evidence"]["source"] for item in receipt["panels"]] == [row["source"]["binding"] for row in panels]
    assert all(item["evidence"]["publication_qa"] == "passed"
               and item["evidence"]["physical_size"]["scale"] == 1.0 for item in receipt["panels"])
    assert "sciplot-open-" not in json.dumps(receipt)
    assert moved.read_bytes() == saved_bytes
    pdf_bytes = output.read_bytes()
    pymupdf = import_module("pymupdf")
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf:
        assert len(pdf) == 1 and pdf[0].get_drawings() and not pdf[0].get_images()
        assert {"a", "b"}.issubset(pdf[0].get_text().splitlines()) and "Cooling" in pdf[0].get_text()
        assert not pdf.embfile_names()
        for xref in range(1, pdf.xref_length()):
            assert "sciplot-open-" not in pdf.xref_object(xref)
            assert b"sciplot-open-" not in (pdf.xref_stream(xref) or b"")

    code, exists = cli(*pdf_argv, str(output), "--json")
    assert code == 1 and exists["reason_code"] == "assembly_output_exists"
    assert output.read_bytes() == pdf_bytes and moved.read_bytes() == saved_bytes
    assert closed_starts == [1, 0]  # No native process for a pre-existing destination.

    def disconnect(*args, **kwargs):
        raise native_process.NativeWorkerDisconnected("worker lost")

    interrupted = moved.with_suffix(".interrupted.pdf")
    with monkeypatch.context() as scoped:
        scoped.setattr(ObservedWorker, "run", disconnect)
        code, failure = cli(*pdf_argv, str(interrupted), "--json")
    assert code == 1 and failure["reason_code"] == "assembly_native_export_failed"
    assert closed_starts == [1, 0, 0] and not interrupted.exists()
    assert output.read_bytes() == pdf_bytes and moved.read_bytes() == saved_bytes

    _save_axis_revision(moved, second["plot_id"], "New source axis")
    changed_bytes = moved.read_bytes()
    rejected = moved.with_suffix(".rejected.pdf")
    code, failure = cli(*pdf_argv, str(rejected), "--json")
    assert code == 1 and failure["reason_code"] == "assembly_archive_source_stale"
    assert failure["issues"][0]["plot_id"] == second["plot_id"]
    assert not rejected.exists() and output.read_bytes() == pdf_bytes
    code, stale = cli("compose", "archive-inspect", str(moved), "--json")
    assert code == 0 and stale["source_validation"] == "stale"
    assert len(stale["source_issues"]) == 1 and moved.read_bytes() == changed_bytes

    # Only explicit replacement of the source in this revision changes the binding.
    spec = {"grid": stale["layout"], "panels": stale["panels"]}
    spec["panels"][1]["source"]["binding"] = stale["source_issues"][0]["current_source"]
    rebind_argv = ["compose", "archive-save", str(moved), "--spec", json.dumps(spec), "--json", "--expected-revision", "0"]
    code, rebound = cli(*rebind_argv)
    assert code == 0 and rebound["revision"] == 1 and rebound["source_validation"] == "current"
    assert rebound["panels"][0]["source"] == panels[0]["source"]
    code, wrong_revision = cli(*pdf_argv, str(rejected), "--json")
    assert code == 1 and wrong_revision["reason_code"] == "assembly_revision_conflict"
    assert not rejected.exists() and output.read_bytes() == pdf_bytes


    si = {"action": "archive-apply", "project_file": str(moved), "page_id": "si", "expected_revision": None,
          "operations": [
              {"op": "create_page", "name": "Supporting Information", "rows": 1, "columns": 1,
               "width_mm": 116, "height_mm": 94},
              {"op": "add_figure", "id": "freq", "plot_id": second["plot_id"], "row": 0, "column": 0},
          ]}
    async def apply_si():
        result = await Adapter().call("sciplot_compose", {"request": si})
        assert not result.is_error
        return result.structured_content
    saved_si = anyio.run(apply_si)
    assert saved_si["page_id"] == "si" and saved_si["revision"] == 0
    assert saved_si["panels"][0]["source"] == rebound["panels"][1]["source"]
    si_output = moved.with_suffix(".si.pdf")
    code, si_result = cli("compose", "archive-export-pdf", str(moved), "--page", "si",
                          "--expected-revision", "0", "--out", str(si_output), "--json")
    assert code == 0 and si_result["width_mm"] == 116
    assert si_result["panels"][0]["evidence"]["scientific_data_preserved"]

    _save_axis_revision(moved, second["plot_id"], "Newest source axis")
    code, impact = cli("compose", "archive-list", str(moved), "--json")
    assert code == 0 and [(item["page_id"], item["change"]) for item in impact["source_issues"]] == [
        ("default", "presentation"), ("si", "presentation")]
    current = impact["source_issues"][0]["current_source"]
    ops = [{"op": "rebind_figure", "id": "panel:1", "expected_plot_revision": current["revision"]}]
    code, rebound_default = cli("compose", "archive-apply", str(moved), "--page", "default",
                                "--expected-revision", "1", "--operations", json.dumps(ops), "--json")
    assert code == 0 and rebound_default["revision"] == 2
    assert rebound_default["panels"][0] == rebound["panels"][0]
    assert rebound_default["panels"][1]["source"]["binding"] == current
    code, result = cli("compose", "archive-export-pdf", str(moved), "--expected-revision", "2",
                       "--out", str(moved.with_suffix(".updated.pdf")), "--json")
    assert code == 0 and result["page_id"] == "default"
    code, stale_si = cli("compose", "archive-inspect", str(moved), "--page", "si", "--json")
    assert code == 0 and stale_si["source_validation"] == "stale" and stale_si["revision"] == 0
    assert output.read_bytes() == pdf_bytes and si_output.is_file()


def test_public_append_from_unused_archived_worksheet_after_move(tmp_path, monkeypatch, capsys):
    from jsonschema import Draft202012Validator
    from openpyxl import Workbook

    from sciplot_core.cli import main
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.mcp_server.daily_schema_projection import discovery_tool
    from sciplot_core.mcp_server.schemas import tool_definitions
    from sciplot_core.mcp_server.services import invoke_owner
    from sciplot_core.plot_protocol import client, rpc

    monkeypatch.setattr(managed_creation, "export_head", lambda *_: pytest.fail("append must not render"))
    workbook = Workbook()
    first_sheet = workbook.active
    first_sheet.title = "Original A"
    second = workbook.create_sheet("Unused B")
    for sheet, values in ((first_sheet, ((1, .2), (2, .4))), (second, ((4, 16), (5, 25)))):
        sheet.append(["Temperature (C)", "Heat Flow (W/g)"])
        for row in values:
            sheet.append(row)
    source = tmp_path / "Evidence.xlsx"
    workbook.save(source)
    original_hash = file_sha256(source)

    def cli(*args, code=0):
        assert main([*map(str, args), "--json"]) == code
        return json.loads(capsys.readouterr().out)

    initial = tmp_path / "Research.sciplot"
    intent_path = tmp_path / "intent.json"
    intent_path.write_text(json.dumps({"x": {"quantity": "temperature"}, "y": {"quantity": "heat_flow"},
        "selection": {"blocks": [{"source_id": "source:0", "table_id": "table:0", "block_id": "block:0"}]}}))
    created = cli("task", "create", source, "--intent", intent_path, "--rule", "ordinary_xy", "--project-file", initial)
    first_id = created["result"]["plot_id"]
    removed = source.rename(source.with_suffix(".stored-away"))
    moved = tmp_path / "Moved"
    moved.mkdir()
    archive = initial.rename(moved / initial.name)
    with project_file_figure(archive, first_id) as (_, owner, document):
        before_coords = _coordinates(owner, document)
        first_version = document["scientific_hash"]

    original_bytes = archive.read_bytes()
    result = cli("project", "sources", archive)
    assert len(result["sources"]) == 1
    source_id = result["sources"][0]["source_id"]
    assert result["sources"][0]["sha256"] == original_hash
    request = {"source_id": source_id, "sha256": original_hash}
    mcp = {"target": str(archive), "query": request}
    observed = invoke_owner("sciplot_project_file_sources", mcp)
    assert [item["sheet"] for item in observed["tables"]] == ["Original A", "Unused B"]
    query_path = tmp_path / "query.json"
    query_path.write_text(json.dumps({**request, "sheet": "Unused B"}))
    from sciplot_core.project_lifecycle import project_file_sources

    catalog_calls = 0
    original_catalog = project_file_sources._source_table_catalog

    def observe_catalog(*args, **kwargs):
        nonlocal catalog_calls
        catalog_calls += 1
        return original_catalog(*args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(project_file_sources, "_source_table_catalog", observe_catalog)
        exact = cli("project", "sources", archive, "--query", query_path)
    assert catalog_calls == 1
    assert exact["table"]["rows"][-1]["cells"] == ["5", "25"]
    assert archive.read_bytes() == original_bytes
    chosen = exact["blocks"][0]
    append = {"idempotency_key": "unused-worksheet",
              "archived_source": {**request, "table_id": chosen["candidate_id"], "block_id": chosen["block_id"]},
              "x": {"column_index": 0, "quantity": "temperature"}, "y": {"column_index": 1, "quantity": "heat_flow"}}
    append_path = tmp_path / "append.json"
    append_path.write_text(json.dumps(append))
    args = ["plot", "append", archive, "--request", append_path, "--expected-generation", result["generation"], "--direct"]
    saved = cli(*args)
    assert saved["status"] == "saved" and saved["plot_id"] != first_id
    written = archive.read_bytes()
    replay = cli(*args)
    assert replay == {**saved, "status": "already_saved"}
    monkeypatch.setattr(client, "call", lambda method, params: rpc.invoke(PlotService(), method, params))
    append_args = {"target": str(archive), "request": append, "expected_generation": result["generation"]}
    for profile in ("daily", "expert"):
        tool = next(tool for tool in tool_definitions(profile) if tool.name == "sciplot_project_file_append")
        if profile == "daily":
            tool = discovery_tool(tool)
        Draft202012Validator(tool.input_schema).validate(append_args)
    assert invoke_owner("sciplot_project_file_append", append_args) == replay
    assert archive.read_bytes() == written and file_sha256(removed) == original_hash
    with project_file_figure(archive, first_id) as (_, owner, document):
        assert document["scientific_hash"] == first_version and _coordinates(owner, document) == before_coords
    with project_file_figure(archive, saved["plot_id"]) as (session, owner, document):
        assert _coordinates(owner, document) == {"x": [4., 5.], "y": [16., 25.]}
        assert document["scientific"]["data_sources"][0]["path"] == str(source)
        assert document["scientific"]["data_sources"][0]["table_selection"]["sheet"] == "Unused B"
        assert list(session.store.snapshot()["sources"]) == [source_id]

    append["y"]["column_index"] = 3
    append_path.write_text(json.dumps(append))
    conflict = cli(*args, code=1)
    assert conflict["reason_code"] == "document_idempotency_conflict"
    assert archive.read_bytes() == written


@pytest.mark.comprehensive
def test_mixed_archive_assembly_exports_native_and_unmodified_stored_assets(ordinary_archive):
    from hashlib import sha256
    from importlib import import_module

    from PIL import Image

    from sciplot_core.panel_assembly.archive import compose_archive
    from sciplot_core.panel_assembly.schema import ARCHIVE_FIGURE_FIELDS

    pymupdf = import_module("pymupdf")
    archive, first_id, _, _ = ordinary_archive
    with closing(PlotService()) as service:
        first = service.open(archive, first_id)

    diagram = archive.with_name("independent diagram.pdf")
    photo = archive.with_name("independent photo.png")
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=100, height=80)
        page.insert_text((10, 30), "Vector diagram")
        page.draw_line((15, 45), (80, 60), color=(1, 0, 0))
        pdf.save(diagram)
    Image.new("RGB", (14, 20), (30, 85, 100)).save(photo)

    originals = {path: path.read_bytes() for path in (diagram, photo)}
    digests = {path: sha256(raw).hexdigest() for path, raw in originals.items()}
    panels = [{"id": "native", "row": 0, "column": 0,
               "source": {"kind": "archive_figure", "binding": {key: first[key] for key in ARCHIVE_FIGURE_FIELDS}}}]
    for column, path in enumerate(originals, 1):
        panels.append({"id": f"asset:{column}", "row": 0, "column": column, "source":
                       {"kind": "archive_asset_import",
                        "binding": {"path": str(path), "expected_sha256": digests[path]}}})

    saved = compose_archive({"action": "archive-save", "project_file": str(archive), "expected_revision": None,
                             "grid": {"rows": 1, "columns": 3, "width_mm": 285, "height_mm": 100},
                             "panels": panels})
    assert saved["status"] == "saved"
    for path, raw in originals.items():
        assert path.read_bytes() == raw
        path.unlink()
    saved_bytes = archive.read_bytes()
    moved = archive.rename(archive.with_name("portable mixed.sciplot"))
    output = moved.with_suffix(".pdf")
    receipt = compose_archive({"action": "archive-export-pdf", "project_file": str(moved),
                               "expected_revision": 0, "out": str(output)})
    assert moved.read_bytes() == saved_bytes
    evidences = [panel["evidence"] for panel in receipt["panels"]]
    assert evidences[0]["physical_size"]["scale"] == 1.0
    assert evidences[0]["publication_qa"] == "passed"
    assert [evidence["source_sha256"] for evidence in evidences[1:]] == list(digests.values())
    assert all(item["authority"] == "same_project_saved_asset" for item in evidences[1:])
    with pymupdf.open(output) as pdf:
        assert len(pdf) == 1
        page = pdf[0]
        assert "Vector diagram" in page.get_text()
        assert any(shape.get("color") == (1, 0, 0) for shape in page.get_drawings())
        assert any(image["width"] == 14 and image["height"] == 20 for image in page.get_image_info())


@pytest.mark.comprehensive
def test_saved_dsc_and_ftir_keep_native_science_after_originals_move(tmp_path, capsys):
    import pymupdf

    from sciplot_core.cli import main

    dsc = tmp_path / "cooling.csv"
    dsc.write_text("Temperature,Heat Flow\nC,W/g\nCooling,Cooling\n66,-0.023\n61,0.008\n61,\n53,-0.016\n")
    ftir = tmp_path / "two spectra.csv"
    ftir.write_text("Wavenumber,Transmittance,Wavenumber,Transmittance\ncm^-1,%,cm^-1,%\nA,A,B,B\n"
                    "1500,90,1300,10\n400,66,500,13\n1000,92,1100,11\n")
    archive = tmp_path / "Measurements.sciplot"
    cases = [
        (dsc, ["--rule", "dsc_curve", "--x", "temperature", "--y", "heat_flow"],
         {"Cooling": ([66., 61., 61., 53.], [-.023, .008, None, -.016], "W/g")}),
        (ftir, ["--rule", "ftir_spectrum", "--x", "wavenumber", "--x-direction", "descending",
                "--y", "transmittance", "--curve-display", "raw_overlay"],
         {"A": ([1500., 400., 1000.], [90., 66., 92.], "%"),
          "B": ([1300., 500., 1100.], [10., 13., 11.], "%")}),
    ]
    originals = {source: source.read_bytes() for source in (dsc, ftir)}

    def cli(*args, ok=True):
        code = main([*map(str, args), "--json"])
        reply = json.loads(capsys.readouterr().out)
        assert (code == 0) == ok, json.dumps(reply, ensure_ascii=False)
        return reply

    heads = []
    for source, args, expected in cases:
        directory = tmp_path / ("old " + source.stem)
        legacy = cli("task", "create", source, *args, "--out", directory,
                     "--task-dir", tmp_path / ("legacy-" + source.stem), "--full")
        assert legacy["status"] == "complete", legacy
        destination = (["--project-file", archive] if not heads else
                       ["--append-to", archive, "--expected-generation", heads[-1][0]["generation"]])
        saved = cli("task", "create", source, *args, *destination,
                    "--task-dir", tmp_path / ("portable-" + source.stem), "--full")
        assert saved["status"] == "complete", saved
        result = saved["result"]
        assert result["status"] == "saved" and result["revision"] == 0
        assert result["project_file"] == str(archive)
        heads.append((result, args[1], expected, next((directory / "pdf").glob("*.pdf"))))
    assert heads[0][0]["project_id"] == heads[1][0]["project_id"]
    stale_bytes = archive.read_bytes()
    refused = cli("task", "create", ftir, *cases[1][1], "--append-to", archive, "--expected-generation",
                  heads[0][0]["generation"], "--task-dir", tmp_path / "stale", "--full", ok=False)
    assert refused["blocker"]["reason_code"] == "project_file_generation_conflict", refused
    assert archive.read_bytes() == stale_bytes

    moved = archive.rename(tmp_path / "Continued.sciplot")
    for source, original in originals.items():
        assert source.read_bytes() == original
        source.unlink()
    for result, rule_id, expected, old_pdf in heads:
        plot_id = result["plot_id"]
        head = cli("plot", "open", moved, "--figure", plot_id, "--direct")
        assert head["revision_token"] == result["revision_token"]
        with project_file_figure(moved, plot_id) as (session, owner, document):
            assert document["scientific"]["provenance"]["managed"]["rule_id"] == rule_id
            assert session.project_id == result["project_id"]
            if rule_id == "ftir_spectrum":
                figure = figure_spec(document)
                xaxis = next(axis for axis in figure["views"][0]["axes"] if axis["id"] == "axis:x")
                scale = next(scale for scale in figure["scales"] if scale["id"] == xaxis["scale_id"])
                assert scale["direction"] == "descending"
        seen = {}
        for layer, spec in head["edit_targets"].items():
            if spec["kind"] != "layer":
                continue
            trace = cli("plot", "open", moved, "--figure", plot_id, "--scope", "curve_trace",
                        "--target-id", layer, "--point-start", 0, "--point-end",
                        4 if rule_id == "dsc_curve" else 3, "--direct")
            trace_expected = expected[trace["sample"]]
            assert trace["coordinates"]["y"]["original"]["unit"] == trace_expected[2]
            for axis, values in zip(("x", "y"), trace_expected[:2], strict=True):
                assert [point["original"][axis]["row_index"] for point in trace["points"]] == list(range(3, 3 + len(values)))
                assert [point["original"][axis]["value"] for point in trace["points"]] == values
                assert [point["mapped"][axis] for point in trace["points"]] == values
            seen[trace["sample"]] = trace_expected
        assert seen == expected
        revision = tmp_path / f"{rule_id}-revision.json"
        revision.write_text(json.dumps(head["revision_token"]))
        output = tmp_path / rule_id
        cli("plot", "export", moved, "--output-dir", output, "--plot-id", plot_id, "--revision", 0,
            "--revision-token", revision, "--direct")
        new_pdf, = output.glob("*.pdf")
        with pymupdf.open(new_pdf) as after, pymupdf.open(old_pdf) as before:
            assert len(before) == len(after) == 1
            assert after[0].rect == before[0].rect
            assert after[0].get_text() == before[0].get_text()
            assert after[0].get_drawings() and after[0].get_pixmap().samples == before[0].get_pixmap().samples
    assert moved.read_bytes() == stale_bytes


@pytest.mark.comprehensive
def test_daily_mcp_ftir_standalone_pending_choice_saves_only_approved_blocks(tmp_path):
    import anyio
    from test_mcp_stdio import _call, _parameters

    source = tmp_path / "spectra.csv"
    source.write_text("Wavenumber,Absorbance,Wavenumber,Absorbance,Wavenumber,Absorbance\n"
                      "cm^-1,a.u.,cm^-1,a.u.,cm^-1,a.u.\nA,A,B,B,C,C\n"
                      "1500,0.2,1300,0.5,1300,0.6\n400,0.3,500,0.6,600,0.7\n1000,0.4,1100,0.7,1200,0.8\n")
    archived = tmp_path / "Chosen spectra.sciplot"
    request = {"version": 1, "action": "create", "sources": [str(source)], "project_file": str(archived),
               "choose_columns": True, "curve_display": "raw_overlay", "intent": {
                   "rule_id": "ftir_spectrum", "x": {"quantity": "wavenumber", "direction": "descending", "unit": "cm^-1"},
                   "y": {"quantity": "absorbance", "unit": "a.u."}}}

    async def scenario():
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=60) as client:
            capabilities = await _call(client, "sciplot_task_capabilities", {"section": "request", "name": "create"})
            supported = capabilities["scientific_presentation"]["saved_scientific_curves"]["rule_ids"]
            assert {"dsc_curve", "ftir_spectrum"} <= set(supported) and "tga_curve" not in supported
            draft = await _call(client, "sciplot_task_start", {"request": request, "task_dir": str(tmp_path / "checkpoint")})
            assert draft["status"] == "needs_input" and not archived.exists()
            question = draft["question"]
            decision, = question["plan"]["decisions"]
            a, _, c = decision["options"]
            assert [block["block_id"] for block in (a, c)] == ["block:0", "block:2"]
            response = {"expected_question_id": question["question_id"], "confirm_plan": True, "choices": {"blocks": [a, c]}}
            stale = await client.call_tool("sciplot_task_resume", {"task": draft["task_dir"],
                "response": {**response, "expected_question_id": "f" * 64}})
            assert stale.is_error and not archived.exists()
            saved = await _call(client, "sciplot_task_resume", {"task": draft["task_dir"], "response": response})
            assert saved["status"] == "complete" and archived.is_file()
            return saved["result"]["plot_id"]

    plot_id = anyio.run(scenario)
    source.unlink()
    with project_file_figure(archived, plot_id) as (_session, _owner, document):
        assert {mapping["sample"] for mapping in document["scientific"]["mappings"].values()} == {"A", "C"}


@pytest.mark.comprehensive
def test_sealed_named_dsc_and_ftir_keep_exact_rows_and_native_delivery(tmp_path, monkeypatch, capsys):
    import pymupdf

    from sciplot_core.cli import main
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.project_lifecycle.project_file import ProjectFileSaveUnconfirmed, ProjectFileSession

    ftir = tmp_path / "old spectrometer filename.csv"
    ftir.write_text("Wavenumber,Transmittance,Wavenumber,Transmittance,Wavenumber,Transmittance\n"
                    "cm^-1,%,cm^-1,%,cm^-1,%\nE3,E3,E0,E0,E2,E2\n"
                    "1550,90,1300,10,1700,51\n430,66,500,13,450,38\n1000,92,1100,11,1200,57\n")
    dsc = tmp_path / "old calorimeter filename.csv"
    dsc.write_text("Temperature,Heat Flow\nC,W/g\nCooling,Cooling\n"
                   "66,-0.023\n61,0.008\n61,\n53,-0.016\n")
    hashes = {name: file_sha256(name) for name in (ftir, dsc)}

    def cli(*args, ok=True):
        code = main([*map(str, args), "--json"])
        reply = json.loads(capsys.readouterr().out)
        assert (code == 0) == ok, reply
        return reply

    def file(name, obj):
        output = tmp_path / (name + ".json")
        output.write_text(json.dumps(obj))
        return output

    original = tmp_path / "Independent archive.sciplot"
    d = cli("task", "create", dsc, "--rule", "dsc_curve", "--x", "temperature", "--y", "heat_flow",
            "--project-file", original, "--task-dir", tmp_path / "dsc-live", "--full")["result"]
    cli("task", "create", ftir, "--rule", "ftir_spectrum", "--x", "wavenumber", "--x-direction", "descending",
        "--y", "transmittance", "--curve-display", "raw_overlay", "--append-to", original,
        "--expected-generation", d["generation"], "--task-dir", tmp_path / "ftir-live", "--full")
    reference = tmp_path / "Reference native.sciplot"
    reference_ftir = cli("task", "create", ftir, "--rule", "ftir_spectrum", "--x", "wavenumber",
                        "--x-direction", "descending", "--y", "transmittance", "--curve-display", "raw_overlay",
                        "--source-block", "source:0/table:0/block:0", "--source-block", "source:0/table:0/block:2",
                        "--project-file", reference, "--task-dir", tmp_path / "ftir-live-selected", "--full")["result"]
    moved = original.rename(tmp_path / "Moved independent archive.sciplot")
    ftir.unlink()
    dsc.unlink()
    # A same-name replacement is intentionally not a matching original.
    ftir.write_text("Wavenumber,Transmittance\ncm^-1,%\n99999,1234\n88888,5678\n")
    base = cli("project", "sources", moved)
    by_hash = {item["sha256"]: item["source_id"] for item in base["sources"]}
    assert set(by_hash) == set(hashes.values())

    def append(request, generation, *, ok=True):
        return cli("plot", "append", moved, "--expected-generation", generation,
                   "--request", file("append", request), "--direct", ok=ok)

    def block(i, x, y):
        return {"table_id": "table:0", "block_id": f"block:{i}", "x_column_index": x, "y_column_index": y}

    def draft(source, name, blocks, x, y):
        sha = hashes[source]
        return {"mode": "plan", "expected_project_id": base["project_id"],
                "idempotency_key": "archive-named:" + name, "rule_id": name,
                "archived_source": {"source_id": by_hash[sha], "sha256": sha}, "blocks": blocks,
                "x": x, "y": {"quantity": y}}

    plan_ftir = draft(ftir, "ftir_spectrum", [block(2, 4, 5), block(0, 0, 1)],
                      {"quantity": "wavenumber", "direction": "descending"}, "transmittance")
    plan_dsc = draft(dsc, "dsc_curve", [block(0, 0, 1)], {"quantity": "temperature"}, "heat_flow")
    generation = base["generation"]
    before = moved.read_bytes()
    ftir_review = append(plan_ftir, generation)
    stale_dsc_review = append(plan_dsc, generation)
    assert ftir_review["status"] == stale_dsc_review["status"] == "needs_review"
    assert moved.read_bytes() == before
    assert [(item["sample"], item["coordinates"]["y"]["column_index"]) for item in ftir_review["blocks"]] == [
        ("E3", 1), ("E2", 5)]
    assert all(item["data_start_row"] == 3 and item["data_end_row"] == 6 for item in ftir_review["blocks"])
    assert str(ftir) not in json.dumps(ftir_review)
    assert str(dsc) not in json.dumps(stale_dsc_review)
    approval = ftir_review["apply_request"]
    lookup = {**approval, "mode": "lookup"}
    assert append(lookup, generation)["status"] == "not_found"
    assert append({**approval, "approval_id": "0" * 64}, generation, ok=False)["reason_code"] == (
        "project_file_archived_named_approval_changed")
    assert append({**plan_ftir, "expected_project_id": "different-project"}, generation, ok=False)["reason_code"] == (
        "project_file_identity_conflict")
    wrong = {**plan_ftir, "blocks": [block(0, 4, 5)]}
    assert append(wrong, generation, ok=False)["reason_code"] == "semantic_coordinate_mapping_required"
    wrong_sha = {**plan_ftir, "archived_source": {**plan_ftir["archived_source"], "sha256": "f" * 64}}
    assert append(wrong_sha, generation, ok=False)["reason_code"] == "project_file_source_not_found"
    for update in ({"rule_id": "tga_curve"}, {"curve_display": "stacked"},
                   {"x": {"quantity": "wavenumber", "direction": "ascending"}}):
        assert append({**plan_ftir, **update}, generation, ok=False)["reason_code"] == "project_file_archived_append_invalid"
    assert moved.read_bytes() == before

    real_save = ProjectFileSession.save
    writes = []

    def lost_reply(self, *_args, **kwargs):
        writes.append(self.path)
        real_save(self, *_args, **kwargs)
        raise ProjectFileSaveUnconfirmed("simulated lost HTTP/stdio reply after physical save")

    with monkeypatch.context() as patch:
        patch.setattr(ProjectFileSession, "save", lost_reply)
        assert append(approval, generation, ok=False)["reason_code"] == "project_file_save_unconfirmed"
        assert writes == [moved]
        recovered = append(lookup, generation)
        assert recovered["status"] == "already_saved"
        assert append(approval, generation) == recovered
        assert writes == [moved]
    assert recovered["generation"] != generation
    after_ftir = moved.read_bytes()
    assert append(stale_dsc_review["apply_request"], generation, ok=False)["reason_code"] == "project_file_generation_conflict"
    assert append(stale_dsc_review["apply_request"], recovered["generation"], ok=False)["reason_code"] == (
        "project_file_archived_named_approval_changed")
    assert moved.read_bytes() == after_ftir
    dsc_review = append(plan_dsc, recovered["generation"])
    saved_dsc = append(dsc_review["apply_request"], recovered["generation"])
    assert saved_dsc["status"] == "saved"
    final = moved.read_bytes()
    assert cli("project", "sources", moved)["sources"] == base["sources"]
    assert file_sha256(ftir) != hashes[ftir] and not dsc.exists()

    def inspect(archive, receipt, rule, expected, source_hash):
        head = cli("plot", "open", archive, "--figure", receipt["plot_id"], "--direct")
        assert head["revision_token"] == receipt["revision_token"]
        with project_file_figure(archive, receipt["plot_id"]) as (_, _, document):
            assert document["scientific"]["provenance"]["managed"]["rule_id"] == rule
            scales = {scale["dimension"]: scale for scale in figure_spec(document)["scales"]}
            if rule == "ftir_spectrum":
                assert scales["x"]["direction"] == "descending"
            assert {source["sha256"] for source in document["scientific"]["data_sources"]} == {source_hash}
        observed = {}
        for target, info in head["edit_targets"].items():
            if info["kind"] != "layer":
                continue
            trace = cli("plot", "open", archive, "--figure", receipt["plot_id"], "--scope", "curve_trace",
                        "--target-id", target, "--point-start", 0, "--point-end",
                        4 if rule == "dsc_curve" else 3, "--direct")
            x, y, x_col, y_col, y_unit = expected[trace["sample"]]
            for role, values, column in (("x", x, x_col), ("y", y, y_col)):
                assert [point["original"][role]["row_index"] for point in trace["points"]] == list(range(3, 3 + len(values)))
                assert [point["original"][role]["value"] for point in trace["points"]] == values
                assert [point["mapped"][role] for point in trace["points"]] == values
                assert trace["coordinates"][role]["original"]["column_index"] == column
                assert trace["coordinates"][role]["original"]["sha256"] == source_hash
            assert trace["coordinates"]["y"]["original"]["unit"] == y_unit
            observed[trace["sample"]] = expected[trace["sample"]]
        assert observed == expected
        output = tmp_path / (archive.stem + " " + rule + " " + receipt["plot_id"].replace(":", "-"))
        delivery = cli("plot", "export", archive, "--plot-id", receipt["plot_id"], "--revision", 0,
                       "--revision-token", file("revision", receipt["revision_token"]), "--output-dir", output, "--direct")
        pdf, = [item for item in delivery["exports"] if item["format"] == "pdf"]
        with pymupdf.open(pdf["path"]) as document:
            assert document[0].get_drawings() and not document[0].get_images()
            return (tuple(document[0].rect), document[0].get_text(), document[0].get_pixmap().samples)

    dsc_expected = {"Cooling": ([66., 61., 61., 53.], [-.023, .008, None, -.016], 0, 1, "W/g")}
    ftir_expected = {"E3": ([1550., 430., 1000.], [90., 66., 92.], 0, 1, "%"),
                     "E2": ([1700., 450., 1200.], [51., 38., 57.], 4, 5, "%")}
    assert inspect(moved, recovered, "ftir_spectrum", ftir_expected, hashes[ftir]) == inspect(
        reference, reference_ftir, "ftir_spectrum", ftir_expected, hashes[ftir])
    assert inspect(moved, saved_dsc, "dsc_curve", dsc_expected, hashes[dsc]) == inspect(
        moved, d, "dsc_curve", dsc_expected, hashes[dsc])
    assert moved.read_bytes() == final


def test_sealed_named_append_expert_wire_remains_closed_and_compact_daily_guides():
    from jsonschema import Draft202012Validator
    from sciplot_core.mcp_server.daily_schema_projection import discovery_tool
    from sciplot_core.mcp_server.schemas import tool_definitions

    expert = next(tool for tool in tool_definitions("expert") if tool.name == "sciplot_project_file_append")
    daily = discovery_tool(expert)
    req = {"target": "/tmp/closed.sciplot", "expected_generation": "observed", "request": {
        "mode": "plan", "expected_project_id": "project", "idempotency_key": "select-then-apply",
        "rule_id": "ftir_spectrum", "archived_source": {"source_id": "0" * 32, "sha256": "1" * 64},
        "blocks": [{"table_id": "table:0", "block_id": "block:2", "x_column_index": 4, "y_column_index": 5}],
        "x": {"quantity": "wavenumber", "direction": "descending"}, "y": {"quantity": "transmittance"}}}
    for tool in (expert, daily):
        assert Draft202012Validator(tool.input_schema).is_valid(req)
    validator = Draft202012Validator(expert.input_schema)
    inner = req["request"]
    for override in ({"mode": "apply"}, {"mode": "lookup"}, {"approval_id": "2" * 64},
                     {"curve_display": "stacked"}, {"x": {"quantity": "temperature", "direction": "descending"}},
                     {"y": {"quantity": "heat_flow"}}, {"blocks": [{"table_id": "table:0", "block_id": "block:2",
                                                                  "x_column_index": 4, "y_column_index": 5, "extra": 3}]}):
        assert not validator.is_valid({**req, "request": {**inner, **override}})
    for mode in ("apply", "lookup"):
        assert validator.is_valid({**req, "request": {**inner, "mode": mode, "approval_id": "2" * 64}})


@pytest.mark.comprehensive
@pytest.mark.parametrize("rows", [60, 10_000])
def test_fresh_ordinary_task_exposes_exact_axis_targets_without_reopening(tmp_path, monkeypatch, capsys, rows):
    from sciplot_core.cli import main
    from sciplot_core.project_lifecycle import project_file_append, project_file_catalog

    original = tmp_path / "dsc.csv"
    archive = tmp_path / "fresh.sciplot"
    original.write_text("Temperature,Heat Flow\nC,W/g\nS1,S1\n"
                        + "".join(f"{index / 100},{(index % 19) / 100}\n" for index in range(rows)))
    monkeypatch.setattr("platformdirs.user_state_path", lambda _: tmp_path / "state")
    with monkeypatch.context() as observe:
        def deny_open(*_args, **_kwargs):
            pytest.fail("fresh saved figure reopened an already sealed project")
        observe.setattr(project_file_append, "open_project_file", deny_open)
        observe.setattr(project_file_catalog, "open_project_file", deny_open)
        observe.setattr(project_file_catalog, "open_project_file_observation", deny_open)
        assert main(["task", "create", str(original), "--rule", "ordinary_xy", "--x", "temperature",
                     "--y", "heat_flow", "--project-file", str(archive), "--json"]) == 0
    created = json.loads(capsys.readouterr().out)
    receipt = created["result"]
    assert receipt["status"] == "saved" and receipt["revision"] == 0
    axes = receipt["edit_targets"]
    assert len(axes) == 2
    assert all(axis["kind"] == "axis" and set(axis["properties"]) == {"axis.label", "axis.ticks"}
               for axis in axes.values())
    assert receipt["next_step"]["action"] == "project.open"

    original.rename(tmp_path / "offline.csv")
    stamp = archive.stat().st_ino, archive.read_bytes()
    assert main(["plot", "open", str(archive), "--figure", receipt["plot_id"], "--scope", "summary",
                 "--direct", "--json"]) == 0
    reopened = json.loads(capsys.readouterr().out)
    assert axes == {key: value for key, value in reopened["edit_targets"].items() if value["kind"] == "axis"}
    assert all(reopened[field] == receipt[field] for field in (
        "project_id", "revision_token", "generation", "scientific_hash", "presentation_hash"))
    x_id, = (key for key, info in axes.items() if info["label"] == "Temperature (°C)")
    edit = tmp_path / "axis-intent.json"
    edit.write_text(json.dumps({"mode": "plan", "plot_id": receipt["plot_id"], "base_revision": 0,
                                "expected_project_id": receipt["project_id"],
                                "expected_revision": receipt["revision_token"], "idempotency_key": "label-axis",
                                "property": "axis.label", "target_id": x_id, "value": "Calibration T"}))
    assert main(["plot", "intent", str(archive), "--request", str(edit), "--direct", "--json"]) == 0
    approval = json.loads(capsys.readouterr().out)
    assert approval["status"] == "ready" and not approval["saved"]
    assert approval["before"] == "Temperature (°C)" and approval["after"] == "Calibration T"
    assert approval["apply_request"]["expected_revision"] == receipt["revision_token"]
    assert (archive.stat().st_ino, archive.read_bytes()) == stamp


def test_original_creation_recovery_replays_r0_without_fresh_axis_targets(tmp_path):
    from sciplot_core.project_lifecycle import project_file_append

    original = tmp_path / "measurements.csv"
    original.write_text("Temperature,Heat Flow\nC,W/g\nS1,S1\n1,3\n2,5\n3,7\n")
    request = _ordinary_request(original)
    other = tmp_path / "retry.sciplot"
    saved = project_file_append.project_file_create_xy(other, request, capabilities=COMPATIBILITY_CAPABILITIES)
    assert "edit_targets" in saved
    _save_axis_revision(other, saved["plot_id"], "Calibrated")
    original.unlink()
    persisted = other.read_bytes()
    found = project_file_append.project_file_create_xy(other, request, capabilities=COMPATIBILITY_CAPABILITIES)
    assert found["status"] == "already_saved" and found["revision_token"] == saved["revision_token"]
    assert "edit_targets" not in found
    assert other.read_bytes() == persisted


@pytest.mark.comprehensive
def test_daily_fresh_ordinary_axis_continuation_keeps_named_figure_contract(tmp_path):
    import anyio
    from socket_fixture_helpers import socket_directory
    from test_mcp_stdio import _call, _parameters

    original = tmp_path / "measurements.csv"
    original.write_text("Temperature,Heat Flow\nC,W/g\nRun one,Run one\n51,1\n54,2\n61,3\n")
    selected = tmp_path / "Measurements.sciplot"
    named = tmp_path / "Established DSC.sciplot"
    intent = {"x": {"quantity": "temperature"}, "y": {"quantity": "heat_flow"}}
    request = {"version": 1, "action": "create", "sources": [str(original)], "project_file": str(selected),
               "intent": {"rule_id": "ordinary_xy", **intent}}

    async def scenario(parameters):
        async with Client(parameters, read_timeout_seconds=60) as client:
            ordinary = (await _call(client, "sciplot_task_start", {
                "request": request, "task_dir": str(tmp_path / "ordinary"),
            }))["result"]
            special = (await _call(client, "sciplot_task_start", {
                "request": {**request, "project_file": str(named), "intent": {"rule_id": "dsc_curve", **intent}},
                "task_dir": str(tmp_path / "named"),
            }))["result"]
            assert ordinary["status"] == special["status"] == "saved"
            assert "edit_targets" not in special
            original.unlink()
            current = await _call(client, "sciplot_project_open", ordinary["next_step"]["arguments"])
            assert ordinary["edit_targets"] == {
                key: value for key, value in current["edit_targets"].items() if value["kind"] == "axis"}
            x_id, = (key for key, value in ordinary["edit_targets"].items() if value["label"] == "Temperature (°C)")
            approval = await _call(client, "sciplot_plot_intent", {"plot": str(selected), "request": {
                "mode": "plan", "plot_id": ordinary["plot_id"], "idempotency_key": "daily-axis",
                "base_revision": 0, "expected_project_id": ordinary["project_id"],
                "expected_revision": ordinary["revision_token"], "property": "axis.label", "target_id": x_id,
                "value": "Calibration temperature",
            }})
            assert approval["status"] == "ready" and not approval["saved"]

    with socket_directory(prefix="sp-r29-a-", dir="/tmp") as directory:
        parameters = _parameters(cli=True, profile="daily")
        parameters.env = {**(parameters.env or {}), "SCIPLOT_ENGINE_SOCKET": str(Path(directory) / "engine.sock")}
        anyio.run(scenario, parameters)
