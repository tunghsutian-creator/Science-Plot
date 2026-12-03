"""Check the packaged stdio process with the official MCP client, without a model."""

from __future__ import annotations

from base64 import b64decode
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
import csv
from dataclasses import dataclass
from hashlib import sha256
from typing import Any
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from distribution.macos.first_figure_publication import publish_first_figure
from distribution.macos.identity import content_digest, file_hash
from distribution.macos.first_figure_recovery import (
    ProbeToolError, ToolCall as ToolCall, open_observed_stdio, recover_first_figure, stop_probe_engine,
)
from distribution.macos.welcome import FIRST_FIGURE_CSV, FIRST_FIGURE_NAME, read_connection


def tool_contract_digest(tools: list[dict]) -> str:
    """Compare the same advertised tool contracts across SDK and Codex transport."""
    fields = ("name", "description", "inputSchema", "outputSchema")
    records = [{key: entry.get(key) for key in fields} for entry in tools]
    return content_digest(sorted(records, key=lambda record: record["name"]))


def training_preview_payload(payload: dict[str, Any], encoded: str) -> dict[str, Any]:
    """Verify the image content actually returned by the scripted MCP transport."""
    data = b64decode(encoded, validate=True)
    uri = "sciplot://result/" + sha256(b"image/png\0" + data).hexdigest()
    if (not data.startswith(b"\x89PNG\r\n\x1a\n") or payload.get("size") != len(data)
            or payload.get("uri") != uri):
        raise RuntimeError("The returned training preview does not match its immutable resource")
    return {**payload, "sha256": sha256(data).hexdigest()}


@dataclass(frozen=True)
class FirstFigure:
    directory: Path
    source: Path
    project: Path
    opened: dict[str, Any]
    approval: dict[str, Any]
    axes_before: tuple[str, str]
    axes_after: tuple[str, str]
    series_before: tuple[str, str]
    series_after: tuple[str, str]
    source_sha256: str
    started: float
    question_at: float
    saved_at: float
    archive_before: bytes


async def _verify_selected_originals(call: ToolCall, project: Path, opened: dict[str, Any],
                                     layers: dict[str, str], source_sha256: str) -> None:
    headers, units, samples, *values = csv.reader(FIRST_FIGURE_CSV.splitlines())
    for sample, layer_id in layers.items():
        selected = {role: next(index for index, name in enumerate(headers)
                              if name == column and samples[index] == sample)
                    for role, column in (("x", "Time"), ("y", "Mass"))}
        result = await call("sciplot_project_open", {
            "target": str(project), "figure_id": opened["plot_id"], "description": {
                "scope": "curve_trace", "target": layer_id, "point_start": 0, "point_end": len(values),
                "expected_project_id": opened["project_id"], "expected_revision": opened["revision_token"],
            },
        })
        expected_coordinates = {role: (index, headers[index], units[index]) for role, index in selected.items()}
        if (result.get("sample") != sample or result.get("revision") != opened["revision"]
                or result.get("point_count") != len(values)):
            raise RuntimeError("The training curve must retain its original sample and all physical rows")
        for role, (index, header, unit) in expected_coordinates.items():
            source = result["coordinates"][role]["original"]
            if ((source["column_index"], source["column_label"], source["unit"], source["sha256"])
                    != (index, header, unit, source_sha256)):
                raise RuntimeError("The training curve did not select the confirmed original Mass column")
        for index, (point, row) in enumerate(zip(result["points"], values, strict=True)):
            mapped = {role: float(row[column]) for role, column in selected.items()}
            original = {role: {"row_index": index + 3, "value": value} for role, value in mapped.items()}
            if point["original"] != original or point["mapped"] != mapped:
                raise RuntimeError("The training curve must preserve unnormalized original measurements")


