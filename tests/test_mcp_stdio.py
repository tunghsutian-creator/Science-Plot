from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import anyio
import pytest

pytest.importorskip("mcp")

from mcp import Client
from mcp.client.stdio import StdioServerParameters

from sciplot_core._paths import REPO_ROOT
from sciplot_core.foundation.file_hashing import file_sha256


def _parameters(*, cli=False, profile=None):
    args = ["mcp", *(["--profile", profile] if profile else [])] if cli else ["-m", "sciplot_core.mcp_server"]
    return StdioServerParameters(command=str(REPO_ROOT / "skill/scripts/sciplot") if cli else sys.executable,
        args=args, cwd=REPO_ROOT,
        env={**os.environ, "SCIPLOT_PYTHON": sys.executable, "PYTHONPATH": os.pathsep.join(filter(None, (str(REPO_ROOT / "src"), os.environ.get("PYTHONPATH", ""))))})


async def _call(client, name, arguments):
    result = await client.call_tool(name, arguments)
    assert not result.is_error, result.content
    return result.structured_content


@pytest.mark.comprehensive
def test_stdio_composition_intents_reopen_and_preserve_generated_image(tmp_path):
    from PIL import Image

    image = tmp_path / "generated micrograph.png"
    Image.new("RGB", (60, 40), "#8ba6a6").save(image)
    original = image.read_bytes()
    layout = tmp_path / "figure layout.json"

    async def scenario():
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=60) as client:
            capabilities = await _call(client, "sciplot_compose_capabilities", {})
            assert capabilities["authority"]["legacy"] == "exact saved VSZ"
            created = await _call(client, "sciplot_compose", {"request": {"action": "new", "layout": str(layout)}})
            assert created["revision"] == 0
            before = layout.read_bytes()
            invalid = await client.call_tool("sciplot_compose", {"request": {
                "action": "apply", "layout": str(layout), "expected_revision": 0,
                "operations": [{"op": "set_spacing", "gap_x_mm": 7, "gap_y_mm": 8, "unknown": True}]}})
            assert invalid.is_error and invalid.structured_content["error"]["code"] == "invalid_arguments"
            assert layout.read_bytes() == before
            selected = await _call(client, "sciplot_compose", {"request": {
                "action": "apply", "layout": str(layout), "expected_revision": 0,
                "operations": [{"op": "add_panel", "panel": {"id": "panel:a", "row": 0, "column": 0,
                                "source": {"kind": "image", "path": str(image)}}}]}})
            assert selected["revision"] == 1 and selected["panels"][0]["source_kind"] == "image"
            spaced = await _call(client, "sciplot_compose", {"request": {
                "action": "apply", "layout": str(layout), "expected_revision": 1,
                "operations": [{"op": "set_spacing", "gap_x_mm": 7, "gap_y_mm": 8}]}})
            assert spaced["revision"] == 2 and spaced["layout"]["gap_y_mm"] == 8
            stale = await client.call_tool("sciplot_compose", {"request": {
                "action": "apply", "layout": str(layout), "expected_revision": 1,
                "operations": [{"op": "set_label", "id": "panel:a", "label": "OLD"}]}})
            assert stale.is_error and stale.structured_content["error"]["code"] == "assembly_revision_conflict"
        async with Client(_parameters(), read_timeout_seconds=60) as client:
            reopened = await _call(client, "sciplot_compose", {"request": {
                "action": "inspect", "layout": str(layout), "check_sources": True}})
            assert reopened["revision"] == 2 and reopened["source_validation"] == "current"
            assert reopened["panels"][0]["label"] is None

    anyio.run(scenario)
    assert image.read_bytes() == original


