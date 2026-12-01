"""Check the packaged stdio process with the official MCP client, without a model."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
import json
import tomllib
from pathlib import Path
from time import monotonic

from distribution.macos.welcome import DAILY_MCP_ARGS, FIRST_FIGURE_CSV, FIRST_FIGURE_NAME


ToolCall = Callable[[str, dict], Awaitable[dict]]


def read_connection(directory: Path, command: Path) -> tuple[str, list[str]]:
    """Use the welcome page's actual snippets, bound to the relocated bundle."""
    wire = json.loads((directory / "mcp-server.json").read_text(encoding="utf-8"))["mcpServers"]["sciplot"]
    codex = tomllib.loads((directory / "codex-mcp.toml").read_text(encoding="utf-8"))["mcp_servers"]["sciplot"]
    expected = {"command": str(command.resolve()), "args": list(DAILY_MCP_ARGS)}
    if wire != expected or {key: codex.get(key) for key in expected} != expected:
        raise ValueError("Welcome connection snippets must agree and use the relocated bundle's daily entrypoint")
    return wire["command"], wire["args"]


async def verify_first_figure(
    call: ToolCall, directory: Path, *, claim: str,
    reconnect: Callable[[], AbstractAsyncContextManager[ToolCall]],
) -> dict:
    directory = directory.resolve()
    directory.mkdir()
    source = directory / FIRST_FIGURE_NAME
    source.write_text(FIRST_FIGURE_CSV, encoding="utf-8")
    user_output = directory / "first-figure"
    user_output.mkdir()
    project = user_output / "SciPlot-first-figure.sciplot"

    started = monotonic()
    pending = await call("sciplot_task_start", {
        "request": {"version": 1, "action": "create", "sources": [str(source)],
                    "intent": {"x": {"quantity": "time"}, "y": {"quantity": "mass"}},
                    "project_file": str(project)},
        "task_dir": str(directory / "task"),
    })
    choices = pending.get("question", {}).get("plan", {}).get("decisions", [])
    if (pending["status"] != "needs_input" or any(user_output.iterdir())
            or [(item["field"], item["options"]) for item in choices] != [("y_header", ["Mass", "Weight"])]):
        raise RuntimeError("The training CSV must ask for one original response column before saving")
    question_at = monotonic()
    answer = {**pending["next_step"]["response_template"], "choices": {"y_header": "Mass"}}
    completed = await call("sciplot_task_resume", {"task": pending["task_dir"], "response": answer})
    saved = completed.get("result", {})
    if (completed["status"] != "complete" or saved.get("status") != "saved"
            or saved.get("project_file") != str(project) or not project.is_file()
            or set(user_output.iterdir()) != {project}):
        raise RuntimeError(f"The training task did not save exactly one editable project: {completed.get('blocker')}")
    saved_at = monotonic()
    archive = project.read_bytes()

    opened = await call("sciplot_project_open", saved["next_step"]["arguments"])
    identity = ("project_file", "project_id", "generation", "plot_id", "revision",
                "scientific_hash", "presentation_hash")
    if (opened["kind"] != "sciplot_project_file_summary"
            or any(opened[key] != saved[key] for key in identity)
            or source.read_text(encoding="utf-8") != FIRST_FIGURE_CSV):
        raise RuntimeError("The training result did not reopen the same project and figure with the original source intact")
    targets = opened["edit_targets"]
    axes = [targets[axis]["label"] for axis in ("axis:x", "axis:y")]
    layers = {target["label"]: identifier for identifier, target in targets.items() if target["kind"] == "layer"}
    if axes != ["Time (s)", "Mass (%)"] or set(layers) != {"Sample A", "Sample B"}:
        raise RuntimeError("The reopened training figure did not preserve its samples and axis units")

    edited_label = "Elapsed time (s)"
    edit = {"plot_id": opened["plot_id"], "base_revision": opened["revision"],
            "idempotency_key": "first-figure-axis-edit", "property": "axis.label",
            "target_id": "axis:x", "value": edited_label}
    plan = await call("sciplot_plot_intent", {"plot": str(project), "request": {**edit, "mode": "plan"}})
    if ((plan.get("status"), plan.get("before"), plan.get("after"), plan.get("saved"))
            != ("ready", axes[0], edited_label, False) or project.read_bytes() != archive):
        raise RuntimeError("Planning the training axis edit must leave the project untouched")

    applied = await call("sciplot_plot_intent", {"plot": str(project), "request": plan["apply_request"]})
    edited_archive = project.read_bytes()
    if (applied.get("status") != "saved" or applied.get("saved") is not True
            or applied.get("revision") != opened["revision"] + 1 or edited_archive == archive
            or applied.get("scientific_hash") != opened["scientific_hash"]
            or applied.get("presentation_hash") == opened["presentation_hash"]):
        raise RuntimeError("The training axis edit was not saved as a presentation-only revision")

    export_dir = directory / "explicit-export"
    async with reconnect() as cold_call:
        current = await cold_call("sciplot_project_open", saved["next_step"]["arguments"])
        if (current["kind"] != "sciplot_project_file_summary"
                or any(current[key] != opened[key] for key in ("project_file", "project_id", "plot_id", "scientific_hash"))
                or any(current[key] != applied[key] for key in ("revision", "presentation_hash"))
                or current["edit_targets"]["axis:x"]["label"] != edited_label):
            raise RuntimeError("The second client did not reopen the saved axis edit from the same project")
        exported = await cold_call("sciplot_plot_export", {"plot": str(project), "handoff": {
            "plot_id": current["plot_id"], "revision": current["revision"],
            "expected_revision": current["revision_token"], "output_dir": str(export_dir), "formats": ["pdf"],
        }})
    exports = exported.get("exports", [])
    if (exported.get("ready_to_use") is not True or len(exports) != 1 or exports[0]["format"] != "pdf"
            or any(exported[key] != current[key] for key in ("project_id", "plot_id", "revision", "scientific_hash"))):
        raise RuntimeError("The separate training export did not deliver the requested current PDF")
    pdf = Path(exports[0]["path"])
    if (set(export_dir.iterdir()) != {pdf} or not pdf.read_bytes().startswith(b"%PDF-")
            or project.read_bytes() != edited_archive or set(user_output.iterdir()) != {project}
            or source.read_text(encoding="utf-8") != FIRST_FIGURE_CSV):
        raise RuntimeError("The export must deliver one PDF without changing the saved project or source")
    import pymupdf

    with pymupdf.open(pdf) as rendered:
        labels = rendered[0].get_text().splitlines() if len(rendered) == 1 else []
    if edited_label not in labels or axes[0] in labels:
        raise RuntimeError("The exported PDF did not show the newly saved axis label")
    axes[0] = edited_label
    return {
        "status": "passed", "claim": claim, "project": str(project),
        "figure": {key: current[key] for key in identity}, "files": {"pdf": str(pdf)},
        "summary_labels": {"axes": axes, "series": list(layers)},
        "tool_calls": 7, "scripted_user_choices": 1, "model_calls": completed["model_calls_by_sciplot"],
        "seconds_to_question": question_at - started, "seconds_to_save": saved_at - started,
        "seconds_to_delivery": monotonic() - started,
    }


