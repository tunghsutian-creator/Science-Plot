from __future__ import annotations

import asyncio
import base64
import json
import subprocess
import sys
import threading
import time

import anyio
import pytest

pytest.importorskip("mcp")

from sciplot_core.mcp_server import server
from sciplot_core.mcp_server.errors import AdapterError, error_payload
from sciplot_core.mcp_server.resources import ResourceStore
from sciplot_core.mcp_server.schemas import tool_definitions
from sciplot_core.studio_core.annotation_schema import annotation_operation_capabilities

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jP1sAAAAASUVORK5CYII=")


def test_daily_discovery_does_not_start_the_execution_stack():
    # A fresh process distinguishes discovery imports from earlier tool calls.
    code = """
import sys
from sciplot_core.mcp_server.server import Adapter
Adapter("daily")
assert not any(m.startswith(("PyQt6", "veusz.", "sciplot_core.plot_editor")) for m in sys.modules)
for module in ("task_execution", "project_lifecycle.batch_publish",
               "project_lifecycle.project_file_save_as_publication", "plot_backends.veusz"):
    assert "sciplot_core." + module not in sys.modules, module
"""
    subprocess.run([sys.executable, "-c", code], check=True, timeout=60)


def test_tool_discovery_uses_closed_shared_operation_schema():
    tools = {item.name: item for item in tool_definitions()}
    from mcp_expected_roster import DAILY_TOOL_NAMES, EXPERT_ONLY_TOOL_NAMES

    assert tools.keys() == DAILY_TOOL_NAMES | EXPERT_ONLY_TOOL_NAMES
    daily = {item.name: item for item in tool_definitions("daily")}
    assert daily.keys() == DAILY_TOOL_NAMES
    start = server.Adapter("daily").tools["sciplot_task_start"]
    create = start.input_schema["properties"]["request"]["properties"]
    assert {"source", "rule_id", "sources", "intent", "project_file", "append_to", "out"} <= create.keys()
    assert {"rule_id", "x", "y"} <= create["intent"]["properties"].keys()
    assert all(name in start.description for name in ("tensile_curve", "intent.rule_id", "ordinary_xy", "rheology_frequency_sweep"))
    assert not any(key.startswith("sciplot_pdf_review_") for key in daily)
    from mcp.types import Tool
    from sciplot_core.mcp_server.daily_schema_projection import discovery_tool

    for tool in daily.values():
        original = tool.model_dump(by_alias=True, exclude_unset=True, exclude={"description"})
        published = discovery_tool(tool).model_dump(by_alias=True, exclude_unset=True, exclude={"description"})
        for optional in ({}, {"description": None}, {"description": ""}):
            variant = Tool.model_validate({**original, **optional})
            assert discovery_tool(variant).model_dump(by_alias=True, exclude_unset=True) == {**published, **optional}
    for operation, required in {
        "bundle_export": {"project", "output_dir"},
        "bundle_import": {"bundle", "output_dir"},
        "save_as": {"plot", "plot_id", "revision", "output_dir"},
        "file_save_as": {"target", "output_file", "expected_project_id", "expected_generation"},
        "file_append": {"target", "request", "expected_generation"},
        "file_sources": {"target", "query"},
        "file_catalog": {"target"},
    }.items():
        name = f"sciplot_project_{operation}"
        assert daily[name] == tools[name]
        assert set(daily[name].input_schema["required"]) == required
    for name in ("sciplot_project_file_add_series", "sciplot_project_file_replace_series_source"):
        assert daily[name] == tools[name]
        assert set(daily[name].input_schema["required"]) == {"target", "request"}
    for name in ("sciplot_project_legacy_redraw", "sciplot_project_legacy_convert"):
        assert set(daily[name].input_schema["required"]) == {"target", "output_dir"}
        assert daily[name].annotations.read_only_hint is False
    assert {"sciplot_pdf_review_create", "sciplot_pdf_review_read"} <= tools.keys()
    assert tools["sciplot_pdf_review_read"].annotations.read_only_hint is True
    assert tools["sciplot_pdf_review_create"].annotations.read_only_hint is False
    assert {"sciplot_intake_prepare", "sciplot_intake_table", "sciplot_intake_create"} <= tools.keys()
    assert tools["sciplot_intake_table"].annotations.read_only_hint is True
    assert {"sciplot_compose", "sciplot_compose_capabilities"} <= tools.keys()
    assert {"sciplot_project_open", "sciplot_plot_create", "sciplot_plot_describe", "sciplot_plot_patch",
            "sciplot_plot_intent", "sciplot_plot_render", "sciplot_plot_export", "sciplot_plot_rollback",
            "sciplot_plot_decide", "sciplot_plot_resume"} <= tools.keys()
    assert tools["sciplot_task_table_region"].annotations.read_only_hint is True
    for item in tools.values():
        assert item.input_schema["additionalProperties"] is False
        assert item.annotations.open_world_hint is False
    from test_task_capabilities import expand

    schema = expand(tools["sciplot_edit_preview"].input_schema)["properties"]["operations"]
    assert schema == annotation_operation_capabilities()["operations_schema"]
    assert tools["sciplot_task_capabilities"].annotations.read_only_hint is True
    assert tools["sciplot_project_inspect"].annotations.read_only_hint is True
    assert tools["sciplot_edit_apply"].annotations.read_only_hint is False
    assert tools["sciplot_task_start"].annotations.idempotent_hint is False
    assert tools["sciplot_task_find"].annotations.read_only_hint is True
    assert tools["sciplot_project_file_sources"].annotations.read_only_hint is True


