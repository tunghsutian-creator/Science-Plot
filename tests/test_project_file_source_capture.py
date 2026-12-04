"""A source-only command never creates a plot or edits measured bytes."""
from contextlib import closing
from io import BytesIO
import json
import os
from time import perf_counter

import anyio
from mcp import Client
import pytest
from openpyxl import Workbook, load_workbook

from sciplot_core.cli import main
from sciplot_core.project_commands import ProjectCommands
from sciplot_core.project_lifecycle.project_file_summary import project_file_read_session
from test_mcp_stdio import _call, _parameters


def _workbook(path, number=11):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "DSC data"
    for row in (["Temperature", "Heat Flow"], ["C", "W/g"], ["E2", "E2"],
                [66, number], [61, 0], [61, None], [53, -0.016]):
        sheet.append(row)
    hidden = workbook.create_sheet("Not selected")
    hidden.sheet_state = "hidden"
    hidden.append(["UNSELECTED_TEXT_NO_LEAK"])
    private = workbook.create_sheet("Full original only")
    private.sheet_state = "veryHidden"
    private.append(["HIDDEN_PRIVATE_SENTINEL_78219", 78219])
    workbook.save(path)
    return path


def _seed(tmp_path, capsys, *, name="Study"):
    archive = tmp_path / f"{name}.sciplot"
    source = tmp_path / f"{name}-seed.csv"
    source.write_text("Time,Force\ns,N\nSeed,Seed\n0,1\n1,2\n")

    def cli(*args, expected=0):
        code = main([*map(str, args), "--json"])
        payload = json.loads(capsys.readouterr().out)
        assert code == expected, payload
        return payload

    reply = cli("task", "create", source, "--x", "time", "--y", "force", "--project-file", archive,
                "--task-dir", tmp_path / f"{name}-task", "--full")["result"]
    assert reply["status"] == "saved"
    source.unlink()
    return archive, reply, cli


def _route(tmp_path, cli):
    def request(archive, payload, *, expected=0):
        file = tmp_path / "capture.json"
        file.write_text(json.dumps(payload))
        return cli("project", "source-capture", archive, "--request", file, expected=expected)
    return request


def _request(opened, paths, key):
    return {"mode": "plan", "expected_project_id": opened["project_id"], "expected_generation": opened["generation"],
            "idempotency_key": key, "paths": list(map(str, paths))}