def verify_mcp(command: Path, environment: dict[str, str], connection_directory: Path, *,
               first_figure_directory: Path | None = None) -> dict:
    import anyio
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    executable, arguments = read_connection(connection_directory, command)

    async def scenario() -> dict:
        parameters = StdioServerParameters(command=executable, args=arguments, env=environment)
        async with Client(parameters, read_timeout_seconds=180 if first_figure_directory is not None else 60) as client:
            tools = await client.list_tools()
            names = {tool.name for tool in tools.tools}
            daily = {"sciplot_capabilities", "sciplot_task_capabilities", "sciplot_task_start",
                     "sciplot_task_continue", "sciplot_project_open", "sciplot_task_edit",
                     "sciplot_task_resume", "sciplot_plot_intent", "sciplot_plot_export", "sciplot_project_legacy_redraw", "sciplot_project_legacy_convert"}
            if not daily <= names or "sciplot_plot_create" in names:
                raise RuntimeError("The bundled MCP server did not advertise its daily creation, continuation and edit catalog")
            result = await client.call_tool("sciplot_capabilities", {})
            payload = result.structured_content
            if result.is_error or not isinstance(payload, dict) or payload.get("transport") != "mcp_stdio":
                raise RuntimeError("The bundled MCP capabilities call failed")
            if payload.get("model_configuration_required") is not False:
                raise RuntimeError("The bundled MCP server unexpectedly requires a model")
            task_result = await client.call_tool("sciplot_task_capabilities", {})
            task = task_result.structured_content
            if (task_result.is_error or not isinstance(task, dict)
                    or task.get("kind") != "sciplot_task_capabilities" or not task.get("contract_sha256")):
                raise RuntimeError("The bundled task capabilities call failed")
            report = {
                "status": "passed", "tool_count": len(names), "transport": "mcp_stdio", "model_calls": 0,
                "task_contract_sha256": task["contract_sha256"], "profile": arguments[-1],
                "claim": "bundled_connection_and_tool_catalog_not_client_or_figure_acceptance",
            }
            if first_figure_directory is not None:
                def tool_call(connection: Client) -> ToolCall:
                    async def call(tool: str, arguments: dict) -> dict:
                        response = await connection.call_tool(tool, arguments)
                        payload = response.structured_content
                        if response.is_error or not isinstance(payload, dict):
                            raise RuntimeError(f"{tool} failed the synthetic first-figure test: {response.content}")
                        return payload

                    return call

                @asynccontextmanager
                async def reconnect():
                    async with Client(parameters, read_timeout_seconds=180) as independent:
                        yield tool_call(independent)

                report["first_figure"] = await verify_first_figure(
                    tool_call(client), first_figure_directory, reconnect=reconnect,
                    claim="synthetic_first_figure_over_stdio_not_real_ai_client_acceptance",
                )
            return report

    return anyio.run(scenario)
