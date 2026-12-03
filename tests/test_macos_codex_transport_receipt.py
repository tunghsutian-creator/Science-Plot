"""The optional client check consumes the same qualified native candidate."""

import asyncio
import json
from copy import deepcopy
from pathlib import Path

import pytest

from distribution.macos import codex_probe, verification
from distribution.macos.codex_transport_receipt import qualify_codex_connection, read_transport_receipt
from distribution.macos.identity import bundle_snapshot, content_digest, file_hash
from distribution.macos.mcp_probe import tool_contract_digest
from test_macos_release import _app, _mock_runtime


def _qualified_first(root, command):
    training = root / "first-figure"
    project = training / "reopened project/SciPlot-first-figure.sciplot"
    project.parent.mkdir(parents=True)
    project.write_bytes(b"already adopted editable training bytes")
    prior = {"plot_id": "training", "revision": 0}
    figure = {"project_file": str(project), "project_id": "qualified", "plot_id": "training", "generation": "sealed",
              "revision": 1, "scientific_hash": "same", "presentation_hash": "adjusted"}
    request = {"plot_id": figure["plot_id"], "base_revision": prior["revision"], "idempotency_key": "reviewed",
               "expected_project_id": figure["project_id"], "expected_revision": prior}
    publications = {}
    for kind, subfolder in (("historical", "saved-r0-native"), ("current", "current-r1-native")):
        scope = training / subfolder
        scope.mkdir()
        files = {}
        for name in ("pdf", "tiff_300", "source_data"):
            output = scope / name
            output.write_text(kind + ":" + name)
            files[name] = str(output)
        publications[kind] = {"files": files, "hashes": {name: file_hash(Path(f)) for name, f in files.items()}}
    tools = [dict(name=n, description=n, inputSchema={"type": "object"}, outputSchema=None)
             for n in ("sciplot_capabilities", "sciplot_task_capabilities", "sciplot_plot_resume", "sciplot_project_open")]
    mcp = {"status": "passed", "transport": "mcp_stdio", "profile": "daily", "command_sha256": file_hash(command),
           "tool_count": len(tools), "tool_contract_sha256": tool_contract_digest(tools), "task_contract_sha256": "task-1",
           "first_figure": {"status": "passed", "claim": "synthetic_first_figure_over_stdio_not_real_ai_client_acceptance",
                            "project": str(project), "figure": figure, "publication": publications,
                            "recovery": {"status": "already_saved", "previous_revision_token": prior,
                                         "revision_token": {"plot_id": "training", "revision": 1}, "transport_restart": {
                                "claim": "closed_and_restarted_official_stdio_and_plot_engine"}},
                            "read_only_transport_receipt": {"request": request, "project_sha256": file_hash(project)}}}
    return mcp, {tool["name"]: tool for tool in tools}


def _transport_callable(receipt, calls, *, mutate=False, wrong_generation=False):
    async def invoke(name, arguments):
        calls.append(name)
        if name == "sciplot_capabilities":
            assert arguments == {}
            return {"transport": "mcp_stdio", "model_configuration_required": False}
        if name == "sciplot_task_capabilities":
            assert arguments == {}
            return {"kind": "sciplot_task_capabilities", "contract_sha256": receipt.task_contract_sha256}
        if name == "sciplot_project_open":
            assert arguments == {"target": str(receipt.project), "figure_id": receipt.request["plot_id"],
                                 "description": {"scope": "summary"}}
            return {**receipt.figure, "kind": "sciplot_project_file_summary",
                    "revision_token": receipt.revision_token} | ({"generation": "wrong"} if wrong_generation else {})
        assert name == "sciplot_plot_resume"
        assert arguments == {"plot": str(receipt.project), "request": receipt.request}
        if mutate:
            receipt.project.write_text("unexpected archive write")
        return {**{k: v for k, v in receipt.figure.items() if k != "generation"},
                "status": "already_saved", "saved": True, "revision_token": receipt.revision_token,
                "idempotency_key": receipt.request["idempotency_key"]}
    return invoke


def test_codex_transport_does_only_four_reads_against_exact_saved_first_figure(tmp_path):
    app = _app(tmp_path)
    mcp, tools = _qualified_first(tmp_path, app / "Contents/MacOS/sciplot")
    receipt = read_transport_receipt(mcp, tmp_path, app / "Contents/MacOS/sciplot")
    calls = []
    result = asyncio.run(qualify_codex_connection(_transport_callable(receipt, calls), {"tools": tools}, receipt))
    assert result["status"] == "passed" and result["native_workflow_repeated"] is False
    assert result["model_calls"] == 0 and result["verified_publication_files"] == 6
    assert calls == ["sciplot_capabilities", "sciplot_task_capabilities", "sciplot_plot_resume", "sciplot_project_open"]
    drift = deepcopy(tools)
    drift["sciplot_plot_resume"]["inputSchema"]["description"] = "changed"
    with pytest.raises(RuntimeError, match="exact qualified Daily tool contracts"):
        asyncio.run(qualify_codex_connection(_transport_callable(receipt, []), {"tools": drift}, receipt))
    with pytest.raises(RuntimeError, match="same qualified project generation"):
        asyncio.run(qualify_codex_connection(_transport_callable(receipt, [], wrong_generation=True), {"tools": tools}, receipt))
    with pytest.raises(RuntimeError, match="file seals"):
        asyncio.run(qualify_codex_connection(_transport_callable(receipt, [], mutate=True), {"tools": tools}, receipt))


