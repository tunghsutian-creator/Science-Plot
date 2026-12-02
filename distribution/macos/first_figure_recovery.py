"""Exercise the existing archive-only recovery from the shipped first figure."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from hashlib import sha256
import os
from pathlib import Path
import signal
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from distribution.macos.mcp_probe import FirstFigure

ToolCall = Callable[[str, dict], Awaitable[dict]]


class ProbeToolError(RuntimeError):
    """An actual structured error from the same official process/tool route."""

    def __init__(self, tool: str, payload: dict) -> None:
        self.payload = payload
        issue = payload.get("error", {})
        self.reason_code = issue.get("code", payload.get("reason_code"))
        super().__init__(f"{tool} failed: {self.reason_code}: {issue.get('message', '')}")


async def _expect_refusal(call: ToolCall, project: Path, request: dict, reason: str) -> None:
    try:
        await call("sciplot_plot_resume", {"plot": str(project), "request": request})
    except ProbeToolError as exc:
        if exc.reason_code == reason:
            return
        raise
    raise RuntimeError(f"The receipt-only training probe did not refuse {reason}")


def _file_receipt(path: Path) -> tuple[str, int]:
    return sha256(path.read_bytes()).hexdigest(), path.stat().st_ino


@asynccontextmanager
async def recover_first_figure(call: ToolCall, figure: FirstFigure, *,
                               reconnect: Callable[[], AbstractAsyncContextManager[ToolCall]],
                               approve: Callable[[ToolCall, FirstFigure], Awaitable[dict]]):
    """Discard the initial received result; resolve exact saved history from disk."""
    initial = _file_receipt(figure.project)
    request = {key: figure.approval[key] for key in (
        "plot_id", "base_revision", "idempotency_key", "expected_project_id", "expected_revision")}
    await _expect_refusal(call, figure.project, request, "project_file_intent_unconfirmed")
    if _file_receipt(figure.project) != initial:
        raise RuntimeError("A receipt-only lookup changed the unapproved first figure")

    await approve(call, figure)  # The successfully observed response is deliberately not retained.
    committed = _file_receipt(figure.project)
    if committed[0] == initial[0]:
        raise RuntimeError("The genuinely approved first figure was not saved")

    detached = figure.directory / "detached original"
    detached.mkdir()
    original = figure.source.rename(detached / figure.source.name)
    relocated = figure.directory / "reopened project"
    relocated.mkdir()
    project = figure.project.rename(relocated / figure.project.name)
    if figure.project.exists() or figure.source.exists() or _file_receipt(project) != committed:
        raise RuntimeError("The test did not separately relocate the saved figure and its original table")

    async with reconnect() as independent:
        wrong_revision = dict(request["expected_revision"])
        original_presentation = wrong_revision["presentation_hash"]
        wrong_revision["presentation_hash"] = ("0" if original_presentation[0] != "0" else "1") + original_presentation[1:]
        await _expect_refusal(independent, project, {**request, "expected_revision": wrong_revision},
                              "document_revision_conflict")
        saved = await independent("sciplot_plot_resume", {"plot": str(project), "request": request})
        opened = figure.opened
        if (saved.get("status") != "already_saved" or saved.get("saved") is not True
                or saved.get("project_file") != str(project) or saved.get("project_id") != opened["project_id"]
                or saved.get("plot_id") != opened["plot_id"] or saved.get("revision") != opened["revision"] + 1
                or saved.get("scientific_hash") != opened["scientific_hash"]
                or saved.get("presentation_hash") == opened["presentation_hash"]):
            raise RuntimeError("The independent client did not recover the genuine saved edit by its original receipt")
        common = {"target": str(project), "figure_id": request["plot_id"]}
        current = await independent("sciplot_project_open", {**common, "description": {"scope": "summary"}})
        historical = await independent("sciplot_project_open", {**common, "description": {
            "scope": "summary", "expected_project_id": opened["project_id"], "expected_revision": opened["revision_token"]}})
        targets = current["edit_targets"]
        axes = tuple(targets[axis]["label"] for axis in ("axis:x", "axis:y"))
        series = tuple(target["label"] for target in targets.values() if target["kind"] == "layer")
        if (current.get("kind") != "sciplot_project_file_summary"
                or current.get("revision_token") != saved["revision_token"]
                or current.get("project_id") != opened["project_id"]
                or axes != tuple(figure.axes_after) or set(series) != set(figure.series_after)
                or historical.get("observation_revision") != opened["revision_token"]
                or historical.get("current_revision") != saved["revision_token"]
                or historical.get("scientific_hash") != opened["scientific_hash"]
                or _file_receipt(project) != committed):
            raise RuntimeError("Offline reopening must preserve both exact revisions without replay or archive writes")
        recovery = {"status": "already_saved", "initial_lookup": "project_file_intent_unconfirmed",
                    "forged_lookup": "document_revision_conflict", "discarded_apply_response": True,
                    "apply_calls": 1, "project_relocated": True, "original_offline": True,
                    "revision_token": saved["revision_token"], "previous_revision_token": opened["revision_token"]}
        yield independent, project, current, historical, recovery
    if (_file_receipt(project) != committed or figure.project.exists() or figure.source.exists()
            or sha256(original.read_bytes()).hexdigest() != figure.source_sha256
            or set(relocated.iterdir()) != {project}):
        raise RuntimeError("Recovery or selected delivery touched the archive or its relocated original")


async def open_observed_stdio(stack: AsyncExitStack, client: Any) -> tuple[Any, Any]:
    """Observe the actual process spawned by the pinned official SDK."""
    from unittest.mock import patch
    from mcp.client import stdio

    children = []
    spawn = stdio._create_platform_compatible_process

    async def observe(*args, **kwargs):
        child = await spawn(*args, **kwargs)
        children.append(child)
        return child

    # The SDK remains responsible for startup, I/O, close and reap. Observe
    # its existing process handle only while this one client connects.
    with patch.object(stdio, "_create_platform_compatible_process", observe):
        connected = await stack.enter_async_context(client)
    if len(children) != 1 or children[0].returncode is not None:
        raise RuntimeError("Expected exactly one live official stdio subprocess")
    return connected, children[0]


async def stop_probe_engine(socket: Path) -> dict | None:
    """Retire only the newly allocated probe's exact private AF_UNIX owner."""
    if not socket.exists():
        return None
    import anyio
    from sciplot_core.plot_protocol.socket_client import _ping

    owner = await anyio.to_thread.run_sync(_ping, socket, 2.0)
    os.kill(owner["pid"], signal.SIGTERM)
    with anyio.fail_after(8):
        while socket.exists():
            await anyio.sleep(0.05)
    return owner