async def prepare_first_figure(call: ToolCall, directory: Path) -> FirstFigure:
    """Use the Welcome input and the real typed user review without publishing the edit."""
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
    if (completed["status"] != "complete" or completed.get("model_calls_by_sciplot") != 0
            or saved.get("status") != "saved"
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
    axes = (targets["axis:x"]["label"], targets["axis:y"]["label"])
    layers = {target["label"]: identifier for identifier, target in targets.items() if target["kind"] == "layer"}
    if axes != ("Time (s)", "Mass (%)") or set(layers) != {"Sample A", "Sample B"}:
        raise RuntimeError("The reopened training figure did not preserve its samples and axis units")

    raw_sha = sha256(source.read_bytes()).hexdigest()
    await _verify_selected_originals(call, project, opened, layers, raw_sha)
    guides = [identifier for identifier, target in targets.items()
              if "legend.columns" in target["properties"] and target["legend"]["columns"] == 1]
    if len(guides) != 1:
        raise RuntimeError("Choose the one represented training legend")
    axes_after = ("Elapsed time (s)", axes[1])
    edit = {"mode": "plan", "plot_id": opened["plot_id"], "base_revision": opened["revision"],
            "expected_project_id": opened["project_id"], "expected_revision": opened["revision_token"],
            "idempotency_key": "first-figure-reviewed-appearance", "edits": [
                {"property": "axis.label", "target_id": "axis:x", "value": axes_after[0]},
                {"property": "series.display_label", "target_id": layers["Sample A"], "value": "Practice A"},
                {"property": "legend.columns", "target_id": guides[0], "value": 2},
            ]}
    plan = await call("sciplot_plot_intent", {"plot": str(project), "request": edit})
    effects = [(change["property"], change["before"], change["after"]) for change in plan.get("changes", [])]
    pictures = plan.get("preview_resources", {})
    if (plan.get("status") != "needs_review" or plan.get("saved") is not False
            or effects != [("axis.label", axes[0], axes_after[0]), ("series.display_label", "Sample A", "Practice A"),
                           ("legend.columns", 1, 2)]
            or set(pictures) != {"before", "after"} or pictures["before"] == pictures["after"]
            or project.read_bytes() != archive):
        raise RuntimeError("The exact training comparison must be reviewed without changing the archive")
    for role, key in (("before", "before_preview"), ("after", "preview")):
        snapshot = await call("sciplot_read_result", {"uri": pictures[role]})
        if (snapshot.get("mimeType") != "image/png" or snapshot.get("sha256") != plan[key]["sha256"]
                or snapshot.get("uri") != pictures[role]):
            raise RuntimeError("The training comparison must provide exact readable native preview evidence")
    approval = plan["apply_request"]
    if (approval.get("mode") != "apply" or approval.get("edits") != edit["edits"]
            or approval.get("expected_project_id") != opened["project_id"]
            or approval.get("expected_revision") != opened["revision_token"]
            or approval.get("expected_generation") != opened["generation"]
            or approval.get("review") != plan.get("review")):
        raise RuntimeError("The training approval no longer identifies the exact compared edition")
    return FirstFigure(directory, source, project, opened, approval, axes, axes_after,
                       ("Sample A", "Sample B"), ("Practice A", "Sample B"), raw_sha,
                       started, question_at, saved_at, archive)


async def approve_first_figure(call: ToolCall, figure: FirstFigure) -> dict[str, Any]:
    """Send only the exact reviewed request once; the recovered archive remains the witness."""
    applied = await call("sciplot_plot_intent", {"plot": str(figure.project), "request": figure.approval})
    opened = figure.opened
    if (applied.get("status") != "saved" or applied.get("saved") is not True
            or any(applied.get(key) != opened[key] for key in ("project_id", "plot_id", "scientific_hash"))
            or applied.get("revision") != opened["revision"] + 1 or figure.project.read_bytes() == figure.archive_before
            or applied.get("presentation_hash") == opened["presentation_hash"]
            or sha256(figure.source.read_bytes()).hexdigest() != figure.source_sha256):
        raise RuntimeError("The reviewed training change was not saved as one presentation-only revision")
    return applied


async def verify_first_figure(
    call: ToolCall, directory: Path, *, claim: str,
    reconnect: Callable[[], AbstractAsyncContextManager[ToolCall]],
) -> dict[str, Any]:
    calls = 0

    def counted(endpoint: ToolCall) -> ToolCall:
        async def issue(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
            nonlocal calls
            calls += 1
            return await endpoint(tool, arguments)
        return issue

    @asynccontextmanager
    async def reconnect_counted():
        async with reconnect() as independent:
            yield counted(independent)

    tracked = counted(call)
    figure = await prepare_first_figure(tracked, directory)
    async with recover_first_figure(tracked, figure, reconnect=reconnect_counted, approve=approve_first_figure) as reopened:
        independent, project, current, historical, recovery = reopened
        publication = await publish_first_figure(independent, figure, project=project, current=current, historical=historical)

    identity = ("project_file", "project_id", "generation", "plot_id", "revision", "scientific_hash", "presentation_hash")
    return {"status": "passed", "claim": claim, "project": str(project),
            "figure": {key: current[key] for key in identity}, "files": publication["current"]["files"],
            "publication": publication, "recovery": recovery,
            "read_only_transport_receipt": {
                "request": {key: figure.approval[key] for key in (
                    "plot_id", "base_revision", "idempotency_key", "expected_project_id", "expected_revision")},
                "project_sha256": file_hash(project),
            },
            "summary_labels": {"axes": list(figure.axes_after), "series": list(figure.series_after)},
            "tool_calls": calls, "scripted_user_choices": 1, "model_calls": 0,
            "seconds_to_question": figure.question_at - figure.started, "seconds_to_save": figure.saved_at - figure.started,
            "seconds_to_delivery": monotonic() - figure.started}


def verify_mcp(command: Path, environment: dict[str, str], connection_directory: Path, *,
               first_figure_directory: Path | None = None) -> dict:
    import anyio
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    executable, arguments = read_connection(connection_directory, command)

    async def scenario(socket: Path | None) -> dict:
        env = environment if socket is None else {**environment, "SCIPLOT_ENGINE_SOCKET": str(socket)}
        parameters = StdioServerParameters(command=executable, args=arguments, env=env)
        async with AsyncExitStack() as first:
            client = Client(parameters, read_timeout_seconds=180 if socket is not None else 60)
            if socket is None:
                client = await first.enter_async_context(client)
                old_stdio = None
            else:
                client, old_stdio = await open_observed_stdio(first, client)
            tools = await client.list_tools()
            names = {tool.name for tool in tools.tools}
            daily = {"sciplot_capabilities", "sciplot_task_capabilities", "sciplot_task_start",
                     "sciplot_task_continue", "sciplot_project_open", "sciplot_task_edit",
                     "sciplot_task_resume", "sciplot_plot_intent", "sciplot_plot_export", "sciplot_project_legacy_redraw", "sciplot_project_legacy_convert"}
            if socket is not None:
                daily.add("sciplot_plot_resume")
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
                "tool_contract_sha256": tool_contract_digest([tool.model_dump(by_alias=True) for tool in tools.tools]),
                "command_sha256": file_hash(Path(executable)),
                "claim": "bundled_connection_and_tool_catalog_not_client_or_figure_acceptance",
            }
            if first_figure_directory is not None:
                def tool_call(connection: Client) -> ToolCall:
                    async def call(tool: str, arguments: dict) -> dict:
                        response = await connection.call_tool(tool, arguments)
                        payload = response.structured_content
                        if not isinstance(payload, dict):
                            raise RuntimeError(f"{tool} did not return an exact synthetic first-figure result")
                        if response.is_error:
                            raise ProbeToolError(tool, payload)
                        if tool == "sciplot_read_result" and payload.get("mimeType") == "image/png":
                            images = [part.data for part in response.content if part.type == "image" and part.mime_type == "image/png"]
                            if len(images) != 1:
                                raise RuntimeError("The training preview did not return the actual PNG resource")
                            return training_preview_payload(payload, images[0])
                        return payload

                    return call

                assert socket is not None and old_stdio is not None
                restart: dict[str, Any] = {}

                @asynccontextmanager
                async def reconnect():
                    await first.aclose()
                    if old_stdio.returncode is None:
                        raise RuntimeError("The first official stdio process was not closed before reconnecting")
                    old_engine = await stop_probe_engine(socket)
                    async with AsyncExitStack() as second:
                        independent, new_stdio = await open_observed_stdio(second, Client(parameters, read_timeout_seconds=180))
                        if new_stdio.pid == old_stdio.pid:
                            raise RuntimeError("The official connection did not start a fresh stdio process")
                        yield tool_call(independent)
                    new_engine = await stop_probe_engine(socket)
                    if (old_engine is None or new_engine is None or new_engine["pid"] == old_engine["pid"]
                            or new_engine["instance_id"] == old_engine["instance_id"]):
                        raise RuntimeError("Receipt lookup did not exercise an independent fresh plot engine")
                    restart.update(claim="closed_and_restarted_official_stdio_and_plot_engine",
                                  stdio_pids=[old_stdio.pid, new_stdio.pid],
                                  engine_pids=[old_engine["pid"], new_engine["pid"]],
                                  engine_instances=[old_engine["instance_id"], new_engine["instance_id"]])

                try:
                    report["first_figure"] = await verify_first_figure(
                        tool_call(client), first_figure_directory, reconnect=reconnect,
                        claim="synthetic_first_figure_over_stdio_not_real_ai_client_acceptance",
                    )
                finally:
                    await stop_probe_engine(socket)
                report["first_figure"]["recovery"]["transport_restart"] = restart
            return report

    if first_figure_directory is None:
        return anyio.run(scenario, None)
    with TemporaryDirectory(prefix="sp-mcp-gate-", dir="/tmp") as scope:
        socket = Path(scope) / "engine.sock"
        try:
            return anyio.run(scenario, socket)
        except Exception:
            log = socket.with_name(socket.name + ".log")
            if log.is_file() and first_figure_directory.is_dir():
                with log.open("rb") as stream:
                    (first_figure_directory / "engine-diagnostics.log").write_bytes(stream.read(64 * 1024))
            raise