@pytest.mark.comprehensive
def test_complete_workbook_and_csv_capture_is_one_generation_and_confirms_after_move(tmp_path, capsys, monkeypatch):
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.plot_backends.managed import ManagedVeuszCompiler
    from sciplot_core.project_lifecycle import project_file

    archive, seed, cli = _seed(tmp_path, capsys)
    workbook = _workbook(tmp_path / "Experiments.xlsx")
    csv = tmp_path / "Supporting.csv"
    csv.write_text("Time,Force\ns,N\nE3,E3\n0,1\n1,2\n")
    originals = [workbook.read_bytes(), csv.read_bytes()]
    hashes = [file_sha256(path) for path in (workbook, csv)]
    route = _route(tmp_path, cli)
    with project_file_read_session(archive) as opened:
        baseline = opened.store.snapshot()
    before = archive.read_bytes()

    def no_compile(*_a, **_k):
        pytest.fail("Storing explicitly selected originals invoked the compiler.")
    monkeypatch.setattr(ManagedVeuszCompiler, "compile_ir", no_compile)
    plan = route(archive, _request(seed, [workbook, csv], "Capture these two whole originals"))
    assert plan["status"] == "needs_approval" and archive.read_bytes() == before
    assert plan["sources"][0]["sheets"] == [
        {"name": "DSC data", "visibility": "visible"},
        {"name": "Not selected", "visibility": "hidden"},
        {"name": "Full original only", "visibility": "veryHidden"}]
    assert "hidden and very hidden" in plan["disclosure"]
    assert "HIDDEN_PRIVATE_SENTINEL" not in json.dumps(plan) and "UNSELECTED_TEXT" not in json.dumps(plan)
    assert [row["sha256"] for row in plan["sources"]] == hashes
    assert [row["size_bytes"] for row in plan["sources"]] == list(map(len, originals))
    approval = plan["apply_request"]
    cancelled = {"mode": "lookup", "approval": approval}
    assert route(archive, cancelled)["status"] == "not_saved" and archive.read_bytes() == before

    local, external = [], []
    real_private, real_outer = ProjectCommands.publish_prepared, project_file.ProjectFileSession.save

    def admitted(owner, command, mutation):
        started = perf_counter()
        record = real_private(owner, command, mutation)
        local.append((command, record["generation"], perf_counter() - started))
        return record

    def lose_reply(session, **options):
        started = perf_counter()
        result = real_outer(session, **options)
        external.append((result.generation, perf_counter() - started))
        raise project_file.ProjectFileSaveUnconfirmed(result)

    with monkeypatch.context() as lose:
        lose.setattr(ProjectCommands, "publish_prepared", admitted)
        lose.setattr(project_file.ProjectFileSession, "save", lose_reply)
        reply = route(archive, approval, expected=1)
    assert reply["reason_code"] == "project_file_source_capture_unconfirmed"
    assert len(local) == len(external) == 1 and local[0][1] == external[0][0]
    assert not local[0][0].write_set and len(local[0][0].source_trees) == 2
    committed = archive.read_bytes()
    assert committed != before
    moved = archive.rename(tmp_path / "Moved with complete originals.sciplot")
    workbook.unlink()
    csv.unlink()
    async def confirm_daily():
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=60) as client:
            assert "sciplot_project_file_source_capture" in {tool.name for tool in (await client.list_tools()).tools}
            payload = {"target": str(moved), "request": cancelled}
            result = await _call(client, "sciplot_project_file_source_capture", payload)
            malformed = await client.call_tool("sciplot_project_file_source_capture",
                                                  {**payload, "request": {**cancelled, "extra": "not approved"}})
            assert malformed.is_error and malformed.structured_content["error"]["code"] == "invalid_arguments"
            return result

    with capsys.disabled():
        saved = anyio.run(confirm_daily)
    assert saved["status"] == "already_saved" and saved["generation"] == external[0][0]
    assert route(moved, approval) == saved and moved.read_bytes() == committed
    assert "HIDDEN_PRIVATE_SENTINEL" not in json.dumps(saved)
    with project_file_read_session(moved) as opened:
        store = opened.store.snapshot()
        assert store["sequence"] == baseline["sequence"] + 1
        assert store["files"] == baseline["files"], "A source-only request must not add figures, revisions or pages."
        assert len(set(store["commands"]) - set(baseline["commands"])) == 1
        for original, row in zip(originals, saved["sources"], strict=True):
            stored = opened.store.resolve_source(row["source_id"], row["sha256"]).read_bytes()
            assert stored == original
        with closing(load_workbook(BytesIO(originals[0]), read_only=True)) as whole:
            assert whole["Full original only"].sheet_state == "veryHidden"
            assert whole["Full original only"]["A1"].value == "HIDDEN_PRIVATE_SENTINEL_78219"
    listing = cli("project", "sources", moved)
    assert set(hashes) <= {row["sha256"] for row in listing["sources"]}
    print(json.dumps({"private_stage_seconds": local[0][2], "outer_archive_save_seconds": external[0][1]}))