@pytest.mark.comprehensive
def test_official_stdio_client_discovery_and_error_recovery():
    async def scenario():
        async with Client(_parameters(cli=True), read_timeout_seconds=60) as client:
            tools = await client.list_tools()
            discovered = {tool.name: tool for tool in tools.tools}
            assert len(discovered) == len(tools.tools) == 61
            assert {"sciplot_project_file_catalog", "sciplot_project_file_style_cohort",
                    "sciplot_sample_style_capture", "sciplot_project_file_source_capture"} <= discovered.keys()
            assert {"sciplot_project_bundle_export", "sciplot_project_bundle_import"} <= discovered.keys()
            assert {"sciplot_intake_prepare", "sciplot_intake_table", "sciplot_intake_create"} <= discovered.keys()
            assert "sciplot_plot_intent" in discovered
            recovery = discovered["sciplot_plot_resume"].input_schema
            assert recovery["additionalProperties"] is False
            assert set(recovery["required"]) == {"plot", "request"}
            request = recovery["properties"]["request"]
            assert request["additionalProperties"] is False
            assert set(request["required"]) == {"plot_id", "base_revision", "idempotency_key"}
            assert set(request["properties"]) == {*request["required"], "expected_project_id", "expected_revision"}
            assert request["properties"]["expected_project_id"] == {
                "type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$",
            }
            assert request["properties"]["expected_revision"]["additionalProperties"] is False
            caps = await _call(client, "sciplot_capabilities", {})
            assert caps["transport"] == "mcp_stdio"
            assert caps["model_configuration_required"] is False
            index = await _call(client, "sciplot_task_capabilities", {})
            definition = await _call(client, "sciplot_task_capabilities", {
                "section": "request", "name": "create", "expected_contract_sha256": index["contract_sha256"]})
            variants = definition["schema"]["oneOf"]
            assert all(item["properties"]["action"]["const"] == "create"
                       and item["additionalProperties"] is False for item in variants)
            required_variants = {frozenset(item["required"]) for item in variants}
            assert len(variants) == len(required_variants)
            assert required_variants == {
                frozenset({"version", "action", "source"}),
                frozenset({"version", "action", "sources", "intent"}),
                frozenset({"version", "action", "source", "categorical"}),
                frozenset({"version", "action", "source", "heatmap"}),
            }
            stale = await client.call_tool("sciplot_task_capabilities", {
                "section": "request", "name": "create", "expected_contract_sha256": "0" * 64})
            assert stale.is_error
            error = await client.call_tool("sciplot_project_inspect", {"project": "/missing/sciplot"})
            assert error.is_error and error.structured_content["ready_to_use"] is False
            assert (await _call(client, "sciplot_capabilities", {}))["transport"] == "mcp_stdio"
            assert not (await client.list_resources()).resources
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=60) as client:
            from jsonschema import Draft202012Validator

            daily_tools = (await client.list_tools()).tools
            daily = {tool.name: tool for tool in daily_tools}
            assert {"sciplot_task_start", "sciplot_task_resume", "sciplot_task_edit", "sciplot_read_result",
                    "sciplot_plot_export", "sciplot_plot_resume", "sciplot_plot_decide", "sciplot_compose",
                    "sciplot_project_legacy_redraw", "sciplot_project_legacy_convert", "sciplot_plot_deliver",
                    "sciplot_project_bundle_export", "sciplot_project_bundle_import", "sciplot_project_save_as",
                    "sciplot_project_file_append", "sciplot_project_file_add_series", "sciplot_project_file_replace_series_source",
                    "sciplot_project_file_save_as", "sciplot_sample_style_capture",
                    "sciplot_project_file_style_cohort", "sciplot_project_file_source_capture"} <= daily.keys()
            assert daily.keys() < discovered.keys()
            assert daily["sciplot_plot_resume"].input_schema == recovery
            compose = daily["sciplot_compose"]
            expert_compose = discovered["sciplot_compose"]
            assert "compose_capabilities" in compose.description
            assert compose.description != expert_compose.description
            def compose_variants(tool):
                return {item["properties"]["action"]["const"]: item
                        for item in tool.input_schema["properties"]["request"]["oneOf"]}

            daily_compose, full_compose = compose_variants(compose), compose_variants(expert_compose)
            assert daily_compose.keys() == full_compose.keys()
            assert {k: v for k, v in daily_compose.items() if k != "archive-review"} == {
                k: v for k, v in full_compose.items() if k != "archive-review"}
            authoritative = await _call(client, "sciplot_compose_capabilities", {})
            assert authoritative["request_schema"] == expert_compose.input_schema["properties"]["request"]
            compact_review = daily_compose["archive-review"]["properties"]["edit"]
            assert compact_review["properties"]["action"]["enum"] == ["archive-save", "archive-apply"]
            assert daily["sciplot_plot_export"].input_schema == discovered["sciplot_plot_export"].input_schema
            assert "only the rows it uses" in daily["sciplot_plot_export"].description
            for tool in daily_tools:
                Draft202012Validator.check_schema(tool.input_schema)
            append_validator = Draft202012Validator(daily["sciplot_project_file_append"].input_schema)
            append_arguments = {
                "target": "/saved/Study.sciplot",
                "expected_generation": "current-generation",
                "request": {
                    "idempotency_key": "add-figure", "template_definition": {}, "data_binding": {},
                    "rule_id": "ordinary_xy", "storage": "project_store_v2",
                },
            }
            assert append_validator.is_valid(append_arguments)
            append_arguments["request"]["rule_id"] = "rheology_frequency_sweep"
            assert append_validator.is_valid(append_arguments)
            append_arguments["request"]["rule_id"] = "uvvis_spectrum"
            assert not append_validator.is_valid(append_arguments)

            def discovery_size(items):
                payload = [tool.model_dump(mode="json", by_alias=True, exclude_none=True) for tool in items]
                return len(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode())
            assert discovery_size(daily_tools) < discovery_size(tools.tools) / 5
            bad = {"request": {"version": 1, "action": "create", "surprise": True}}
            assert Draft202012Validator(daily["sciplot_task_start"].input_schema).is_valid(bad)
            rejected = await client.call_tool("sciplot_task_start", bad)
            assert rejected.is_error and rejected.structured_content["error"]["code"] == "invalid_arguments"
            hidden = await client.call_tool("sciplot_plot_create", {})
            assert hidden.is_error and hidden.structured_content["error"]["code"] == "unknown_tool"
            assert "--profile expert" in hidden.structured_content["error"]["message"]
            current = await _call(client, "sciplot_task_capabilities", {"section": "request", "name": "create"})
            assert current["schema"] == definition["schema"]
        async with Client(_parameters(cli=True, profile="expert"), read_timeout_seconds=60) as client:
            assert (await client.list_tools()).tools == tools.tools

    anyio.run(scenario)