@pytest.mark.parametrize("action", ["create", "read"])
def test_pdf_review_mcp_adapter_reaches_same_local_owner_without_a_model(tmp_path, monkeypatch, action):
    from sciplot_core.mcp_server.services import invoke_owner
    from sciplot_core.visual_review import pdf_review_binding

    calls = []
    payload = {"kind": "pdf_reference_test", "annotations": [{"text": "untrusted reference"}]}
    monkeypatch.setattr(pdf_review_binding, action + "_pdf_review",
                        lambda project, **kwargs: calls.append((project, kwargs)) or payload)
    arguments = {"project": str(tmp_path)}
    expected = {"review_id": "review-identity"}
    if action == "create":
        arguments.update(output_dir=str(tmp_path.parent / "review"), figure_id="figure-1")
        expected = {"review_dir": tmp_path.parent / "review", "figure_id": "figure-1"}
    else:
        arguments.update(review_id="review-identity")
    assert invoke_owner("sciplot_pdf_review_" + action, arguments) is payload
    assert calls == [(tmp_path, expected)]


def test_invalid_or_unknown_calls_never_reach_domain_owner(monkeypatch):
    monkeypatch.setattr(server, "invoke_owner", lambda *_: pytest.fail("invalid call reached owner"))

    async def scenario():
        adapter = server.Adapter()
        unknown = await adapter.call("exec_python", {})
        invalid = await adapter.call("sciplot_project_inspect", {"project": "/example", "code": "print(1)"})
        assert unknown.is_error and invalid.is_error
        assert unknown.structured_content["error"]["code"] == "unknown_tool"
        assert invalid.structured_content["error"]["code"] == "invalid_arguments"

    anyio.run(scenario)


def test_compact_result_keeps_editable_values_and_unknown_readiness(monkeypatch):
    full = {"kind": "sciplot_project_inspection", "status": "ok", "ready_to_use": None,
            "source": {"current": None}, "selected_figure": {"document_sha256": "a" * 64,
            "objects": {"/graph/x": {"settings": {"data": list(range(200))},
            "editable_fields": [{"setting_path": "/graph/x/Label/size", "current_value": "7pt"}]}}}}
    monkeypatch.setattr(server, "invoke_owner", lambda *_: full)

    async def scenario():
        adapter = server.Adapter()
        result = await adapter.call("sciplot_project_inspect", {"project": "/example"})
        payload = result.structured_content
        assert payload["ready_to_use"] is None and payload["source"]["current"] is None
        assert payload["selected_figure"]["objects"]["/graph/x"] == {"editable_fields": full["selected_figure"]["objects"]["/graph/x"]["editable_fields"]}
        restored = await adapter.call("sciplot_read_result", {"uri": payload["full_result_resource"]})
        assert restored.structured_content["result"] == full
        assert (await adapter.call("sciplot_project_inspect", {"project": "/example", "full": True})).structured_content == full

    anyio.run(scenario)