def test_receipt_refuses_old_unqualified_outside_or_changed_native_witness(tmp_path):
    app = _app(tmp_path)
    command = app / "Contents/MacOS/sciplot"
    mcp, _ = _qualified_first(tmp_path, command)
    old = deepcopy(mcp)
    del old["first_figure"]["read_only_transport_receipt"]
    with pytest.raises(ValueError, match="predates"):
        read_transport_receipt(old, tmp_path, command)
    outside = deepcopy(mcp)
    outside["first_figure"]["publication"]["current"]["files"]["pdf"] = str(tmp_path / "unrelated.pdf")
    with pytest.raises(ValueError, match="exact retained"):
        read_transport_receipt(outside, tmp_path, command)
    duplicate = deepcopy(mcp)
    issued = duplicate["first_figure"]["publication"]["current"]
    issued["files"]["tiff_300"] = issued["files"]["pdf"]
    issued["hashes"]["tiff_300"] = issued["hashes"]["pdf"]
    with pytest.raises(ValueError, match="six distinct artifact paths"):
        read_transport_receipt(duplicate, tmp_path, command)
    tampered = Path(mcp["first_figure"]["publication"]["historical"]["files"]["pdf"])
    tampered.write_bytes(b"tampered")
    with pytest.raises(RuntimeError, match="file seals"):
        read_transport_receipt(mcp, tmp_path, command)


def test_requested_codex_transport_chains_to_one_verified_full_candidate(tmp_path, monkeypatch):
    app = _app(tmp_path)
    evidence = tmp_path / "qualified"
    requested_codex = tmp_path / "codex"
    calls = []
    tools = {}
    _mock_runtime(monkeypatch)

    def sdk(command, _environment, connection, *, first_figure_directory):
        assert first_figure_directory == evidence / "first-figure"
        assert connection == evidence / "connection"
        calls.append("full native once")
        payload, names = _qualified_first(evidence, command)
        tools.update(names)
        return payload

    async def scripted(codex, connection, command, output, *, receipt):
        assert codex == requested_codex and connection == evidence / "connection"
        assert command == app / "Contents/MacOS/sciplot" and output == evidence / "codex-transport"
        calls.append("scripted fresh client reads")
        return await qualify_codex_connection(_transport_callable(receipt, calls), {"tools": tools}, receipt)

    monkeypatch.setattr(verification, "verify_mcp", sdk)
    monkeypatch.setattr(codex_probe, "verify_codex", scripted)
    verified = verification.verify_app(app, evidence, candidate=True, codex=requested_codex, smoke=True)
    assert verified["status"] == "passed" and verified["codex_transport"]["native_workflow_repeated"] is False
    assert calls == ["full native once", "scripted fresh client reads", "sciplot_capabilities",
                     "sciplot_task_capabilities", "sciplot_plot_resume", "sciplot_project_open"]


def test_standalone_transport_accepts_only_same_bundle_manifest_before_starting_client(tmp_path, monkeypatch):
    app = _app(tmp_path)
    root = tmp_path / "qualified"
    root.mkdir()
    command = app / "Contents/MacOS/sciplot"
    mcp, tools = _qualified_first(root, command)
    report = root / "verification.json"
    report.write_text(json.dumps({"kind": "sciplot_macos_verification", "status": "passed", "first_figure_required": True,
        "bundle_sha256": content_digest(bundle_snapshot(app)),
        "build_manifest_sha256": file_hash(app / "Contents/Resources/build-manifest.json"), "mcp": mcp}))
    calls = []

    async def scripted(_codex, _connection, _command, _output, *, receipt):
        return await qualify_codex_connection(_transport_callable(receipt, calls), {"tools": tools}, receipt)

    monkeypatch.setattr(codex_probe, "verify_codex", scripted)
    targets = {"command": command, "connection_directory": root/"connection", "codex": tmp_path/"codex",
               "output": root/"new-transport-report"}
    assert codex_probe.verify_qualified_transport(report, **targets)["receipt_status"] == "already_saved"
    assert len(calls) == 4
    (app/"Contents/Resources/app/src/sciplot_core/__init__.py").write_text("# different application\n")
    with pytest.raises(ValueError, match="exact candidate bundle and build manifest"):
        codex_probe.verify_qualified_transport(report, **targets)
    assert len(calls) == 4