@pytest.mark.comprehensive
def test_stdio_native_preview_style_apply_export_and_new_connection(tmp_path):
    source = tmp_path / "UVvis.csv"
    source.write_text("Wavelength,Absorbance\nnm,a.u.\nA,A\n400,1\n450,3\n500,2\n", encoding="utf-8")
    raw = source.read_bytes()
    setup = subprocess.run([str(REPO_ROOT / "skill/scripts/sciplot"), "studio", str(source),
        "--out", str(tmp_path / "Visible"), "--rule", "uvvis_spectrum", "--export", "pdf,tiff_300", "--json"],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=180, check=False)
    assert setup.returncode == 0, setup.stdout + setup.stderr
    created = json.loads(setup.stdout)
    project, document = created["project_dir"], Path(created["document"])
    original = file_sha256(document)

    async def scenario():
        async with Client(_parameters(), read_timeout_seconds=180) as client:
            summary = await _call(client, "sciplot_project_inspect", {"project": project})
            figure_id = summary["primary_figure_id"]
            selected = await _call(client, "sciplot_project_inspect", {"project": project, "figure_id": figure_id})
            field = next(item for item in selected["selected_figure"]["objects"]["/page1/graph1/x"]["editable_fields"]
                if item["setting_path"].endswith("/Label/size"))
            operations = [{"op": "set_style", "object_path": "/page1/graph1/x", "setting_path": field["setting_path"],
                "expected_value": field["current_value"], "value": "9pt"}]
            review = await _call(client, "sciplot_edit_preview", {"project": project, "figure_id": figure_id,
                "expected_document_sha256": original, "operations": operations, "output_dir": str(tmp_path / "preview")})
            assert file_sha256(document) == original
            assert review["scientific_audit"]["status"] == "passed"
            resource = await client.read_resource(review["preview_resource"])
            assert base64.b64decode(resource.contents[0].blob).startswith(b"\x89PNG")
            image = await client.call_tool("sciplot_read_result", {"uri": review["preview_resource"]})
            assert image.content[1].type == "image"
            applied = await _call(client, "sciplot_edit_apply", {"project": project, "review_path": review["review_path"]})
            assert applied["status"] == "applied"
            retried = await _call(client, "sciplot_edit_apply", {"project": project, "review_path": review["review_path"]})
            assert retried["status"] == "already_applied"
            exported = await _call(client, "sciplot_export", {"project": project})
            assert exported["studio_run"]["ready_to_use"] is True
        async with Client(_parameters(), read_timeout_seconds=180) as client:
            resumed = await _call(client, "sciplot_project_inspect", {"project": project, "figure_id": figure_id})
            assert resumed["selected_figure"]["document_sha256"] == file_sha256(document) != original
            assert resumed["delivery"]["current"] is True
            unknown = await client.call_tool("sciplot_read_result", {"uri": review["preview_resource"]})
            assert unknown.is_error

    anyio.run(scenario)
    assert source.read_bytes() == raw