def test_preview_is_available_on_demand_as_immutable_image(tmp_path, monkeypatch):
    from hashlib import sha256

    path = tmp_path / "candidate.png"
    path.write_bytes(PNG)
    preview = {"path": str(path), "sha256": sha256(PNG).hexdigest()}
    reopened = {"kind": "sciplot_plot_description", "plot_type": "ManagedPlot", "status": "current",
                "recovery": {"phase": "needs_review", "preview": preview}}
    monkeypatch.setattr(server, "invoke_owner", lambda name, _: reopened if name == "sciplot_project_open"
                        else {"status": "ok", "preview": preview})

    async def scenario():
        adapter = server.Adapter()
        result = await adapter.call("sciplot_preview", {"project": "/example"})
        assert [item.type for item in result.content] == ["text", "resource_link"]
        uri = result.structured_content["preview_resource"]
        path.write_bytes(b"changed after preview")
        read = await adapter.call("sciplot_read_result", {"uri": uri})
        assert base64.b64decode(read.content[1].data) == PNG
        assert read.content[1].mime_type == "image/png"
        unknown = await adapter.call("sciplot_read_result", {"uri": "sciplot://result/" + "0" * 64})
        assert unknown.is_error and unknown.structured_content["error"]["code"] == "unknown_resource"

        arguments = {"target": "/exact-project", "figure_id": "second", "description": {"scope": "summary"}}
        daily = server.Adapter("daily")
        assert (await daily.call("sciplot_read_result", {"uri": uri})).is_error
        tampered = await daily.call("sciplot_project_open", arguments)
        assert "preview_resource" not in tampered.structured_content
        assert tampered.structured_content["resource_warnings"]
        path.write_bytes(PNG)
        current = await daily.call("sciplot_project_open", arguments)
        read = await daily.call("sciplot_read_result", {"uri": current.structured_content["preview_resource"]})
        assert base64.b64decode(read.content[1].data) == PNG
        reopened["status"] = "stale"
        stale = await server.Adapter("daily").call("sciplot_project_open", arguments)
        assert "preview_resource" not in stale.structured_content

    anyio.run(scenario)


def test_resource_store_never_reads_unregistered_paths_and_is_bounded(tmp_path):
    store = ResourceStore(byte_limit=12)
    first = store.add("first", "application/json", b"1" * 10)
    second = store.add("second", "application/json", b"2" * 10)
    with pytest.raises(AdapterError, match="returned in this connection"):
        store.get(first.uri)
    assert store.get(second.uri).data == b"2" * 10
    with pytest.raises(AdapterError, match="exceeds"):
        store.add("large", "application/json", b"3" * 13)
    with pytest.raises(AdapterError):
        store.get("file:///etc/passwd")
    preview = tmp_path / "preview.png"
    preview.write_bytes(PNG)
    link = tmp_path / "link.png"
    link.symlink_to(preview)
    with pytest.raises(AdapterError, match=r"^The generated preview must be an ordinary file\.$") as refused:
        store.add_preview(link)
    assert refused.value.code == "invalid_preview_resource"
    assert store.get(second.uri) == second
    with pytest.raises(AdapterError, match="changed after"):
        ResourceStore().add_preview(preview, expected_sha256="0" * 64)


def test_compact_query_keeps_visible_series_identity():
    value = server.compact_result({"selected_figure": {"objects": {
        "/graph/xy": {"name": "xy", "settings": {"key": "E3", "xData": "x_1", "yData": "y_1", "irrelevant": 50}},
    }}})
    assert value["selected_figure"]["objects"]["/graph/xy"]["display_context"] == {"key": "E3", "xData": "x_1", "yData": "y_1"}