@pytest.mark.comprehensive
def test_capture_refuses_changed_original_wrong_project_bad_format_and_competing_save(tmp_path, capsys, monkeypatch):
    from sciplot_core.project_lifecycle import project_file

    archive, seed, cli = _seed(tmp_path, capsys)
    other, _, _ = _seed(tmp_path, capsys, name="Different Project")
    route = _route(tmp_path, cli)
    source = tmp_path / "Original.csv"
    raw = b"Time,Force\ns,N\nExact,Exact\n0,1\n1,2\n"
    source.write_bytes(raw)
    unknown = tmp_path / "unapproved.xlsx"
    unknown.write_bytes(b"Not a workbook")
    reference = archive.read_bytes()
    denied = route(archive, _request(seed, [source, unknown], "Malformed xlsx"), expected=1)
    assert denied["reason_code"] == "project_file_source_capture_invalid"
    assert archive.read_bytes() == reference
    plan = route(archive, _request(seed, [source], "Hold exact source bytes"))["apply_request"]
    denied = route(other, plan, expected=1)
    assert denied["reason_code"] == "project_file_identity_conflict" and archive.read_bytes() == reference
    time = source.stat()
    source.write_bytes(raw.replace(b"1,2", b"1,3"))
    os.utime(source, ns=(time.st_atime_ns, time.st_mtime_ns))
    refused = route(archive, plan, expected=1)
    assert refused["reason_code"] == "project_file_source_capture_changed" and archive.read_bytes() == reference
    source.write_bytes(raw)

    publish = ProjectCommands.publish_prepared
    def changes_after_private_stage(owner, command, mutation):
        result = publish(owner, command, mutation)
        source.write_bytes(raw.replace(b"1,2", b"1,4"))
        return result
    with monkeypatch.context() as after_stage:
        after_stage.setattr(ProjectCommands, "publish_prepared", changes_after_private_stage)
        refused = route(archive, plan, expected=1)
    assert refused["reason_code"] == "project_file_source_capture_changed" and archive.read_bytes() == reference
    source.write_bytes(raw)
    assert route(archive, {"mode": "lookup", "approval": plan})["status"] == "not_saved"

    competing = tmp_path / "Valid competitor.sciplot"
    competing.write_bytes(reference)
    cli("compose", "archive-apply", competing, "--page", "winner", "--operations",
        json.dumps([{"op": "create_page", "name": "Competing change", "rows": 1, "columns": 1,
                     "width_mm": 100, "height_mm": 75}]))
    winning = competing.read_bytes()
    real_save = project_file.ProjectFileSession.save

    def win(session, **options):
        competing.replace(archive)
        return real_save(session, **options)

    with monkeypatch.context() as rival:
        rival.setattr(project_file.ProjectFileSession, "save", win)
        denied = route(archive, plan, expected=1)
    assert denied["reason_code"] == "project_file_source_capture_conflict" and archive.read_bytes() == winning
    assert route(archive, plan, expected=1)["reason_code"] == "project_file_generation_conflict"
    assert route(archive, {"mode": "lookup", "approval": plan})["status"] == "not_saved"
    assert archive.read_bytes() == winning


@pytest.mark.comprehensive
def test_source_identity_is_exact_same_bytes_noop_and_same_name_distinct_bytes_survive(tmp_path, capsys):
    archive, seed, cli = _seed(tmp_path, capsys)
    route = _route(tmp_path, cli)
    folders = [tmp_path / name for name in ("a", "b", "copies")]
    for folder in folders:
        folder.mkdir()
    first, second = (_workbook(folders[i] / "Data.xlsx", number) for i, number in enumerate((11, 17)))
    fourth = folders[-1] / "Same complete bytes.xlsx"
    fourth.write_bytes(first.read_bytes())
    plan = route(archive, _request(seed, [first, second, fourth], "Two same-name distinct original versions"))
    one, two, same = plan["sources"]
    assert one["source_id"] != two["source_id"] and one["sha256"] != two["sha256"]
    assert one["file_name"] == two["file_name"] == "Data.xlsx"
    assert same["source_id"] == one["source_id"] and same["disposition"] == "already_captured"
    assert same["stored_file_name"] == "Data.xlsx"
    saved = route(archive, plan["apply_request"])
    before = archive.read_bytes()
    duplicate = route(archive, _request(saved, [fourth], "Already present under another name"))
    assert duplicate["status"] == "no_change" and "apply_request" not in duplicate
    assert archive.read_bytes() == before

    new = _workbook(first, 23)
    updates = route(archive, _request(saved, [new], "Another exact version at this explicit path"))
    planned, = updates["sources"]
    assert planned["source_id"] == one["source_id"] and planned["sha256"] not in {one["sha256"], two["sha256"]}
    later = route(archive, updates["apply_request"])
    assert later["status"] == "saved"
    with project_file_read_session(archive) as opened:
        state = opened.store.snapshot()["sources"]
        assert set(state[one["source_id"]]) == {one["sha256"], planned["sha256"]}
        assert set(state[two["source_id"]]) == {two["sha256"]}
