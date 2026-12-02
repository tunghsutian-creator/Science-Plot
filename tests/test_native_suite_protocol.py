"""Bound native figures continue through CLI, official MCP and the UNIX engine."""

from socket_fixture_helpers import socket_directory

import json
import os
from pathlib import Path
import signal
import subprocess

import anyio
from mcp import Client
from mcp.client.stdio import StdioServerParameters
import pytest

from sciplot_core._paths import REPO_ROOT
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.plot_protocol.paths import read_owner
from test_native_suite_operations import suite as suite


@pytest.mark.comprehensive
def test_native_object_delta_and_selected_export_share_public_transports(suite, tmp_path):
    _workspace, _delivery, source, prepared, manifest = suite
    main, optional = [Path(item["path"]) for item in manifest["documents"]]
    optional.rename(tmp_path / "parked_optional.vsz")
    Path(manifest["native_result"]["figures"][1]["spec_path"]).rename(tmp_path / "parked_optional.spec.json")
    protected = {name: file_sha256(Path(name)) for name in [str(source), str(prepared),
        *manifest["documents"][1]["exports"], str(tmp_path / "parked_optional.vsz"),
        str(tmp_path / "parked_optional.spec.json")]}
    with socket_directory(prefix="sp-native-", dir="/tmp") as temporary:
        socket = Path(temporary) / "engine.sock"
        environment = {**os.environ, "SCIPLOT_ENGINE_SOCKET": str(socket)}
        engine_pid = None
        try:
            process = subprocess.run([str(REPO_ROOT / "skill/scripts/sciplot"), "plot", "open", str(main),
                "--scope", "summary", "--json"], cwd=REPO_ROOT, env=environment,
                capture_output=True, text=True, timeout=180)
            assert process.returncode == 0, process.stdout + process.stderr
            opened = json.loads(process.stdout)
            engine_pid = read_owner(socket)["pid"]
            assert opened["plot_type"] == "LegacyPlot"
            assert opened["object_operations"]["revision_semantics"] == "content_bound"
            assert opened["object_operations"]["patch"]["available"] is True
            request = {"plot_id": opened["plot_id"], "base_revision": opened["revision"],
                "idempotency_key": "public-native-note", "intent_class": "presentation", "changes": [
                {"op": "set", "target": ["annotation:graph1:note_0"],
                 "property": "annotation.y", "value": .82}]}

            async def scenario():
                parameters = StdioServerParameters(command=str(REPO_ROOT / "skill/scripts/sciplot"),
                    args=["mcp"], cwd=REPO_ROOT, env=environment)
                async with Client(parameters, read_timeout_seconds=180) as client:
                    described = await client.call_tool("sciplot_plot_describe", {"plot": str(main),
                        "description": {"scope": "edit", "target": "annotation:graph1:note_0", "property": "annotation.y"}})
                    assert not described.is_error, described.content
                    assert described.structured_content["current_value"] == .94
                    preview = await client.call_tool("sciplot_plot_patch", {"plot": str(main), "request": request})
                    assert not preview.is_error, preview.content
                    payload = preview.structured_content
                    assert payload["status"] == "needs_review"
                    committed = await client.call_tool("sciplot_plot_decide", {"plot": str(main),
                        "request": payload["next_step"]["request"]})
                    assert not committed.is_error, committed.content
                    result = committed.structured_content
                    assert result["status"] == "complete" and result["ready_to_use"] is True
                    assert result["scientific_hash_changed"] is False
                    assert result["transform_execution"]["executed"] == []
                    exported = await client.call_tool("sciplot_plot_export", {"plot": str(main)})
                    assert not exported.is_error, exported.content
                    assert exported.structured_content["selected_figures"] == ["Main"]
                    return result

            committed = anyio.run(scenario)
            recovery = {key: request[key] for key in ("plot_id", "base_revision", "idempotency_key")}
            recovery_path = tmp_path / "resume.json"
            recovery_path.write_text(json.dumps(recovery))
            replay = subprocess.run([str(REPO_ROOT / "skill/scripts/sciplot"), "plot", "resume", str(main),
                "--request", str(recovery_path), "--json"], cwd=REPO_ROOT, env=environment,
                capture_output=True, text=True, timeout=180)
            assert replay.returncode == 0, replay.stdout + replay.stderr
            resumed = json.loads(replay.stdout)
            assert resumed["replayed"] is True and resumed["revision"] == committed["revision"]
            assert resumed["ready_to_use"] is True
            assert len(resumed["exports"]) == 3
            assert {item["format"] for item in resumed["exports"]} == {"pdf", "tiff_300", "png_300"}
            assert {item["path"] for item in resumed["exports"]} == set(manifest["documents"][0]["exports"])
            assert all(file_sha256(Path(item["path"])) == item["sha256"] for item in resumed["exports"])
            assert {name: file_sha256(Path(name)) for name in protected} == protected
        finally:
            if engine_pid is None and socket.exists():
                engine_pid = read_owner(socket)["pid"]
            if engine_pid is not None:
                os.kill(engine_pid, signal.SIGTERM)