def test_domain_calls_are_serialized_and_stdout_is_not_protocol(monkeypatch, capsys):
    active, maximum = 0, 0
    lock = threading.Lock()

    def invoke(*_):
        nonlocal active, maximum
        with lock:
            active += 1
            maximum = max(maximum, active)
        print("incidental domain diagnostic")
        time.sleep(0.01)
        with lock:
            active -= 1
        return {"status": "ok"}

    monkeypatch.setattr(server, "invoke_owner", invoke)

    async def scenario():
        adapter = server.Adapter()
        results = await asyncio.gather(*(adapter.call("sciplot_capabilities", {}) for _ in range(3)))
        assert all(not item.is_error for item in results)

    anyio.run(scenario)
    output = capsys.readouterr()
    assert maximum == 1 and output.out == ""
    assert output.err.count("incidental domain diagnostic") == 3


def test_failure_mapping_preserves_domain_codes_and_masks_unexpected_errors():
    class DomainError(ValueError):
        reason_code = "anchor_missing"

    assert error_payload(DomainError("No matching source point"))["error"]["code"] == "anchor_missing"
    assert error_payload(ValueError("The document revision is stale"))["error"]["code"] == "stale_revision"
    payload = error_payload(RuntimeError("internal secret traceback"))
    assert "secret" not in json.dumps(payload)
    assert payload["error"]["code"] == "execution_failed"


def test_cli_and_mcp_semantic_start_distinguish_missing_and_unreadable_data(tmp_path, monkeypatch, capsys):
    from sciplot_core import cli, task_semantic_creation

    unreadable = tmp_path / "unreadable.csv"
    original = "Time,Mass\ns,%\n0,100\n"
    unreadable.write_text(original)
    missing = tmp_path / "missing.csv"
    destination = tmp_path / "result.sciplot"

    def denied(path):
        assert path == unreadable
        raise PermissionError("raw operating system diagnostic")

    monkeypatch.setattr(task_semantic_creation, "file_sha256", denied)

    async def scenario():
        adapter = server.Adapter(profile="daily")
        for source, code, action, hint in (
            (missing, "source_not_found", "select_source_files", "Select an existing original data file"),
            (unreadable, "path_access_denied", "check_source_access", "Restore read access"),
        ):
            for archive in (False, True):
                request = {"version": 1, "action": "create", "sources": [str(source)],
                           "intent": {"x": {"quantity": "time"}, "y": {"quantity": "mass"}}}
                if archive:
                    request["project_file"] = str(destination)
                else:
                    request["out"] = str(tmp_path / "requested directory")
                request_file = tmp_path / "request.json"
                request_file.write_text(json.dumps(request))
                cli_task, mcp_task = tmp_path / "cli-task", tmp_path / "mcp-task"
                assert cli.main(["task", "start", "--request", str(request_file),
                                 "--task-dir", str(cli_task), "--json"]) == 1
                observed = json.loads(capsys.readouterr().out)
                response = await adapter.call("sciplot_task_start", {"request": request, "task_dir": str(mcp_task)})
                remote = response.structured_content
                assert response.is_error and not remote["ready_to_use"]
                assert code == observed["reason_code"] == remote["error"]["code"]
                assert hint in observed["message"] == remote["error"]["message"]
                assert "raw operating system diagnostic" not in observed["message"]
                assert observed["repair"] == remote["repair"]
                assert observed["repair"]["action"] == action and observed["repair"]["source"] == str(source)
                assert not any(path.exists() for path in (cli_task, mcp_task, destination, tmp_path / "requested directory"))

    anyio.run(scenario)
    assert unreadable.read_text() == original


def test_resource_failure_does_not_erase_completed_operation(monkeypatch):
    monkeypatch.setattr(server, "invoke_owner", lambda *_: {"status": "applied", "operation_id": "a" * 64,
        "preview": {"path": "/missing/preview.png"}})

    async def scenario():
        result = await server.Adapter().call("sciplot_edit_apply", {"project": "/example", "review_path": "/review.json"})
        assert not result.is_error
        assert result.structured_content["status"] == "applied"
        assert result.structured_content["resource_warnings"]

    anyio.run(scenario)