@pytest.mark.comprehensive
@pytest.mark.parametrize("defer_export", [False, True])
def test_stdio_local_task_creates_then_reviews_applies_and_exports_annotation(tmp_path, defer_export):
    source = tmp_path / "UVvis.csv"
    # This acceptance covers the still-supported prepared native editor.
    # A two-sample UV-vis input is outside the single-curve Managed cutover.
    source.write_text("Wavelength,Absorbance,Wavelength,Absorbance\nnm,a.u.,nm,a.u.\nA,A,B,B\n"
                      "400,1,400,4\n450,3,450,5\n500,2,500,4\n", encoding="utf-8")
    raw = source.read_bytes()

    async def scenario():
        async with Client(_parameters(cli=True, profile="expert"), read_timeout_seconds=180) as client:
            created = await _call(client, "sciplot_task_start", {
                "request": {"version": 1, "action": "create", "source": str(source), "rule_id": "uvvis_spectrum"},
                "task_dir": str(tmp_path / "create_task"),
            })
            assert created["status"] == "complete"
            assert created["model_calls_by_sciplot"] == 0
            assert created["external_model_tokens"] is None
            assert created["result"]["studio_run"]["ready_to_use"] is True
            project = created["project"]
            found = await _call(client, "sciplot_task_find", {"source": str(source), "tasks_root": str(tmp_path)})
            assert found["match_count"] == 1 and found["scan_complete"]
            assert found["matches"][0]["project"] == project and found["matches"][0]["source_current"] is True
            failure_query = await _call(client, "sciplot_task_inspect", {"task": created["task_dir"]})
            failure_figure = failure_query["current_project"]["figures"][0]
            invalid_task = tmp_path / "invalid_width"
            invalid_width = await client.call_tool("sciplot_task_start", {"request": {
                "version": 1, "action": "edit", "project": project, "export": False,
                "expected_document_sha256": failure_figure["document_sha256"],
                "operations": [{"op": "set_sample_style", "samples": ["A"], "style": {"width": "2"}}]},
                "task_dir": str(invalid_task)})
            assert invalid_width.is_error and not invalid_task.exists()
            assert invalid_width.structured_content["error"]["code"] == "invalid_sample_style"
            assert invalid_width.structured_content["repair"]["issues"][0]["constraint"] == "positive_physical_size"
            assert file_sha256(Path(failure_figure["document"])) == failure_figure["document_sha256"]
            failed_call = await client.call_tool("sciplot_task_start", {"request": {
                "version": 1, "action": "edit", "project": project, "export": False,
                "expected_document_sha256": failure_figure["document_sha256"],
                "operations": [{"op": "set_sample_style", "samples": ["Missing A"], "style": {"width": "2pt"}}]},
                "task_dir": str(tmp_path / "failed_preview")})
            assert failed_call.is_error
            failed_preview = failed_call.structured_content
            assert failed_preview["status"] == "blocked" and failed_preview["phase"] == "previewing"
            assert failed_preview["blocker"]["reason_code"] == "unknown_sample_style_target"
            corrected = await _call(client, "sciplot_task_resume", {"task": failed_preview["task_dir"], "response": {
                "expected_preview_revision": failed_preview["preview_revision"],
                "revise_operations": [{"op": "set_sample_style", "samples": ["A"], "style": {"width": "2.5pt"}}]}})
            assert corrected["status"] == "needs_review" and corrected["preview_revision"] == 2
            assert "preview_resource" in corrected
            cancelled = await _call(client, "sciplot_task_resume", {"task": failed_preview["task_dir"], "response": {
                "expected_operation_id": corrected["operation_id"], "accept_preview": False}})
            assert cancelled["status"] == "cancelled"
            assert file_sha256(Path(failure_figure["document"])) == failure_figure["document_sha256"]
            task_state = await _call(client, "sciplot_task_inspect", {"task": found["matches"][0]["task_dir"]})
            inspected = task_state["current_project"]
            figure = inspected["figures"][0]
            edited = await _call(client, "sciplot_task_start", {
                "request": {"version": 1, "action": "edit", "project": project,
                    "figure_id": figure["figure_id"], "expected_document_sha256": figure["document_sha256"],
                    "export": not defer_export,
                    "operations": [{"op": "add_reference_line", "id": "reference425", "parent_path": "/page1/graph1", "axis": "x", "value": 425, "unit": "nm"},
                                   {"op": "set_sample_style", "samples": ["A"], "style": {"color": "#3568C0"}}]},
                "task_dir": str(tmp_path / "edit_task"),
            })
            assert edited["status"] == "needs_review"
            png = await client.call_tool("sciplot_read_result", {"uri": edited["preview_resource"]})
            assert not png.is_error and png.content[1].type == "image"
            original_record = Path(edited["task_dir"]) / "task.json"
            original_task_bytes = original_record.read_bytes()
            malformed = await client.call_tool("sciplot_task_resume", {"task": edited["task_dir"], "response": {
                "expected_operation_id": edited["operation_id"],
                "revise_operations": [{"op": "set_sample_style", "samples": ["A"], "style": {"width": 2}}],
            }})
            assert malformed.is_error and original_record.read_bytes() == original_task_bytes
            replacement = {"expected_operation_id": edited["operation_id"], "revise_operations": [
                {"op": "add_reference_line", "id": "reference450", "parent_path": "/page1/graph1", "axis": "x", "value": 450, "unit": "nm"},
                {"op": "set_sample_style", "samples": ["A"], "style": {"color": "#2A9D8F"}},
            ]}
            revised = await _call(client, "sciplot_task_resume", {"task": edited["task_dir"], "response": replacement})
            assert revised["status"] == "needs_review" and revised["preview_revision"] == 2
            assert file_sha256(Path(figure["document"])) == figure["document_sha256"]
            assert revised["preview_resource"] != edited["preview_resource"]
            second_png = await client.call_tool("sciplot_read_result", {"uri": revised["preview_resource"]})
            assert second_png.content[1].type == "image"
            task_record = Path(edited["task_dir"]) / "task.json"
            task_bytes = task_record.read_bytes()
            stale = await client.call_tool("sciplot_task_resume", {"task": edited["task_dir"], "response": {
                "accept_preview": True, "expected_operation_id": edited["operation_id"],
            }})
            assert stale.is_error and task_record.read_bytes() == task_bytes
            repeated = await _call(client, "sciplot_task_resume", {"task": edited["task_dir"], "response": replacement})
            assert repeated["operation_id"] == revised["operation_id"] and task_record.read_bytes() == task_bytes
            completed = await _call(client, "sciplot_task_resume", {"task": edited["task_dir"], "response": {
                "accept_preview": True, "expected_operation_id": revised["operation_id"],
            }})
            assert completed["status"] == "complete"
            if defer_export:
                assert completed["result"]["status"] == "saved"
                assert completed["result"]["export_performed"] is False
                pending = await _call(client, "sciplot_project_inspect", {"project": project})
                assert pending["delivery"]["current"] is False
                exported = await _call(client, "sciplot_export", {"project": project})
                assert exported["studio_run"]["ready_to_use"] is True
            else:
                assert completed["result"]["studio_run"]["ready_to_use"] is True
            current = await _call(client, "sciplot_task_inspect", {"task": edited["task_dir"]})
            assert current["current_project"]["delivery"]["current"] is True
            annotation = await _call(client, "sciplot_annotation_inspect", {"project": project, "figure_id": figure["figure_id"]})
            assert [item["id"] for item in annotation["annotations"]] == ["reference450"]
            stable = Path(figure["document"]).read_bytes()
            unchanged = await _call(client, "sciplot_task_start", {
                "request": {"version": 1, "action": "edit", "project": project, "figure_id": figure["figure_id"],
                    "expected_document_sha256": file_sha256(Path(figure["document"])), "export": False,
                    "operations": [{"op": "set_sample_style", "samples": ["A"], "style": {"color": "#2A9D8F"}}]},
                "task_dir": str(tmp_path / "unchanged_task"),
            })
            assert unchanged["status"] == "complete" and unchanged["result"]["status"] == "unchanged"
            assert "preview_resource" not in unchanged
            assert Path(figure["document"]).read_bytes() == stable
        async with Client(_parameters(), read_timeout_seconds=180) as client:
            found = await _call(client, "sciplot_task_find", {"source": str(source), "tasks_root": str(tmp_path)})
            task_state = await _call(client, "sciplot_task_inspect", {"task": found["matches"][0]["task_dir"]})
            recovered = task_state["current_project"]
            assert recovered["delivery"]["current"] is True
            assert recovered["figures"][0]["document_sha256"] == file_sha256(Path(figure["document"]))

    anyio.run(scenario)
    assert source.read_bytes() == raw