def test_native_suite_candidates_use_one_snapshot_without_reusing_source_bytes(tmp_path, monkeypatch):
    from sciplot_core.foundation.file_hashing import file_sha256
    from sciplot_core.project_commands import PreparedMutation, PreparedSource, ProjectCommand, ProjectCommands, ProjectMutation
    from sciplot_core.project_store import FileProjectStore
    from sciplot_core.workflow.native_suite_creation_facts import _prepared_mutation
    from sciplot_core.workflow.native_suite_generation import mutation

    paths = [tmp_path / f"{i}.csv" for i in range(8)]
    for i, path in enumerate(paths):
        path.write_text(f"x,y\n{i},2\n")
        path.chmod(0o640)
    store = FileProjectStore(tmp_path)
    baseline = store.snapshot(import_legacy=True)
    sources = [{"path": str(path), "sha256": file_sha256(path)} for path in paths]
    expected_sources = tuple(
        PreparedSource(baseline["files"][path.name]["file_id"], str(path), supplied["sha256"],
                       path.read_bytes(), mode=0o640)
        for path, supplied in zip(paths, sources, strict=True)
    )
    expected = PreparedMutation.from_values({}, {"native": "prepared"}, prepared_sources=expected_sources)
    snapshot = store.snapshot
    calls = []

    def observed_snapshot(*args, **kwargs):
        value = snapshot(*args, **kwargs)
        calls.append(value["generation"])
        return value

    monkeypatch.setattr(store, "snapshot", observed_snapshot)
    captured = _prepared_mutation(store, ProjectMutation({}, {"native": "prepared"}), sources)
    assert captured.prepared_digest == expected.prepared_digest
    assert calls == [baseline["generation"]]
    calls.clear()
    normal = mutation(store, {}, {"native": "prepared"}, sources=sources)
    assert normal.sources == [
        {"source_id": source.source_id, "path": source.locator, "version": source.version}
        for source in expected_sources
    ]
    assert calls == [baseline["generation"]]

    def drift_after_snapshot(*args, **kwargs):
        value = snapshot(*args, **kwargs)
        paths[-1].write_text("x,y\n9,9\n")
        return value

    monkeypatch.setattr(store, "snapshot", drift_after_snapshot)
    with pytest.raises(ValueError, match="differs from the registered generation"):
        _prepared_mutation(store, ProjectMutation({}, {"native": "prepared"}), sources)
    assert snapshot()["generation"] == baseline["generation"]

    paths[-1].write_bytes(expected_sources[-1].data)
    monkeypatch.setattr(store, "snapshot", observed_snapshot)
    app = ProjectCommands(store)
    candidate = _prepared_mutation(store, ProjectMutation({"result.json": b"old candidate"}, {}), sources)
    common = {"project_id": baseline["project_id"], "expected_generation": baseline["generation"],
              "read_set": {"result.json": None}, "write_set": ["result.json"]}
    stale = ProjectCommand.create("semantic_record", "stale-result", **common,
                                  request={"prepared_digest": candidate.prepared_digest})
    winner = ProjectCommand.create("semantic_record", "winning-result", **common, request={})
    app.execute(winner, lambda: ProjectMutation({"result.json": b"new result"}, {}))
    with pytest.raises(ValueError, match="changed|generation"):
        app.publish_prepared(stale, candidate)
    assert (tmp_path / "result.json").read_bytes() == b"new result"