def test_attachment_task_route_is_shared_with_cli_skill_and_remains_small(tmp_path, monkeypatch):
    from jsonschema import Draft202012Validator
    from sciplot_core.mcp_server.server import INSTRUCTIONS
    from sciplot_core.mcp_server.schemas import tool_definitions

    tools = {tool.name: tool for tool in tool_definitions()}
    request = {"version": 1, "action": "create", "sources": ["/original/data.xlsx"],
               "intent": {"x": {"quantity": "time", "unit": "min"}, "y": {"quantity": "mass", "minimum": 95}}}
    assert Draft202012Validator(tools["sciplot_task_start"].input_schema).is_valid({"request": request})
    assert "Prefer task_start" in INSTRUCTIONS and "task_resume" in INSTRUCTIONS
    assert "Explicit expert" in INSTRUCTIONS and "plot_create" in INSTRUCTIONS
    assert "plot_create for source-bound creation" not in INSTRUCTIONS
    assert "sciplot_plot_create" in tools  # The advanced/compatibility API is retained.

    from sciplot_core import task_execution, task_semantic_creation
    from sciplot_core.plot_protocol.paths import TransportError
    from sciplot_core.task_storage import load_task

    path = tmp_path / "DSC.csv"
    original = b"Temperature,Heat flow\nC,W/g\nA,A\n30,-1.5\n50,1.25\n75,3\n"
    path.write_bytes(original)
    task_dir = tmp_path / "daily-task"
    managed = []
    monkeypatch.setattr(task_execution, "create_project", lambda *a, **k: pytest.fail("Daily eligible raw task tried Legacy"))

    def fail_transport(state, managed_request):
        managed.append(managed_request)
        raise TransportError("transport_unavailable", "Local transport unavailable")

    monkeypatch.setattr(task_semantic_creation, "execute_managed", fail_transport)

    async def scenario():
        adapter = server.Adapter("daily")
        result = await adapter.call("sciplot_task_start", {"request": {"version": 1, "action": "create",
            "source": str(path), "rule_id": "dsc_curve", "out": str(tmp_path / "requested directory")},
            "task_dir": str(task_dir)})
        assert result.is_error and result.structured_content["status"] == "blocked"
        assert (result.structured_content["blocker"]["reason_code"] == "transport_unavailable")
        await adapter.call("sciplot_task_resume", {"task": str(task_dir), "response": {"retry": True}})

    anyio.run(scenario)
    assert len(managed) == 2 and managed[0] == managed[1]
    recorded = load_task(task_dir)
    assert recorded["plan_confirmation"]["rule_id"] == "dsc_curve"
    assert {row["metric"] for row in recorded["analysis_metrics"]} == {
        "maximum_absolute_heat_flow_slope_temperature_C", "maximum_absolute_heat_flow_temperature_C"}
    assert path.read_bytes() == original


def test_held_typed_review_publishes_its_single_exact_after_preview(monkeypatch):
    from hashlib import sha256

    proof = sha256(PNG).hexdigest()
    payload = {"status": "needs_review", "held_review_unchanged": True,
               "preview": {"base64": base64.b64encode(PNG).decode(), "mime_type": "image/png", "sha256": proof}}
    monkeypatch.setattr(server, "invoke_owner", lambda *_: payload.copy())

    async def scenario():
        adapter = server.Adapter("daily")
        result = await adapter.call("sciplot_plot_intent", {"plot": "/renamed.sciplot",
            "request": {"mode": "recover", "review_id": "a" * 64}})
        assert not result.is_error
        assert not result.structured_content["preview"].get("base64")
        resources = result.structured_content["preview_resources"]
        assert set(resources) == {"after"}
        media = await adapter.call("sciplot_read_result", {"uri": resources["after"]})
        assert media.content[1].mime_type == "image/png"
        assert base64.b64decode(media.content[1].data) == PNG

    anyio.run(scenario)