@pytest.mark.comprehensive
def test_daily_stdio_can_redraw_and_convert_archived_xy_without_changing_it(tmp_path):
    from managed_plot_helpers import patch
    from test_legacy_conversion import _original
    from test_legacy_saved_plot import _tree

    archive, original = _original(tmp_path)
    before = _tree(archive)

    async def scenario():
        async with Client(_parameters(cli=True, profile="daily"), read_timeout_seconds=90) as client:
            opened = await _call(client, "sciplot_project_open", {"target": str(archive)})
            assert opened["read_only"]
            redraw, conversion = opened["next_step"], opened["conversion"]
            assert redraw["target"] == conversion["target"] == str(original)
            drawing = await _call(client, redraw["mcp_tool"], {
                "target": redraw["target"], "output_dir": str(tmp_path / "redrawn")})
            assert drawing["status"] == "redrawn"
            assert drawing["document_sha256"] == file_sha256(original)
            assert {item["format"] for item in drawing["exports"]} == {"pdf"}
            assert Path(drawing["exports"][0]["path"]).is_file()
            copy = await _call(client, conversion["mcp_tool"], {
                "target": conversion["target"], "output_dir": str(tmp_path / "copy")})
            assert copy["status"] == "converted" and Path(copy["plot"]).is_relative_to(tmp_path / "copy")
            edited_plot = await _call(client, "sciplot_project_open", {"target": copy["plot"]})
            edited = await _call(client, "sciplot_plot_patch", {"plot": copy["plot"],
                "request": patch(edited_plot, "edit-converted-copy", "axis.label", "Elapsed time (s)", "axis:x")})
            assert edited["revision"] == 1 and edited["scientific_hash"] == copy["scientific_hash"]
        assert _tree(archive) == before

    anyio.run(scenario)
